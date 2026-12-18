"""Disk-backed CF cache and XML workspace operations of the direct client."""

import base64
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from crs_tools.build import configuration_commit
from crs_tools.exports import configuration_export
from crs_tools.changes.direct_packet_graph import description, guid
from crs_tools.changes import module_commit
from crs_tools.formats.native_storage_file import publish_new
from crs_tools.workspace import repository_baseline
from crs_tools.cache import repository_cache
from crs_tools.repository.repository_connection import RepositorySession
from crs_tools.repository.repository_objects import RepositoryObjects
from crs_tools.runtime import resource_limits as limits


GIT_SETTINGS = ('xml_repository', 'source_branch')
SETTINGS = {'backend', 'executable', 'cache_directory', 'seed_cf', 'use_git', *GIT_SETTINGS}


def checked_settings(settings):
    if not isinstance(settings, dict) or not settings.get('cache_directory'):
        raise ValueError('Нужен cache_directory.')
    if settings.get('backend') != 'ibcmd':
        raise ValueError('Нужен преобразователь ibcmd.')
    unknown = settings.keys() - SETTINGS
    if unknown:
        raise ValueError('Неизвестная настройка кэша: ' + sorted(unknown)[0])
    if type(settings.get('use_git', False)) is not bool:
        raise ValueError('use_git должен быть булевым.')
    return settings


def refresh_settings(repository, settings, *, binding=None):
    cache = repository_cache.Cache(settings['cache_directory'])
    seed = None if (cache.directory / 'current.json').exists() else settings.get('seed_cf')
    return repository_cache.refresh(repository, cache.directory, binding=binding, seed_cf=seed)


def require_git(settings):
    import shutil
    if not settings.get('use_git') or not shutil.which('git'):
        raise ValueError('Для ведения рабочей папки требуется Git и use_git=true.')


def initialize(repository, data, settings):
    require_git(settings)
    cache = repository_cache.Cache(settings['cache_directory'])
    binding = repository_cache.repository_binding(repository)
    working = data.get('directory')
    allow_partial = data['allow_partial']
    if type(allow_partial) is not bool:
        raise ValueError('allow_partial must be boolean')
    result = None
    if working is not None:
        result = repository_baseline.reuse_current(cache, working, allow_partial=allow_partial, **binding)
        if result is not None:
            repository.check_version(binding['repository_version'])
    if result is None:
        _, state, _ = refresh_settings(repository, settings, binding=binding)
        options = dict(cache_directory=str(cache.directory), generation=state['generation'],
                       executable=settings['executable'], allow_partial=allow_partial)
        if working is not None:
            options['working_directory'] = working
        result = repository_baseline.initialize(options, require_dump_info=True)
    compiler = {key: settings[key] for key in ('backend', 'executable', 'cache_directory', *GIT_SETTINGS)
                if key in settings}
    result['compiler_settings'] = dict(compiler, use_git=settings.get('use_git', False))
    return result


def read_basis(settings, state, platform, working=None):
    basis = repository_baseline.run(dict(mode='read', cache_directory=settings['cache_directory'],
                                         working_directory=working))
    if (basis['platform'] != platform
            or any(basis[key] != state[key] for key in ('repository_id', 'root_id'))):
        raise ValueError('Основа относится к другому хранилищу или платформе.')
    return basis


def reconcile_state(data, settings, state, platform):
    from crs_tools.workspace import xml_git

    base = data.get('baseline_directory')
    if base is None:
        base = read_basis(settings, state, platform, data['directory'])['baseline_directory']
    git_settings = {key: settings[key] for key in GIT_SETTINGS if key in settings}
    result = xml_git.reconcile(dict(git_settings, cache_directory=settings['cache_directory'],
        generation=state['generation'], directory=data['directory'], baseline_directory=base,
        executable=settings['executable']))
    return dict(result, cache=state, compiler=dict(backend=settings['backend'],
                executable=settings['executable'], base_cf=state['base_cf']))


@contextmanager
def packet_stage(output):
    if output is None:
        yield None, None
        return
    requested = Path(output)
    target = requested.parent.resolve() / requested.name
    if target.exists() or target.is_symlink():
        raise ValueError('Файл подготовленного пакета уже существует.')
    with TemporaryDirectory(prefix='crs-workspace-packet-', dir=target.parent) as work:
        yield Path(work) / 'packet.bin', target


def publish_packet(result, staged, target):
    if target is None:
        return
    if result.get('packet_file') != str(staged) or 'data' in result or not staged.is_file():
        raise ValueError('Преобразователь не вернул файл пакета.')
    publish_new(staged, target)
    result['packet_file'] = str(target)


def prepare_configuration(repository, data, settings):
    directory, baseline = data['directory'], data.get('baseline_directory')
    use_cache = 'cache_directory' in settings
    needs_basis = data['require_cached_basis']
    if settings.get('use_git'):
        require_git(settings)
    elif baseline is None:
        raise ValueError('Без Git передайте исходную XML-выгрузку и используйте разовую подготовку.')
    if (needs_basis or settings.get('use_git')) and not use_cache:
        raise ValueError('Для составной подготовки нужен cache_directory.')
    basis = None
    if use_cache:
        settings = checked_settings(settings)
        cache, state, request = refresh_settings(repository, settings)
        if settings.get('use_git'):
            has_basis = (cache.directory / 'baseline.json').exists()
            if needs_basis and not has_basis:
                raise ValueError('Инициализируйте основу перед подготовкой с захватом.')
            merged = reconcile_state(data, settings, state, request['platform'])
            if not merged['merged']:
                raise ValueError('Конфликт XML: ' + merged['report_file'])
            directory, baseline = merged['directory'], merged['baseline_directory']
            if has_basis:
                basis = read_basis(settings, state, request['platform'])
    else:
        request = repository_cache.repository_binding(repository)
        request['context'] = repository.context_graph(request['repository_version'])
    if baseline is None:
        raise ValueError('Нужна исходная XML-папка или инициализированная основа.')

    version = request['repository_version']
    request.update(directory=directory, baseline_directory=baseline)
    plan = configuration_export.plan(request)
    result = dict(directory=directory, baseline_directory=baseline, repository_version=version)
    if not plan['xml_paths']:
        repository.check_version(version)
        return dict(result, has_changes=False)
    if not use_cache:
        cache = repository_cache.Cache(repository.work / 'verified-base')
        state = cache.initialize(dict(request, seed_cf=settings['base_cf']))
    if basis is not None:
        git_settings = {key: settings[key] for key in GIT_SETTINGS if key in settings}
        request['baseline_update'] = dict(git_settings, cache_directory=settings['cache_directory'],
            baseline_id=basis['baseline_id'], generation=state['generation'], use_git=settings.get('use_git', False))
    request.update(repository=repository.session.alias,
                   target_fingerprint=plan['target_fingerprint'], baseline_fingerprint=plan['baseline_fingerprint'],
                   compiler=dict(backend=settings['backend'], executable=settings['executable'], base_cf=state['base_cf']))
    with packet_stage(data.get('packet_output')) as (staged, target):
        dto = configuration_commit.serialize(dict(request, packet_output=staged),
                                             cache_source=(cache, state['generation']))
        sources = []
        for row in dto['source_descriptions']:
            source = dict(row)
            source.update(version=source.pop('version_number'), own_version=source.pop('self_version_number'), deleted=False)
            sources.append(source)
        repository.check_version(version)
        publish_packet(dto, staged, target)
    return dict(result, has_changes=True, packet=dto, sources=sources)


def prepare_module(repository, data):
    expected = data['object']
    oid = guid(description(expected)['id'] if isinstance(expected, dict) else expected)
    version = repository.session.version()
    source = repository.descriptions({oid})[oid]
    if isinstance(expected, dict):
        text_keys = {'id', 'class_id', 'parent_id', 'owner_id', 'original', 'local'}
        if any(source[key] != (value.lower() if key in text_keys else value)
               for key, value in expected.items()):
            raise ValueError('Исходное описание модуля устарело.')
    path = data['module_path']
    _, stream = module_commit.module_stream(oid, source['class_id'], path)
    index = repository.read_snapshot(source, version, with_streams=False, stream_names={stream})
    request = module_commit.request_for_descriptor(source, path, repository=repository.session.alias,
                                                   platform=repository.session.platform, version=version)
    request.update(module_text=data['module_text'], compiler=data['compiler'],
                   expected_source_sha256=data.get('expected_source_sha256'))
    with packet_stage(data.get('packet_output')) as (staged, target):
        result = module_commit.prepare(dict(request, packet_output=staged), snapshot_index=index)
        if repository.descriptions({oid})[oid] != source:
            raise ValueError('Исходное описание модуля изменилось во время подготовки.')
        repository.check_version(version)
        if result['has_changes']:
            publish_packet(result, staged, target)
    return dict(result, source=source)


def advance(repository, data):
    context = data['context']
    packet_sha256 = data.get('packet_sha256')
    if 'packet_file' in data:
        packet = Path(data['packet_file'])
        size = packet.stat().st_size
        budget = limits.get('packet_bytes', file_backed=True)
        if size <= 0 or budget is not None and size > budget:
            raise ValueError('Некорректный размер пакета обновления основы.')
        packet_sha256 = limits.file_digest(packet)
    _, state, _ = repository_cache.refresh(repository, context['cache_directory'])
    request = {key: context[key] for key in ('cache_directory', 'receipt_id', 'receipt_sha256', 'executable')}
    request['generation'] = state['generation']
    if packet_sha256 is None:
        request['packet'] = data['packet']
    if 'workspace_policy' in context:
        request['workspace_policy'] = context['workspace_policy']
    if packet_sha256 is not None:
        return repository_baseline.advance(request, packet_sha256=packet_sha256, require_dump_info=True)
    return repository_baseline.advance(request, require_dump_info=True)


def claim_preparation(repository, directory):
    from crs_tools.repository import repository_user_rpc
    from crs_tools.changes import preparation_journal

    user_id, _ = repository_user_rpc.current_user(repository.session)
    record = preparation_journal.run(dict(mode='claim', directory=directory, user_id=user_id,
        repository_id=repository.repository_id(), platform=repository.session.platform, file_backed=True),
        load_state=repository_cache.preparation_state)
    return dict(user_id=user_id, record=record)


def run(data):
    mode = data['mode']
    if mode == 'workspace-prepare-configuration' and not data.get('settings'):
        raise ValueError('Нужны настройки ibcmd-rs: backend, executable, base_cf.')
    if mode in ('workspace-initialize', 'workspace-reconcile'):
        require_git(data['settings'])
    args = data['connection']
    if args['digest'] is None:
        raise ValueError('Для работы с объектами сначала подключитесь к хранилищу.')
    session = RepositorySession.from_password_digest(args['url'], args['alias'], args['platform'],
                                                     args['user'], args['digest'], 580)
    session.bind_id = str(UUID(data['bind_id']))
    with TemporaryDirectory(prefix='crs-workspace-') as folder:
        repository = RepositoryObjects(session, folder)
        if mode == 'workspace-advance':
            return advance(repository, data)
        if mode == 'workspace-claim-preparation':
            return claim_preparation(repository, data['directory'])
        if mode == 'workspace-cache':
            return repository_cache.refresh(repository, data['cache_directory'], seed_cf=data.get('seed_cf'))[1]
        if mode == 'workspace-plan-export':
            version = session.version()
            context = repository.context_graph(version)
            plan = configuration_export.plan(dict(directory=data['directory'],
                baseline_directory=data['baseline_directory'], context=context))
            repository.check_version(version)
            return dict(plan, repository_version=version)
        if mode == 'workspace-module':
            return prepare_module(repository, data)
        if mode == 'workspace-sources':
            result = repository.sources(data)
            result.pop('descriptions')
            if 'context' in result:
                result['context'] = base64.b64encode(result['context']).decode('ascii')
            return result
        if mode == 'workspace-prepare-configuration':
            return prepare_configuration(repository, data, data['settings'])
        settings = checked_settings(data['settings'])
        if mode == 'workspace-initialize':
            return initialize(repository, data, settings)
        if mode == 'workspace-reconcile':
            _, state, binding = refresh_settings(repository, settings)
            return reconcile_state(data, settings, state, binding['platform'])
    raise ValueError('Unknown direct workspace operation')
