"""Synchronous Bedrock Converse calls. The GGUF runtime stays unused on this path."""
import asyncio
import json
import os
import re
import time
from dataclasses import dataclass

from diagnostics import emit

_FENCE = "```"


@dataclass(frozen=True)
class BedrockSettings:
    region: str
    model_id: str
    max_tokens: int
    timeout: float
    iterations: int

    @classmethod
    def from_env(cls):
        region = os.getenv("BEDROCK_REGION") or os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION") or "us-east-1"
        model_id = os.getenv("BEDROCK_MODEL_ID", "us.amazon.nova-micro-v1:0")
        settings = cls(
            region.strip(),
            model_id.strip(),
            int(os.getenv("BEDROCK_MAX_TOKENS", os.getenv("LLM_MAX_TOKENS", "4096"))),
            float(os.getenv("BEDROCK_TIMEOUT_SECONDS", os.getenv("LLM_TIMEOUT_SECONDS", "120"))),
            int(os.getenv("LLM_MAX_ITERATIONS", "6")),
        )
        if not settings.region or not settings.model_id or settings.max_tokens <= 0 or settings.timeout <= 0 or settings.iterations <= 0:
            raise ValueError("Invalid Bedrock settings")
        return settings


def to_converse(messages, schema):
    """Merge the app's chat list into the Converse system prompt and alternating turns."""
    system_parts = []
    turns = []
    for message in messages:
        role = message.get("role")
        text = str(message.get("content") or "")
        if role == "system":
            if text:
                system_parts.append(text)
            continue
        if role not in {"user", "assistant"}:
            role = "user"
        if turns and turns[-1]["role"] == role:
            turns[-1]["content"][0]["text"] += "\n\n" + text
        else:
            turns.append({"role": role, "content": [{"text": text}]})
    if schema is not None:
        instruction = "Return one JSON object and no markdown. Schema:\n" + json.dumps(schema, ensure_ascii=False)
        if turns and turns[-1]["role"] == "user":
            turns[-1]["content"][0]["text"] += "\n\n" + instruction
        else:
            turns.append({"role": "user", "content": [{"text": instruction}]})
    if not turns or turns[0]["role"] != "user":
        turns.insert(0, {"role": "user", "content": [{"text": "Follow the system instructions."}]})
    system = [{"text": "\n\n".join(system_parts)}] if system_parts else None
    return system, turns


def extract_json_text(text):
    raw = (text or "").strip()
    if not raw:
        raise ValueError("Bedrock returned empty content")
    if raw.startswith(_FENCE):
        lines = raw.splitlines()
        if lines and lines[0].startswith(_FENCE):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith(_FENCE):
            lines = lines[:-1]
        raw = "\n".join(lines).strip()
    raw = re.sub(r",\s*([}\]])", r"\1", raw)
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        start = raw.find("{")
        end = raw.rfind("}")
        if start < 0 or end <= start:
            raise ValueError("Bedrock response was not a JSON object") from None
        parsed = json.loads(re.sub(r",\s*([}\]])", r"\1", raw[start : end + 1]))
    if not isinstance(parsed, dict):
        raise ValueError("Bedrock response was not a JSON object")
    return json.dumps(parsed, ensure_ascii=False)


class BedrockRuntime:
    def __init__(self, settings=None, client=None):
        self.settings = settings or BedrockSettings.from_env()
        self._client = client

    def client(self):
        if self._client is None:
            import boto3
            from botocore.config import Config

            self._client = boto3.client(
                "bedrock-runtime",
                region_name=self.settings.region,
                config=Config(
                    connect_timeout=10,
                    read_timeout=self.settings.timeout,
                    retries={"max_attempts": 2, "mode": "standard"},
                ),
            )
        return self._client

    def _converse(self, messages, schema):
        system, turns = to_converse(messages, schema)
        request = {
            "modelId": self.settings.model_id,
            "messages": turns,
            "inferenceConfig": {"maxTokens": self.settings.max_tokens, "temperature": 0.1},
        }
        if system:
            request["system"] = system
        try:
            response = self.client().converse(**request)
        except Exception as exc:
            name = type(exc).__name__
            if name == "ReadTimeoutError":
                raise TimeoutError(
                    f"Bedrock {self.settings.model_id} exceeded {self.settings.timeout:g} seconds."
                ) from exc
            raise
        blocks = response.get("output", {}).get("message", {}).get("content") or []
        text = "\n".join(block.get("text", "") for block in blocks if isinstance(block, dict))
        return extract_json_text(text)

    async def generate(self, messages, schema=None):
        emit(f"Calling Bedrock {self.settings.model_id}")
        started = time.monotonic()
        task = asyncio.create_task(asyncio.to_thread(self._converse, messages, schema))
        try:
            while not task.done():
                done, _ = await asyncio.wait({task}, timeout=5)
                if not done:
                    emit("Waiting for Bedrock response", seconds=round(time.monotonic() - started, 1))
            result = task.result()
            emit("Bedrock response received", seconds=round(time.monotonic() - started, 1))
            return result
        except asyncio.CancelledError:
            task.cancel()
            raise
