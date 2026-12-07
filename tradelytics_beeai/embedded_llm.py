"""Process-wide GGUF inference. No HTTP client or server."""
import asyncio
import os
import time
import threading
from dataclasses import dataclass
from pathlib import Path
from functools import lru_cache
from diagnostics import emit

_LOCK = threading.Lock()

@dataclass(frozen=True)
class Settings:
    path: str
    context: int
    threads: int
    gpu_layers: int
    max_tokens: int
    timeout: float
    iterations: int
    chat_format: str | None

    @classmethod
    def from_env(cls):
        path = Path(os.getenv('LLM_MODEL_PATH', 'models/model.gguf')).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f'GGUF model not found: {path}. Run download_model.py or set LLM_MODEL_PATH.')
        s = cls(str(path), int(os.getenv('LLM_CONTEXT_SIZE', '16384')),
                int(os.getenv('LLM_THREADS', str(min(8, os.cpu_count() or 4)))),
                int(os.getenv('LLM_GPU_LAYERS', '0')), int(os.getenv('LLM_MAX_TOKENS', '3072')),
                float(os.getenv('LLM_TIMEOUT_SECONDS', '300')), int(os.getenv('LLM_MAX_ITERATIONS', '6')),
                os.getenv('LLM_CHAT_FORMAT') or None)
        if not (s.context > s.max_tokens > 0 and s.threads > 0 and s.timeout > 0 and s.iterations > 0 and s.gpu_layers >= -1):
            raise ValueError('Invalid embedded inference settings')
        return s

@lru_cache(maxsize=1)
def _load(path, context, threads, gpu_layers, chat_format):
    from llama_cpp import Llama
    kwargs = dict(model_path=path, n_ctx=context, n_threads=threads,
                  n_gpu_layers=gpu_layers, verbose=False)
    if chat_format:
        kwargs['chat_format'] = chat_format
    return Llama(**kwargs)

class EmbeddedRuntime:
    def __init__(self, settings=None):
        self.settings = settings or Settings.from_env()

    def _generate(self, messages, schema, notify, cancelled):
        s = self.settings
        start = time.monotonic()
        deadline = start + s.timeout
        def check():
            if cancelled.is_set():
                raise RuntimeError('Inference cancelled')
            if time.monotonic() >= deadline:
                raise TimeoutError(f'Embedded inference exceeded {s.timeout:g} seconds (cooperative limit).')
        # Waiting for another session counts towards timeout.
        while not _LOCK.acquire(timeout=min(0.25, s.timeout)):
            check()
        try:
            check()
            notify('Loading or reusing shared GGUF model')
            model = _load(s.path, s.context, s.threads, s.gpu_layers, s.chat_format)
            check()
            notify('Generating structured response')
            options = dict(messages=messages, temperature=0.1, max_tokens=s.max_tokens, stream=True)
            if schema is not None:
                options['response_format'] = {'type':'json_object', 'schema':schema}
            iterator = model.create_chat_completion(**options)
            parts, count, last, finish = [], 0, time.monotonic(), None
            try:
                for chunk in iterator:
                    check()
                    for choice in chunk.get('choices', []):
                        content = choice.get('delta', {}).get('content') or ''
                        if content:
                            parts.append(content)
                            count += 1
                        if choice.get('finish_reason'):
                            finish = choice['finish_reason']
                    if time.monotonic()-last >= 1:
                        notify('Generating structured response', chunks=count)
                        last = time.monotonic()
            finally:
                close = getattr(iterator, 'close', None)
                if close:
                    close()
            check()
            if finish == 'length':
                raise ValueError('Model output was truncated. Increase LLM_MAX_TOKENS and context size.')
            result = ''.join(parts)
            if not result.strip():
                raise ValueError('Model returned empty content')
            notify('Inference completed', seconds=round(time.monotonic()-start, 2), chunks=count)
            return result
        finally:
            _LOCK.release()

    async def generate(self, messages, schema=None):
        loop = asyncio.get_running_loop()
        cancelled = threading.Event()
        def notify(message, **details):
            # Capture the inquiry context from asyncio.to_thread; UI updates run on event-loop thread.
            try:
                loop.call_soon_threadsafe(lambda: emit(message, **details))
            except RuntimeError:
                pass
        task = asyncio.create_task(asyncio.to_thread(self._generate, messages, schema, notify, cancelled))
        start = time.monotonic()
        try:
            while not task.done():
                done, _ = await asyncio.wait({task}, timeout=5)
                if not done:
                    emit('Inference still active (model loading, prompt evaluation or generation)', seconds=round(time.monotonic()-start,1))
            return task.result()
        except asyncio.CancelledError:
            cancelled.set()
            raise
