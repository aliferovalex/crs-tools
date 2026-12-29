"""Isolated file infobases for platform conversion and verification."""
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


def conversion_tool(settings):
    return settings.get('platform_executable') or settings.get('ibcmd_fallback')


@contextmanager
def component_scope(settings):
    """Use the component profile, retaining the current operation's audit trail."""
    outer = _fallback.get()
    token = _fallback.set((conversion_tool(settings), outer[1] if outer else []))
    try:
        yield
    finally:
        _fallback.reset(token)


def fallback_tool():
    scope = _fallback.get()
    return scope[0] if scope else None


def converted(operation, reason):
    _fallback.get()[1].append(dict(tool=tool_name(fallback_tool()), operation=operation, reason=reason))


def tool_name(executable):
    return 'ibcmd' if Path(executable).stem.lower() == 'ibcmd' else 'designer'


def extension_tool(settings):
    return settings.get('platform_executable') or settings.get('designer')


def executable_path(executable):
    path = Path(executable).resolve()
    if path.name.lower() not in ('ibcmd', 'ibcmd.exe', '1cv8', '1cv8.exe') or not path.is_file():
        raise PlatformExportError('The selected platform tool or runtime.cf_exporter must point to platform ibcmd or 1cv8')
    return path


def _run(work, executable, timeout, step, *args):
    from crs_tools.runtime.operation_lock import child_options
    try:
        with child_options() as options:
            result = subprocess.run([executable, *args], cwd=work, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), **options)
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


class Session:
    """One private database for a complete sequence of conversions."""

    def __init__(self, work, command, *, designer_args=None, extension=None):
        self.work = work
        self.command = command
        self.args = designer_args
        self.tool = 'ibcmd' if designer_args is None else 'designer'
        self.scope = ('-Extension', extension) if extension else ()

    def check_extensions(self, images):
        """Apply only inside the private scratch database. A metadata check alone is insufficient."""
        if self.args is None:
            self.command('update-main', ('apply',))
            for source, _, name in images:
                self.command('load', ('load',), '--extension='+name, str(source))
            for _, _, name in images:
                self.command('apply', ('apply',), '--extension='+name)
        else:
            self.command('update-main', *self.args, '/UpdateDBCfg')
            for source, _, name in images:
                self.command('load', *self.args, '/LoadCfg', str(source), '-Extension', name)
            self.command('apply', *self.args, '/CheckCanApplyConfigurationExtensions')

    def dump(self, folder, *, update=False, threads=None):
        step = 'delta' if update else 'export'
        if self.args is None:
            options = ['--sync', '--force'] if update else []
            if threads:
                options.append('--threads='+str(threads))
            self.command(step, ('export',), *options, str(folder))
        else:
            options = ('-update', '-force') if update else ('-Format', 'Hierarchical')
            self.command(step, *self.args, '/DumpConfigToFiles', str(folder), *self.scope, *options)

    def inventory(self, folder):
        if self.scope:
            raise PlatformExportError('Use the extension XML export to obtain its inventory')
        if self.args is None:
            self.command('inventory', ('export', 'info'), '--out='+str(folder))
        else:
            self.command('inventory', *self.args, '/DumpConfigToFiles', str(folder),
                         '-Format', 'Hierarchical', '-configDumpInfoOnly')

    def objects(self, folder, names, step='selection'):
        if not names or any(not all(part.isidentifier() for part in name.split('.')) for name in names):
            raise PlatformExportError('Invalid platform object selection')
        if self.args is None:
            self.command(step, ('export', 'objects'), '--out='+str(folder), *names)
        else:
            request = self.work/'selection.txt'
            request.write_text('\n'.join(names)+'\n', encoding='utf-8-sig')
            self.command(step, *self.args, '/DumpConfigToFiles', str(folder), *self.scope,
                         '-Format', 'Hierarchical', '-listFile', str(request))

    def import_file(self, folder, target):
        relative = target.resolve().relative_to(folder.resolve())
        if self.args is None:
            self.command('import', ('import', 'files'), '--partial', '--base-dir='+str(folder), str(target))
        else:
            self.command('import', *self.args, '/LoadConfigFromFiles', str(folder), *self.scope,
                         '-Files', str(relative), '-partial')

    def save(self, output, *, extension=None, step='save'):
        if self.args is None:
            scope = ('--extension='+extension,) if extension else ()
            self.command(step, ('save',), *scope, str(output))
        else:
            scope = ('-Extension', extension) if extension else self.scope
            self.command(step, *self.args, '/DumpCfg', str(output), *scope)


@contextmanager
def loaded(source, parent, executable, timeout, *, extension=None):
    tool = executable_path(executable)
    if tool_name(tool) == 'ibcmd':
        options = dict(extension=extension) if extension else {}
        with database(source, parent, tool, timeout, **options) as config:
            yield Session(parent, config, extension=extension)
        return
    with TemporaryDirectory(prefix='platform-', dir=parent) as temp:
        work = Path(temp).resolve()
        run, args = designer(work, tool, timeout)
        session = Session(work, run, designer_args=args, extension=extension)
        run('load', *args, '/LoadCfg', str(Path(source).resolve(strict=True)), *session.scope)
        yield session


def export(source, xml, executable, timeout, *, extension=None, saved=None):
    """Only import the pinned image into a fresh database. Never accept a connection string."""
    source = Path(source).resolve(strict=True)
    xml = Path(xml).absolute()
    xml.mkdir()
    with loaded(source, xml.parent, executable, timeout, extension=extension) as session:
        session.dump(xml)
        if saved is not None:
            session.save(saved)
    for name in ('Configuration.xml', 'ConfigDumpInfo.xml'):
        if not (xml / name).is_file():
            raise PlatformExportError('Platform export missing ' + name)
