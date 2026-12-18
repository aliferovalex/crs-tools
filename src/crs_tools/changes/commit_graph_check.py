"""Verify reviewed fields of the native commit graph without loading it as a tree."""
import hashlib
import re
from uuid import UUID

from crs_tools.metadata.metadata_identifiers import class_id
from crs_tools.formats import native_metadata as native
from crs_tools.changes import packet_builder
from crs_tools.repository import repository_metadata


IDENTITY = ('class_id', 'parent_id', 'owner_id')
WIRE_FIELDS = (*IDENTITY, 'name', 'pos', 'original', 'local')
_HEADER_FIELDS = {1:'features', 2:'relations', 5:'children', 7:'externals'}
_OBJECT_FIELDS = {0:'descriptor', 3:'parent_id', 4:'presence'}
_OPERATION_FIELDS = {8:'active', 9:'requested'}


def validate_descriptions(packet, sources):
    root = class_id('Configuration')
    language = class_id('Language')
    positioned_languages = {proof['id']: proof['position'] for proof in packet['verification']
                            if 'position' in proof and not proof['streams']}
    for row in [*sources.values(), *packet['descriptions'], *packet['requested']]:
        for field in ('id', *IDENTITY):
            UUID(row[field])
        if (not isinstance(row['name'], str) or type(row['pos']) is not int or row['pos'] < 0
                or row.get('deleted', False) is not False
                or any(not re.fullmatch('[0-9a-f]{40}', row[key]) for key in ('original', 'local'))):
            raise ValueError('Invalid commit descriptor')
    for row in packet['descriptions']:
        if row['id'] in sources:
            source = sources[row['id']]
            language_reordered = (row['class_id'] == language and row['name'] == source['name']
                                  and row['pos'] != source['pos']
                                  and positioned_languages.get(row['id']) == row['pos']
                                  and row['local'] == source['local'])
            if (any(row[key] != source[key] for key in (*IDENTITY, 'original'))
                    or row['local'] == row['original'] and not language_reordered):
                raise ValueError('Commit descriptor boundary differs from the source')
        elif row['class_id'] == root or row['original'] != row['local']:
            raise ValueError('Invalid new commit descriptor')
    if any(sources[oid]['class_id'] == root for oid in packet['removed_ids']):
        raise ValueError('Cannot remove the configuration root')


def request_index(packet):
    """Match the two RPC lists by UUID without conflating context with writes."""
    requested = {}
    for row in packet['requested']:
        oid = row['id']
        if oid in requested or str(UUID(oid)) != oid:
            raise ValueError('Invalid or duplicate requested descriptor: ' + oid)
        requested[oid] = row
    for target in packet['descriptions']:
        oid = target['id']
        if oid not in requested:
            raise ValueError('Missing requested descriptor: ' + oid)
        for field in WIRE_FIELDS:
            if requested[oid][field] != target[field]:
                raise ValueError(f'Requested {field} differs from written descriptor: {oid}')
    return requested


def _row_digest(row):
    return hashlib.sha256(native.text_bytes([row])).digest()


def record_bindings(oid, header):
    return {section: _row_digest(row) for section, row in packet_builder.graph_record_rows(oid, header).items()}


def _rows(parser, *, embedded):
    fields = (parser.value() for _ in parser.group_fields())
    count = int(native.val(next(fields, None)))
    seen = set()
    for field in fields:
        if embedded:
            if not isinstance(field, list) or not field:
                raise ValueError('Invalid embedded graph row')
            key, *row = field
        else:
            key, row = field, next(fields, None)
        oid = native.val(key)
        if oid in seen or str(UUID(oid)) != oid:
            raise ValueError('Invalid or duplicate graph object: '+oid)
        if row is None:
            raise ValueError('Missing graph row: '+oid)
        seen.add(oid)
        yield oid, row
    if count != len(seen):
        raise ValueError('Invalid graph map count')


def _reviewed_rows(parser, expected, label, *, embedded=False):
    pending = set(expected)
    for oid, row in _rows(parser, embedded=embedded):
        if oid not in pending:
            raise ValueError(f'Graph {label} has an unexpected object: {oid}')
        pending.remove(oid)
        yield oid, row
    if pending:
        raise ValueError(f'Graph {label} is missing the reviewed object: {min(pending)}')


def _descriptor(oid, row):
    if not isinstance(row, list) or len(row) != 12 or native.val(row[0]) != oid:
        raise ValueError('Invalid graph descriptor: '+oid)
    parent = native.val(row[2])
    if native.val(row[7]) != parent:
        raise ValueError('Graph parent_id differs from descriptor: '+oid)
    return dict(class_id=native.val(row[1]), parent_id=parent, name=native.val(row[3]),
                pos=int(native.val(row[4])), owner_id=native.val(row[8]),
                original=repository_metadata.version_token('6', row[9]).hex(),
                local=repository_metadata.version_token('6', row[10]).hex())


def verify(raw, packet, headers):
    removed = set(packet['removed_ids'])
    requested = request_index(packet)
    for oid in removed:
        requested.pop(oid, None)
    for row in packet.get('retained_form_verification', ()):
        requested[row['id']] = dict(class_id=row['class_id'], parent_id=row['parent_id'],
                                    owner_id=row['owner_id'], name=row['metadata_name'], pos=row['position'])
    marked = headers.keys() | {row['id'] for row in packet.get('retained_language_verification', ())}
    parser = native.Parser(raw.decode('utf-8-sig'))
    for section, _ in enumerate(parser.group_fields()):
        if section in _HEADER_FIELDS:
            label = _HEADER_FIELDS[section]
            for oid, row in _reviewed_rows(parser, headers, label, embedded=section in (1, 2)):
                if _row_digest(row) != headers[oid][section]:
                    raise ValueError(f'Graph {label} differs from verified header: {oid}')
        elif section == 0:
            for oid, row in _reviewed_rows(parser, requested, _OBJECT_FIELDS[section]):
                for field, value in _descriptor(oid, row).items():
                    if field in requested[oid] and requested[oid][field] != value:
                        raise ValueError(f'Graph {field} differs from reviewed descriptor: {oid}')
        elif section == 3:
            for oid, row in _reviewed_rows(parser, requested, _OBJECT_FIELDS[section]):
                if native.val(row) != requested[oid]['parent_id']:
                    raise ValueError(f'Graph parent_id differs from reviewed descriptor: {oid}')
        elif section == 4:
            for oid, row in _reviewed_rows(parser, requested.keys() | removed, _OBJECT_FIELDS[section]):
                if native.val(row) != ('0' if oid in removed else '1'):
                    raise ValueError(f'Graph presence differs from reviewed operation: {oid}')
        elif section in _OPERATION_FIELDS:
            label = _OPERATION_FIELDS[section]
            for oid, row in _reviewed_rows(parser, marked, label):
                if native.val(row) != '1':
                    raise ValueError(f'Graph {label} marker differs from reviewed operation: {oid}')
        elif section == 10:
            if native.val(parser.value()) != str(int(bool(removed))):
                raise ValueError('Graph removal_flag differs from reviewed removals')
            return
        else:
            parser.skip_value()
    raise ValueError('Incomplete native commit graph')
