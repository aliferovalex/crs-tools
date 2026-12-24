"""Isolated file infobases for platform conversion and Designer verification."""
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


class PlatformExportError(ValueError):
    """Report the local command stage without exposing tool output or credentials."""


_fallback = ContextVar('platform_fallback', default=None)


@contextmanager
def fallback_scope(executable):
    """Keep the trusted runtime setting out of caller-supplied compilation requests."""
    events = []
    token = _fallback.set((executable, events))
    try:
        yield events
    finally:
        _fallback.reset(token)


def fallback_tool():
    scope = _fallback.get()
    return scope[0] if scope else None


def converted(operation, reason):
    _fallback.get()[1].append(dict(tool='ibcmd', operation=operation, reason=reason))


def executable_path(executable):
    path = Path(executable).resolve()
    if path.name.lower() not in ('ibcmd', 'ibcmd.exe', '1cv8', '1cv8.exe') or not path.is_file():
        raise PlatformExportError('runtime.cf_exporter must point to platform ibcmd or 1cv8')
    return path


def _run(work, executable, timeout, step, *args):
    try:
        result = subprocess.run([executable, *args], cwd=work, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except subprocess.TimeoutExpired as exc:
        raise PlatformExportError('Platform timeout at ' + step) from exc
    except OSError as exc:
        raise PlatformExportError('Cannot start platform at ' + step) from exc
    if result.returncode:
        raise PlatformExportError(f'Platform failed at {step} (exit {result.returncode})')


def designer(work, executable, timeout):
    def run(step, *args):
        _run(work, executable, timeout, step, *args, '/DisableStartupDialogs', '/DisableStartupMessages',
             '/Out', str(work / (step + '.log')))

    run('create', 'CREATEINFOBASE', 'File=db;Locale=ru_RU;')
    return run, ('DESIGNER', '/F', str(work / 'db'))


def ibcmd_path(executable):
    path = Path(executable).resolve()
    if path.name.lower() not in ('ibcmd', 'ibcmd.exe') or not path.is_file():
        raise PlatformExportError('runtime.ibcmd_fallback must point to platform ibcmd')
    return path


@contextmanager
def database(source, parent, executable, timeout, *, extension=None):
    tool = ibcmd_path(executable)
    source = Path(source).resolve(strict=True)
    with TemporaryDirectory(prefix='platform-', dir=parent) as temp:
        work = Path(temp).resolve()
        options = ('--data=' + str(work / 'data'), '--db-path=' + str(work / 'db'))
        scope = ('--extension=' + extension,) if extension else ()

        def config(step, command, *args):
            _run(work, tool, timeout, step, 'infobase', 'config', *command, *options, *scope, *args)

        load = () if extension else ('--load=' + str(source),)
        _run(work, tool, timeout, 'create', 'infobase', 'create', *options, *load)
        if extension:
            config('load', ('load',), str(source))
        yield config


@contextmanager
def loaded_designer(source, parent, executable, timeout):
    tool = executable_path(executable)
    if tool.stem.lower() != '1cv8':
        raise PlatformExportError('Selective XML export requires Designer (1cv8)')
    with TemporaryDirectory(prefix='platform-', dir=parent) as temp:
        work = Path(temp).resolve()
        run, args = designer(work, tool, timeout)
        run('load', *args, '/LoadCfg', str(Path(source).resolve(strict=True)))

        def dump(step, target, *options):
            run(step, *args, '/DumpConfigToFiles', str(target), '-Format', 'Hierarchical', *options)

        yield dump


def export(source, xml, executable, timeout, *, extension=None, saved=None):
    """Only import the pinned image into a fresh database. Never accept a connection string."""
    tool = executable_path(executable)
    source = Path(source).resolve(strict=True)
    xml = Path(xml).absolute()
    xml.mkdir()
    if tool.stem.lower() == 'ibcmd':
        with database(source, xml.parent, tool, timeout, extension=extension) as config:
            config('export', ('export',), str(xml))
            if saved is not None:
                config('save', ('save',), str(saved))
    else:
        with loaded_designer(source, xml.parent, tool, timeout) as dump:
            dump('export', xml)
    for name in ('Configuration.xml', 'ConfigDumpInfo.xml'):
        if not (xml / name).is_file():
            raise PlatformExportError('Platform export missing ' + name)
