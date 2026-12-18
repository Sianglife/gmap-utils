"""Optional cooperative controls shared by CLI backends and desktop workers."""

from contextlib import contextmanager
from contextvars import ContextVar

DEFAULT_MAX_REVIEWS = 70
_controls = ContextVar('operation_controls', default=(None, None))


class OperationCancelled(KeyboardInterrupt):
    """Stop only at a backend checkpoint; callers must finish their cleanup."""


@contextmanager
def operation_control(cancel_requested=None, on_progress=None):
    previous = _controls.get()
    token = _controls.set((cancel_requested or previous[0], on_progress or previous[1]))
    try:
        yield
    finally:
        _controls.reset(token)


def check_cancelled():
    cancel, _ = _controls.get()
    if cancel and cancel():
        raise OperationCancelled('Stopped at a safe checkpoint.')


def progress(stage, **data):
    _, callback = _controls.get()
    if callback:
        callback({'stage': stage, **data})
