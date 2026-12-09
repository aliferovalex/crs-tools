"""Validation and feature generation for direct OneScript commit packets."""

import json
import re
from functools import lru_cache
from pathlib import Path
from uuid import UUID

import metadata_identifiers as identifiers
from native_metadata import ZERO
from platform_profiles import version_parts


VERSION = re.compile(r'[0-9a-fA-F]{40}')
ROOT_CLASS = identifiers.class_id('Configuration')


def guid(value):
    require(isinstance(value, str), 'Не заполнен идентификатор в описании объекта.')
    return str(UUID(value))


def require(condition, message):
    if not condition:
        raise ValueError(message)


@lru_cache(maxsize=None)
def dataset(name):
    return json.loads(Path(__file__).with_name(name + '.json').read_text(encoding='utf-8-sig'))


@lru_cache(maxsize=None)
def form_kinds():
    return {'CommonForm', *(key + 'Form' for key in dataset('managed_form_owner_profiles_851'))}


@lru_cache(maxsize=None)
def deletion_parents(kind):
    return tuple(dict.fromkeys(entry['runtime_name'] for entry in dataset('metadata_structure_221')['classes'].values()
            for collection in entry['collections'] if collection['runtime_item_kind'] == kind
            and collection['storage'] == 'stored_name' and collection['native']['status'] != 'unmapped'))


def policy(operation, kind):
    profiles = dataset('object_xml_profiles')
    forms = form_kinds()
    templates = {'Template', 'CommonTemplate'}
    parents = ('Configuration',)
    one = False
    legacy = True
    if operation == 'Создание':
        require(kind in profiles or kind in forms | templates, 'Неподдерживаемый класс создания.')
        if kind == 'Template':
            parents = deletion_parents(kind)
        if kind in forms and kind != 'CommonForm':
            parents = (kind[:-4],)
        one = kind in forms | templates
        legacy = kind != 'Constant'
    elif operation == 'Изменение':
        require(kind in forms | templates | {'CommonModule'}, 'Неподдерживаемый класс изменения внешнего потока.')
    elif operation == 'Удаление':
        require(kind not in ('', 'Configuration'), 'Неподдерживаемый класс удаления.')
        identifiers.class_id(kind)
        parents = deletion_parents(kind)
    elif operation == 'Импорт':
        legacy = False
    else:
        raise ValueError('Неподдерживаемая операция пакета.')
    require(parents, 'Не сопоставлена коллекция родителя удаления.')
    return dict(Операция=operation, ВидОбъекта=kind, ВидРодителя=','.join(parents), ОдинСнимок=one,
                ТолькоLegacy=legacy, ПризнакиНового=operation == 'Создание' and kind != 'Constant' and kind in profiles)


def configuration_inputs(result, snapshots):
    changes, created, removed = (result[key] for key in ('changed_ids', 'new_ids', 'removed_ids'))
    descriptions = result['descriptions']
    require(len(changes) + len(created) == len(descriptions), 'Неверный состав описаний конфигурации.')
    sources = {}
    version = guid(result['repository_version'])
    for index, snapshot in enumerate(snapshots):
        require(guid(snapshot['version']) == version, 'Снимок другой версии конфигурации.')
        oid = guid(snapshot['id'])
        require(oid not in sources, 'Повторный исходный снимок.')
        sources[oid] = index
    indices = []
    for ids, error in ((changes, 'Не найден исходный снимок изменения.'),
                       (removed, 'Не найден исходный снимок удаления.')):
        for oid in map(guid, ids):
            require(oid in sources, error)
            indices.append(sources[oid])
    require(indices, 'Для группы нужны исходные снимки.')
    for row, oid in zip(descriptions[:len(changes)], changes):
        require(guid(row['id']) == guid(oid), 'Неверный порядок изменений конфигурации.')
    for row, oid in zip(descriptions[len(changes):], created):
        require(guid(row['id']) == guid(oid) and guid(oid) not in sources, 'Неверный новый объект конфигурации.')
    parents = [guid(snapshots[sources[guid(oid)]]['parent_id']) for oid in removed]
    parents.extend(guid(row['parent_id']) for row in descriptions[len(changes):])
    features = [dict(id=row['id'], values=[]) for row in descriptions[len(changes):]]
    features.extend(dict(id=oid, values=[]) for oid in dict.fromkeys(parents))
    return dict(sources=indices, deleted=indices[len(changes):], created=list(range(len(changes), len(descriptions))),
                features=features)


def group_members(parts, result):
    require(isinstance(parts, list) and parts, 'Нужны пакеты изменений.')
    for part in parts:
        require(part['operation'] == 'Изменение' and not part['group'], 'Группа принимает отдельные изменения.')
        require(part['sources'] == part['changes'] == 1, 'Неподдерживаемый состав изменения.')
        require(part['repository'] == result['repository'] and part['platform'] == result['platform']
                and guid(part['version']) == guid(result['repository_version']), 'Группа смешивает хранилища или версии.')


def source_versions(data):
    versions = data['versions']
    require(all(value == versions[0] for value in versions), 'Снимки относятся к разным версиям хранилища.')
    operation = data['operation']
    if operation == 'Изменение':
        require(len(versions) == 1, 'Изменение внешнего потока требует один снимок.')
    elif operation == 'Удаление':
        ids = data['ids']
        require(len(ids) >= 2, 'Для удаления нужны снимки объектов и родителя.')
        removed = data.get('removed')
        if removed is None:
            require(len(ids) == 2, 'Не указан полный состав удаления.')
        else:
            require(len(removed) == len(ids) - 1, 'Несогласованный состав удаления.')
            require(list(map(guid, removed)) == list(map(guid, ids[1:])), 'Несогласованный порядок удаления.')
        require(guid(data['parent']) == guid(ids[0]), 'Неверный родитель удаления.')


def kind(row):
    return identifiers.class_labels().get(guid(row['class_id']), '')


def parent_allowed(kinds, class_id):
    return class_id.lower() in {identifiers.class_id(name) for name in kinds.split(',')}


DELETED_OBJECT = {
    None: 'Нельзя использовать удаленный объект хранилища.',
    'capture': 'Нельзя захватить удаленный объект хранилища.',
    'release': 'Нельзя отменить захват удаленного объекта хранилища.',
    'read': 'Нельзя получить удаленный объект хранилища.',
    'commit': 'Нельзя поместить удаленный объект хранилища.',
}


def description(row, *, operation=None):
    require(isinstance(row, dict), 'Не заполнено описание объекта хранилища.')
    for field in ('id', 'class_id', 'parent_id', 'owner_id'):
        guid(row[field])
    require(guid(row['id']) != ZERO, 'Не указан идентификатор объекта хранилища.')
    require(isinstance(row['name'], str) and type(row['deleted']) is bool,
            'Не заполнено описание объекта хранилища.')
    require(not row['deleted'], DELETED_OBJECT[operation])
    require(all(type(row[field]) is int and row[field] >= 0 for field in ('pos', 'version', 'own_version')),
            'Позиция и версии объекта должны быть целыми неотрицательными числами.')
    require(all(VERSION.fullmatch(str(row[field])) for field in ('original', 'local')),
            'Версии объекта должны содержать 40 шестнадцатеричных символов.')
    return row


def identity(row, fields):
    return tuple(guid(row[field]) for field in fields)


def matches_source(before, after, *, name=True, pos=True, fold=True):
    fields = ('id', 'class_id', 'parent_id', 'owner_id')
    return (identity(before, fields) == identity(after, fields)
            and (not name or before['name'] == after['name'])
            and (not pos or before['pos'] == after['pos'])
            and (before['original'].lower() == after['original'].lower() if fold
                 else before['original'] == after['original']))


def validate_group(packet):
    changes, sources = packet['changes'], packet['sources']
    created, removed = packet['created'], packet['removed']
    count = len(changes) - len(created)
    require(changes and sources and count >= 0 and count + len(removed) == len(sources),
            'Несогласованный состав группы.')
    seen = set()
    for before, after in zip(sources[:count], changes[:count]):
        description(before)
        description(after)
        oid = guid(before['id'])
        require(oid not in seen, 'Повторный объект группы.')
        seen.add(oid)
        require(matches_source(before, after, name=not packet['allow_rename'],
                                pos=not (packet['allow_reorder'] or created or removed))
                and after['local'].lower() != after['original'].lower(),
                'Описание группы не соответствует исходному объекту.')
    for row, source in zip(removed, sources[count:]):
        description(row)
        oid = guid(row['id'])
        require(row == source and oid not in seen and guid(row['class_id']) != ROOT_CLASS,
                'Неверный исходный объект удаления группы.')
        seen.add(oid)
    for row, change in zip(created, changes[count:]):
        description(row)
        oid = guid(row['id'])
        require(row == change and oid not in seen and row['original'] == row['local']
                and guid(row['class_id']) != ROOT_CLASS, 'Неверное описание нового объекта группы.')
        seen.add(oid)
    require(guid(packet['root']['id']) == guid(sources[0]['id']), 'Неверное основание группы.')
    source = packet.get('object')
    if source is not None:
        root = packet['root']
        fields = ('id', 'class_id')
        require(identity(source, fields) == identity(root, fields)
                and source['original'].lower() == root['original'].lower(),
                'Неверное основание группового изменения.')


def validate_streams(packet, *, require_new=True):
    profiles = dataset('object_xml_profiles')
    forms = form_kinds()
    form_and_templates = forms | {'Template', 'CommonTemplate'}
    changes = {row['id']: row for row in packet['changes']}
    source_ids = {row['id'] for row in packet['sources']}
    inline = {(row['object_id'], row['name']) for row in packet['inline']}
    names = set()
    has_new = False
    require(isinstance(packet['externals'], list), 'Нужен массив внешних данных.')
    for stream in packet['externals']:
        owner, name = stream['object_id'], stream['name']
        row = changes.get(owner)
        obj_kind = kind(row) if row is not None else ''
        nested = row is not None and obj_kind in forms | {'Template'} and row['parent_id'] == packet['object_id']
        new = owner == packet['object_id'] or nested
        form_or_template = nested or packet['kind'] in form_and_templates
        supported = owner in source_ids and name.startswith(owner + '.')
        if obj_kind == 'CommonModule' or form_or_template and obj_kind in form_and_templates:
            supported |= name == owner + '.0'
        elif obj_kind in profiles and 'modules' in profiles[obj_kind]:
            profile = profiles[obj_kind]
            suffixes = [*profile['modules'].values(), *(file['suffix'] for file in profile.get('files', {}).values())]
            supported |= any(name == owner + suffix for suffix in suffixes)
        suffixes = profiles.get(obj_kind, {}).get('inline_module_suffixes', [])
        if (owner, name) in inline and suffixes:
            guid(name[:36])
            supported |= name[36:] in suffixes
        valid_actions = {0 if form_or_template else 1} if new else ({0, 1} if packet['operation'] == 'Удаление' else {0})
        require(supported and stream['action'] in valid_actions and name not in names,
                'Некорректное описание внешнего потока объекта.')
        require(re.fullmatch(r'[0-9a-f]{40}', stream['version']), 'Неверная версия внешнего текста.')
        names.add(name)
        has_new |= new
    if require_new and packet['kind'] in form_and_templates | {'CommonModule'}:
        require(has_new, 'Отсутствуют внешние данные нового объекта.')
    if packet['kind'] in profiles:
        for row in changes.values():
            if row['parent_id'] == packet['object_id'] and kind(row) in forms | {'Template'}:
                require(row['id'] + '.0' in names, 'Отсутствуют внешние данные вложенного объекта.')


def validate_creation(packet):
    changes, sources, root = packet['changes'], packet['sources'], packet['root']
    require(isinstance(changes, list) and isinstance(sources, list) and isinstance(root, dict)
            and isinstance(packet['code'], str) and len(changes) > len(sources),
            'Неполный пакет создания объекта.')
    if packet['one_snapshot']:
        require(len(sources) == 1, 'Для создания формы нужен один снимок родителя.')
    oid = guid(packet['object_id'])
    if packet['kind'] == 'Constant':
        require(oid == guid(packet['constant_id']), 'UUID пакета изменён.')
    rows = {}
    for row in changes:
        key = guid(description(row)['id'])
        require(key not in rows, 'Повтор UUID в пакете создания объекта.')
        rows[key] = row
    new = rows.get(oid)
    require(new and guid(new['class_id']) == identifiers.class_id(packet['kind'])
            and guid(new['parent_id']) == guid(root['id']) and new['original'] == new['local'],
            'Некорректное описание нового объекта.')
    require(parent_allowed(packet['parent_kinds'], root['class_id']), 'Класс родителя не соответствует операции.')
    checked = set()
    for row in sources:
        key = guid(description(row)['id'])
        require(key in rows and key != oid and key not in checked and matches_source(row, rows[key], fold=False),
                'Пакет не соответствует исходным объектам.')
        checked.add(key)
    collections = {}
    for key in rows.keys() - checked - {oid}:
        row = rows[key]
        child_kind = kind(row)
        require(child_kind in form_kinds() | {'Template'}
                and guid(new['class_id']) in {identifiers.class_id(name) for name in deletion_parents(child_kind)}
                and guid(row['parent_id']) == oid and guid(row['owner_id']) == ZERO
                and row['original'] == row['local'], 'Некорректный вложенный объект в пакете создания.')
        names, positions = collections.setdefault(guid(row['class_id']), (set(), set()))
        require(row['name'].lower() not in names and row['pos'] not in positions,
                'Повтор имени или позиции вложенного объекта.')
        names.add(row['name'].lower())
        positions.add(row['pos'])
    for names, positions in collections.values():
        require(positions == set(range(len(names))), 'Неполный порядок вложенной коллекции.')
    validate_streams(packet)
    require(guid(root['id']) in checked, 'Корень отсутствует в исходных объектах.')


def validate_deletion(packet):
    root, target = map(description, (packet['root'], packet['target']))
    root_id = guid(root['id'])
    require(parent_allowed(packet['parent_kinds'], root['class_id'])
            and guid(target['class_id']) == identifiers.class_id(packet['kind'])
            and guid(target['parent_id']) == root_id and guid(packet['object_id']) == guid(target['id']),
            'Пакет удаления не соответствует дочернему объекту и родителю.')
    removed, sources = packet['removed'], packet['sources']
    require(len(packet['changes']) == 1 and len(sources) == len(removed) + 1 and packet['code'] == '',
            'Неподдерживаемый состав пакета удаления объекта.')
    require(all(row['object_id'] == root['id'] for row in packet['externals']),
            'Изменение внешнего потока должно принадлежать родителю.')
    validate_streams(packet, require_new=False)
    require(removed and sources[0] == root and removed[0] == target and sources[1:] == removed,
            'Несогласованные исходные объекты удаления.')
    tree = {}
    for row in removed:
        oid = guid(description(row)['id'])
        require(oid != root_id and oid not in tree, 'Повторный объект или корень удаления.')
        tree[oid] = guid(row['parent_id'])
    verified = {root_id}
    for oid in tree:
        chain = set()
        while oid not in verified:
            require(oid not in chain, 'Цикл в дереве удаления.')
            require(oid in tree, 'Объект не принадлежит удаляемому дереву.')
            chain.add(oid)
            oid = tree[oid]
        verified.update(chain)
    requested = {}
    for row in packet['requested']:
        oid = guid(description(row)['id'])
        require(oid not in tree and oid not in requested, 'Повторный или удаляемый объект в списке получения.')
        require(oid == root_id or row['original'] == row['local'], 'Посторонний объект изменён в пакете удаления.')
        requested[oid] = row
    parent = description(packet['changes'][0])
    require(requested.get(root_id) == parent and parent['original'] == root['original']
            and parent['local'] != root['local'] and guid(parent['class_id']) == guid(root['class_id']),
            'Неверная версия родителя удаления.')


def validate_import_format(packet):
    for field in ('object_id', 'class_id'):
        guid(packet[field])
    require(all(VERSION.fullmatch(str(packet[key])) for key in ('original', 'local')),
            'Не заполнены контрольные суммы версий помещения.')
    require(isinstance(packet['features'], list), 'Особенности помещения должны быть массивом UUID.')
    for value in packet['features']:
        guid(value)


def validate_single_change(packet):
    source = packet.get('object') or packet.get('root')
    require(source is not None, 'Для проверки изменения нужно описание исходного объекта.')
    source = description(source)
    imported = packet['operation'] == 'Импорт'
    if imported:
        require(packet['format_checked'] is True, 'Сначала успешно прочитайте нативный запрос помещения.')
        validate_import_format(packet)
        expected = guid(packet['class_id'])
    else:
        expected = identifiers.class_id(packet['kind'])
    oid = guid(packet['object_id'])
    require(guid(source['id']) == oid and guid(source['class_id']) == expected
            and guid(packet['class_id']) == expected and source['original'].lower() == packet['original'].lower(),
            'Пакет помещения не соответствует объекту или его исходной версии.')
    if not imported:
        name, version = packet['external_name'], packet['external_version']
        require(name == oid + '.0', 'Пакет не соответствует исходному объекту.')
        require(all(VERSION.fullmatch(value) for value in (packet['original'], packet['local'], version)),
                'Некорректная версия текста модуля.')
        require(packet['local'] != packet['original'] and packet['features'] == [],
                'Неподдерживаемый пакет изменения внешнего потока.')
        expected_stream = dict(name=name, version=version, object_id=packet['object_id'], action=1)
        streams = packet['externals']
        require(len(streams) == 1 and all(streams[0].get(key) == value for key, value in expected_stream.items()),
                'Внешний поток не соответствует пакету изменения.')
    return dict(change=dict(source, original=packet['original'], local=packet['local']))


def validate(packet):
    if packet['group']:
        validate_group(packet)
    elif packet['operation'] == 'Создание':
        validate_creation(packet)
    elif packet['operation'] == 'Удаление':
        validate_deletion(packet)
    else:
        return validate_single_change(packet)
    return {}


def features(packet):
    if packet['group']:
        return packet['group_features']
    values = packet['features'][:]
    operation = packet['operation']
    if operation not in ('Создание', 'Удаление') and not values:
        return []
    if operation == 'Создание' and packet['kind'] == 'Constant' and version_parts(packet['platform'])[:3] > (8, 5, 1):
        values.insert(0, identifiers.feature_id('ConstantCollectionChanged'))
    result = [dict(id=packet['root']['id'], values=values)]
    if packet['new_features']:
        result.append(dict(id=packet['object_id'], values=[]))
    return result


def validate_preflight(sources, targets, observed, user):
    observed = {row['id']: row for row in observed}
    existing = set()
    for source in sources:
        oid = guid(source['id'])
        row = observed[oid]
        descriptor = row['description']
        require(descriptor is not None and descriptor['version'] == source['version']
                and descriptor['original'].lower() == source['original'].lower(),
                'Один из исходных объектов пакета устарел.')
        state = row['state']
        require(state is not None and state['captured'], 'Все исходные объекты пакета должны быть захвачены.')
        require(state['user'].lower() == user.lower(), 'Исходный объект захвачен другим пользователем.')
        existing.add(oid)
    for item in targets:
        oid = guid(item['id'])
        require(oid in existing or observed[oid]['state'] is None, 'UUID нового объекта пакета уже существует.')


def validate_confirmation(targets, sources, removed, observed):
    observed = {row['id']: row for row in observed}
    originals = {guid(row['id']): row for row in sources}
    matched, numbers = [], set()
    for target in targets:
        oid = guid(target['id'])
        row = observed[oid]['description']
        source = originals.get(oid)
        require(row is not None, 'Сервер не подтвердил описание помещённого объекта.')
        require((source is None or row['version'] > source['version'])
                and row['local'].lower()[:32] == target['local'].lower()[:32]
                and row['name'] == target['name'] and row['pos'] == target['pos']
                and identity(row, ('class_id', 'parent_id', 'owner_id')) == identity(target, ('class_id', 'parent_id', 'owner_id')),
                'Не подтверждена новая версия или описание помещённого объекта.')
        numbers.add(row['version'])
        require(len(numbers) == 1, 'Объекты пакета попали в разные версии.')
        matched.append(oid)
    for item in removed:
        require(observed[guid(item['id'])]['state'] is None, 'Удаление объекта пакета не подтверждено.')
    return matched
