"""Read-only first-run diagnostics. Do not copy connection details into reports."""
import argparse
import json
import os
from pathlib import Path
import shutil
import sys

from crs_tools.runtime import tool_version
from crs_tools.agent import cli
from crs_tools.agent import config
from crs_tools.workspace import environment as agent_environment
from crs_tools.compiler import ibcmd_runtime, platform_export
from crs_tools.workspace.git_repository import TASK_GIT_VERSION, git_version, supports_task_creation


def version_text(version):
    return version if isinstance(version, str) else '.'.join(map(str, version))


def free_space(directory):
    while not directory.exists():
        if directory == directory.parent:
            raise OSError('Unavailable volume')
        directory = directory.parent
    if not directory.is_dir():
        raise OSError('Expected a directory')
    return shutil.disk_usage(directory).free


def check_environment(document, path, name):
    settings = agent_environment.settings(document,path,name)
    profiles = settings['components'].values()
    if any(p not in document['repositories'] for p in profiles):
        raise ValueError('Unresolved component')
    primary = settings['components']['src/cf']
    main = config.repository(document,path,primary,require_password=False)
    if main.get('sync_environment') != name or 'cache_directory' not in main:
        raise ValueError('Missing workspace binding')
    config.bind_workspace(document,path,primary,main)
    if len(settings['components']) > 1:
        for root, profile in settings['components'].items():
            if root == 'src/cf':
                continue
            tool = platform_export.extension_tool(config.platform_settings(document, path, profile))
            if not tool or not Path(tool).is_file():
                raise ValueError('Missing CFE platform tool')
    if 'rlm' in main:
        from crs_tools.workspace import rlm_workspace
        tool_version.require(main['rlm']['executable'],'rlm-bsl-index',rlm_workspace.MINIMUM_VERSION)
    locations = {key: settings[key] for key in ('git_directory','tasks_directory','source_directory') if key in settings}
    locations.update({key: main[key] for key in ('cache_directory','shared_native_directory') if key in main})
    if 'rlm' in main:
        locations.update(rlm_sources=main['rlm']['directory'],rlm_index=main['rlm']['index_directory'])
    return locations


def targets(document, path, profiles, mode, components):
    if components is None:
        return (list(dict.fromkeys(profiles)) or sorted(document['repositories']),
                sorted(document.get('environments', {})) if mode == 'workspace' else [])
    if profiles or mode != 'workspace':
        raise ValueError('Component selection requires workspace mode without individual profiles')
    rows = agent_environment.bootstrap_selection(path, document, config.load_json(Path(components).read_bytes()))
    return (sorted({p for row in rows for p in row['components'].values()}),
            sorted(row['environment'] for row in rows))


def check_legacy_tools(runtime, mode, record):
    if runtime.get('ibcmd_fallback'):
        try:
            platform_export.ibcmd_path(runtime['ibcmd_fallback'])
        except ValueError:
            record('ibcmd_fallback', 'unavailable', 'Проверьте путь к штатному ibcmd платформы.')
        else:
            record('ibcmd_fallback', 'ok', 'Настроен резервный ibcmd платформы.')
    if runtime.get('cf_exporter'):
        try:
            exporter = platform_export.executable_path(runtime['cf_exporter'])
        except ValueError:
            record('cf_exporter', 'unavailable', 'Проверьте runtime.cf_exporter. Нужен ibcmd или 1cv8 платформы.',
                   required=mode!='native')
        else:
            record('cf_exporter', 'ok', 'Для полной выгрузки CF выбран ' + exporter.name)


def diagnose(path, *, profiles=(), components=None, mode='native', offline=False, minimum_free=0):
    path = Path(path).resolve()
    checks = []

    def record(name, state, message, action='', *, required=True, **details):
        checks.append(dict(check=name, status=state, required=required,
                           message=message, action=action, **details))

    py = sys.version_info[:3]
    if py >= tool_version.MIN_PYTHON:
        record('python','ok',version_text(py))
    else:
        record('python','unsupported','Устаревший Python',
               f'Установите Python {tool_version.PYTHON_VERSION} или новее.')
        return dict(schema=1,action='doctor',ok=False,mode=mode,offline=offline,
                    checks=checks,connections_verified=False)
    git = git_version()
    if git and mode == 'workspace' and not supports_task_creation(git):
        record('git','unsupported',git,f'Для создания задач установите Git {TASK_GIT_VERSION} или новее.')
    elif git:
        record('git','ok',git)
    else:
        record('git','unavailable','Git недоступен','Проверьте Git в PATH.',required=mode=='workspace')
    measured = {}

    def disk(directory, location, **details):
        directory = Path(directory)
        try:
            if directory not in measured:
                measured[directory] = free_space(directory)
            free = measured[directory]
        except (OSError,ValueError):
            record('disk','unavailable','Диск или каталог недоступен.','Проверьте путь и подключение диска.',
                   location=location,**details)
            return
        enough = free >= max(1,minimum_free)
        record('disk','ok' if enough else 'insufficient',f'Свободно {free:,} байт',
               '' if enough else 'Освободите место для рабочей среды.',free_bytes=free,
               minimum_bytes=minimum_free,location=location,**details)

    disk(path.parent, 'config')
    document = None
    runtime = {}
    if not path.exists():
        record('config','not_configured','Файл настроек отсутствует','Настройте профили для первого запуска.')
    else:
        try:
            candidate = config.document(path)
            runtime = config.runtime_paths(candidate,path)
            if not isinstance(candidate.get('environments',{}),dict):
                raise ValueError('Invalid registry')
            document = candidate
            record('config','ok','Формат настроек проверен.')
        except (ValueError,OSError,TypeError):
            record('config','invalid','Настройки не прошли проверку.','Проверьте схему и поля конфигурации.')

    compiler = runtime.get('ibcmd') or shutil.which('ibcmd-rs')
    try:
        version = ibcmd_runtime.require(compiler or '')
    except ValueError:
        record('ibcmd','unavailable','Компилятор отсутствует или несовместим.',
               f'Проверьте runtime.ibcmd. Поддерживается {ibcmd_runtime.SUPPORTED_PREVIEW} '
               f'или стабильная версия от {version_text(ibcmd_runtime.MINIMUM_VERSION)}.',
               required=mode!='native')
    else:
        if 'ibcmd' not in runtime:
            record('ibcmd','not_configured',version_text(version)+' доступен в PATH.',
                   'Укажите runtime.ibcmd в настройках.',required=mode!='native')
        else:
            record('ibcmd','ok',version_text(version))

    if document is not None:
        try:
            selected, environments = targets(document, path, profiles, mode, components)
        except (ValueError,TypeError,KeyError,OSError):
            record('components','invalid','Не удалось подтвердить состав сред.',
                   'Сверьте список расширений и каталоги. Используйте --mode workspace без --profile.')
            selected, environments = [], []
        if not runtime.get('platform_tool') and (not selected or any(
                not isinstance(document['repositories'].get(p), dict)
                or 'platform_tool' not in document['repositories'][p] for p in selected)):
            check_legacy_tools(runtime, mode, record)
        if not selected and components is None:
            record('profiles','not_configured','Нет профилей подключения.','Добавьте профиль.')
        for name in selected:
            check_profile(document,path,name,offline,record)
        if mode == 'workspace' and (components is None or environments):
            if not environments:
                record('workspace','not_configured','Нет сред разработки.','Настройте среду и её компоненты.')
            disk(runtime['state_directory'],'state_directory')
            for name in environments:
                try:
                    for key,directory in check_environment(document,path,name).items():
                        disk(directory,key,environment=name)
                    record('workspace','ok','Настройки среды проверены.',environment=name)
                except (ValueError,TypeError,KeyError,OSError):
                    record('workspace','invalid','Не удалось подтвердить настройки среды.',
                           'Проверьте профили, пути, привязку и RLM. Для экспорта CFE нужен ibcmd или Конфигуратор.',environment=name)
    ok = all(not c['required'] or c['status']=='ok' for c in checks)
    connections = [c for c in checks if c['check']=='connection']
    return dict(schema=1,action='doctor',ok=ok,mode=mode,offline=offline,checks=checks,
                connections_verified=bool(connections) and all(c['status']=='ok' for c in connections))


def check_profile(document,path,name,offline,record):
    try:
        settings = config.repository(document,path,name,require_password=False)
    except (ValueError,TypeError,OSError):
        record('connection','invalid','Профиль отсутствует или некорректен.',
               'Проверьте адрес, платформу и параметры профиля.',profile=name)
        return
    if settings.get('platform_tool'):
        try:
            platform_export.executable_path(settings['platform_executable'])
        except ValueError:
            record('platform_tool','unavailable','Недоступно средство платформы ' + settings['platform_tool'],profile=name)
        else:
            record('platform_tool','ok','Выбрано средство платформы ' + settings['platform_tool'],profile=name)
    if 'password_env' in settings and settings['password_env'] not in os.environ:
        record('connection','missing_secret','Переменная пароля не задана.',
               'Задайте переменную password_env вне чата.',profile=name)
        return
    if offline:
        record('connection','skipped','Профиль проверен локально.',
               'Для проверки связи повторите без --offline.',required=False,profile=name)
        return
    try:
        request = cli.validate(dict(schema=1,profile=name,action='connect',params={}))
        cli.run_configured(request, settings)
    except cli.CLIError as exc:
        record('connection',exc.code,'Подключение не подтверждено.',
               'Проверьте доступность хранилища и учётную запись.',profile=name)
    else:
        record('connection','ok','Хранилище доступно.',profile=name)


def report_text(report):
    for item in report['checks']:
        subject = item.get('profile') or item.get('environment') or ''
        label = ' '.join(filter(None,(item['check'],subject,item.get('location'))))
        yield ' '.join(filter(None,('['+item['status']+']',label,'—',item['message'],item['action'])))
    yield 'Обязательные проверки пройдены.' if report['ok'] else 'Остались обязательные проверки.'


def main(args):
    parser = argparse.ArgumentParser(prog='crs doctor',description='Диагностика CRS Tools без изменения среды.')
    parser.add_argument('--config',default='crs.config.json')
    parser.add_argument('--profile',action='append',default=[],help='Проверить подключение профиля. Можно повторять.')
    parser.add_argument('--components',help='Состав для workspace bootstrap. Используйте с --mode workspace без --profile.')
    parser.add_argument('--mode',choices=('native','xml','workspace'),default='native')
    parser.add_argument('--offline',action='store_true',help='Пропустить обращения к 1С.')
    parser.add_argument('--min-free-bytes',type=int,default=0)
    parser.add_argument('--json',action='store_true')
    options = parser.parse_args(args)
    if options.min_free_bytes < 0:
        parser.error('Минимальный объём должен быть неотрицательным.')
    result = diagnose(options.config,profiles=options.profile,components=options.components,offline=options.offline,
                      mode=options.mode,minimum_free=options.min_free_bytes)
    print(json.dumps(result,ensure_ascii=True) if options.json else '\n'.join(report_text(result)))
    return 0 if result['ok'] else 1
