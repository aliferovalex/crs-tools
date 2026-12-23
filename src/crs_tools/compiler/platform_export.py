"""Isolated file infobases for full XML export and Designer verification."""
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


class PlatformExportError(ValueError):
    """Report the local command stage without exposing tool output or credentials."""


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


def export(source, xml, executable, timeout):
    """Only import the pinned CF into a fresh database. Never accept a connection string."""
    tool = executable_path(executable)
    source = Path(source).resolve(strict=True)
    xml = Path(xml).absolute()
    xml.mkdir()
    with TemporaryDirectory(prefix='platform-', dir=xml.parent) as temp:
        work = Path(temp).resolve()
        if tool.stem.lower() == 'ibcmd':
            options = ('--data=' + str(work / 'data'), '--db-path=' + str(work / 'db'))
            _run(work, tool, timeout, 'create', 'infobase', 'create', *options, '--load=' + str(source))
            _run(work, tool, timeout, 'export', 'infobase', 'config', 'export', *options, str(xml))
        else:
            run, args = designer(work, tool, timeout)
            run('load', *args, '/LoadCfg', str(source))
            run('export', *args, '/DumpConfigToFiles', str(xml), '-Format', 'Hierarchical')
    for name in ('Configuration.xml', 'ConfigDumpInfo.xml'):
        if not (xml / name).is_file():
            raise PlatformExportError('Platform export missing ' + name)
