"""Per-inquiry progress callbacks; never share user state across sessions."""
import contextvars
import logging
import time
from contextlib import contextmanager

_sink = contextvars.ContextVar('progress_sink', default=None)
_started = contextvars.ContextVar('progress_started', default=None)
LOG = logging.getLogger('tradelytics.progress')

@contextmanager
def progress_scope(sink):
    token = _sink.set(sink)
    clock = _started.set(time.monotonic())
    try:
        yield
    finally:
        _started.reset(clock)
        _sink.reset(token)

def emit(message, **details):
    start = _started.get()
    event = {'message': message, 'elapsed': round(time.monotonic()-start, 1) if start is not None else 0, **details}
    LOG.info('%s', message)
    sink = _sink.get()
    if sink is not None:
        sink(event)
