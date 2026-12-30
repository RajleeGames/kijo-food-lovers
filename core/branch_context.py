"""Request-local branch scope; global reads require explicit opt-in."""
from contextvars import ContextVar
from contextlib import contextmanager
from functools import wraps
from django.db import models

_active = ContextVar("kijo_branch", default=1)

def current_branch_id():
    return _active.get()

@contextmanager
def branch_scope(branch_id):
    token = _active.set(branch_id)
    try:
        yield
    finally:
        _active.reset(token)

def global_catalog(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        with branch_scope(None):
            return fn(*args, **kwargs)
    return wrapped

class ScopedManager(models.Manager):
    def get_queryset(self):
        qs = super().get_queryset()
        branch = current_branch_id()
        return qs if branch is None else qs.filter(**{getattr(self.model, 'BRANCH_LOOKUP', 'branch_id'): branch})
