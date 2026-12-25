"""Exclusive wall time of synchronous initialization stages, scoped to one request."""
from contextlib import contextmanager
from contextvars import ContextVar
from time import perf_counter_ns


_active = ContextVar('workspace_timings', default=None)


@contextmanager
def stage(name, component=None):
    try:
        with _measure(name):
            yield
    except Exception as exc:
        if not hasattr(exc, 'sync_stage'):
            exc.sync_stage = name
        if component and not hasattr(exc, 'sync_component'):
            exc.sync_component = {key: component.get(key) for key in ('path', 'profile', 'number', 'previous_number', 'reason')}
            if component.get('preceding'):
                exc.sync_component['previous_number'] = component['preceding']['number']
        raise


@contextmanager
def _measure(name):
    active = _active.get()
    if active is None:
        yield
        return
    totals, parent = active
    token = _active.set((totals, name))
    started = perf_counter_ns()
    try:
        yield
    finally:
        elapsed = perf_counter_ns() - started
        _active.reset(token)
        totals[name] = totals.get(name, 0) + elapsed
        totals[parent] = totals.get(parent, 0) - elapsed


def profile(operation, *args, **kwargs):
    totals = {'other': 0}
    token = _active.set((totals, 'other'))
    started = perf_counter_ns()
    try:
        result = operation(*args, **kwargs)
    finally:
        _active.reset(token)
    elapsed = perf_counter_ns() - started
    totals['other'] += elapsed
    return dict(result, timings=dict(total_seconds=round(elapsed / 1e9, 6),
                stages_seconds={k: round(v / 1e9, 6) for k, v in totals.items()}))
