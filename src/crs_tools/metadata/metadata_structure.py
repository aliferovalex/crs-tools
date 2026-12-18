"""Read the schema-derived metadata map without activating unverified layouts."""
from crs_tools.formats.native_metadata import ZERO
import copy,json
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def object_profiles():
    """Shared class, module and resource declarations for conversion and commit rules."""
    return json.loads(Path(__file__).with_name('object_xml_profiles.json').read_text(encoding='utf-8-sig'))


@lru_cache(maxsize=1)
def _map():
    return json.loads(Path(__file__).with_name('metadata_structure_221.json').read_text(encoding='utf-8-sig'))


def classes():return copy.deepcopy(_map()['classes'])


def profile(kind):
    matches=[v for v in _map()['classes'].values() if kind in (v['xml_name'],v['runtime_name'])]
    if len(matches)!=1:raise ValueError('Unknown or ambiguous metadata schema class: '+kind)
    return copy.deepcopy(matches[0])


@lru_cache(maxsize=256)
def xml_name(kind):
    """Translate a known repository label for use in XML paths and selectors."""
    try:
        return profile(kind)['xml_name']
    except ValueError:
        return kind


def automatic_owners():
    return frozenset(v['runtime_name'] for v in _map()['classes'].values() if v['automatic_deletion_supported'])


def parents_of(kind):
    return [(v['xml_name'],c['xml_name'],c['storage']) for v in _map()['classes'].values() for c in v['collections']
            if kind in (c['item_type'],c['runtime_item_kind'])]


@lru_cache(maxsize=None)
def deletion_parents(kind):
    return tuple(dict.fromkeys(entry['runtime_name'] for entry in _map()['classes'].values()
            for collection in entry['collections'] if collection['runtime_item_kind'] == kind
            and collection['storage'] == 'stored_name' and collection['native']['status'] != 'unmapped'))


def stored_routes(root='Configuration'):
    """Reachable schema routes, not a claim of verified compiler support."""
    visited=set();result=[]
    def visit(kind):
        owner=profile(kind);name=owner['xml_name']
        if name in visited:return
        visited.add(name)
        for row in owner['collections']:
            if row['storage']=='stored_name':
                result.append(dict(owner=name,collection=row['xml_name'],item=row['item_type'],class_id=row.get('item_class_id')))
            visit(row['item_type'])
    visit(root)
    return sorted(result,key=lambda row:(row['owner'],row['collection']))


def bound_class_id(record,objects,source_hint=None):
    if record['parent_id']==ZERO:return profile(record['kind'])['class_id']
    parent=objects[record['parent_id']]
    rules=[row for row in profile(parent['kind'])['collections'] if row['storage']=='stored_name' and row['item_type']==record['kind']]
    values={row['item_class_id'] for row in rules if row.get('item_class_id')}
    if len(values)>1:raise ValueError('Ambiguous stored metadata class: '+record['kind'])
    bindings={value for value in (next(iter(values),None),record.get('_class_id'),objects.get(record.get('id'),{}).get('_class_id'),source_hint) if value}
    if len(bindings)>1:raise ValueError('Bound metadata class differs from schema/source: '+record['kind'])
    if bindings:return next(iter(bindings))
    raise ValueError('Missing stored metadata class: '+record['kind'])


def folder(tag):
    """Return the Designer XML directory for a metadata element name."""
    return {
        'BusinessProcess': 'BusinessProcesses',
        'FilterCriterion': 'FilterCriteria',
        'ChartOfAccounts': 'ChartsOfAccounts',
        'ChartOfCharacteristicTypes': 'ChartsOfCharacteristicTypes',
        'ChartOfCalculationTypes': 'ChartsOfCalculationTypes',
    }.get(tag, tag if tag.endswith('s') else tag + 's')
