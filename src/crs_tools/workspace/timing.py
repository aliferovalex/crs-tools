"""Exclusive wall time of synchronous initialization stages, scoped to one request."""
from contextlib import contextmanager, ExitStack, nullcontext
from contextvars import ContextVar
from time import perf_counter_ns


_active = ContextVar('workspace_timings', default=None)
_observer = ContextVar('workspace_observer', default=None)


def component_numbers(row):
    return dict(number=row.get('number'),
                previous_number=(row.get('preceding') or {}).get('number', row.get('previous_number')))


def plan(rows, mode):
    observer = _observer.get()
    if observer:
        observer.plan(rows, mode)


def prepared(row, restored):
    observer = _observer.get()
    if observer:
        observer.prepared(row, restored)


@contextmanager
def observe(observer):
    token = _observer.set(observer)
    try:
        yield
    finally:
        _observer.reset(token)


@contextmanager
def stage(name, component=None):
    try:
        observer = _observer.get()
        with _measure(name), (observer.stage(name, component) if observer else nullcontext()):
            yield
    except Exception as exc:
        if not hasattr(exc, 'sync_stage'):
            exc.sync_stage = name
        if component and not hasattr(exc, 'sync_component'):
            exc.sync_component = dict(component_numbers(component), path=component.get('path'),
                                      profile=component.get('profile'), reason=component.get('reason'))
        raise


@contextmanager
def entering(name, manager):
    """Time creation of a resource independently from operations using it."""
    with ExitStack() as stack:
        with stage(name):
            resource = stack.enter_context(manager)
        yield resource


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
