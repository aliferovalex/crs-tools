"""Project the CF exchange participant list from two verified historical states."""

from crs_tools.changes import partial_delta_inventory as inventory, partial_exchange_content as content
from crs_tools.exports import historical_types
from crs_tools.metadata import metadata_identifiers, native_resource_references


_MODES = {value:name for name,value in content.MODES.items()}
_END = b'</ExchangePlanContent>'


def standalone(step, predecessor=None):
    """Select a stream-only receipt. The predecessor will still be checked separately."""
    if len(step.objects) != 1:
        return False
    (oid, owner), = step.objects.items()
    key = oid+content.SUFFIX
    if (not step.packed.keys() <= {key} or key not in owner['externals']
            or owner['class_id'] != metadata_identifiers.class_id('ExchangePlan')):
        return False
    # The receipt may return to the pinned head, leaving the overlay empty.
    previous = predecessor.state['objects'].get(oid) if predecessor else None
    return key in step.packed or bool(previous and previous['externals'].get(key) != owner['externals'][key])


def _members(view, modes, verified):
    result, seen = {}, set()
    for oid in sorted(modes):
        kind, name, _ = verified[oid]
        label = kind+'.'+name
        if (view.state['objects'][oid]['parent_id'] != view.state['root_id']
                or not name.isidentifier() or label.casefold() in seen):
            raise ValueError('Ambiguous or unsupported exchange participant: '+oid)
        seen.add(label.casefold())
        result[label] = _MODES[modes[oid]]
    return result


def _items(members):
    return b''.join(('\t<Item>\r\n\t\t<Metadata>'+name+'</Metadata>\r\n'
                     '\t\t<AutoRecord>'+mode+'</AutoRecord>\r\n\t</Item>\r\n').encode()
                    for name, mode in members.items())


def project(left, right, key, path, original):
    """Check all recording modes and reproduce the exporter's UUID order."""
    before, after = (native_resource_references.exchange_plan_modes(
        historical_types.body_bytes(view,key)) for view in (left,right))
    prior = historical_types.registered(left,before)
    old = _members(left,before,prior)
    submitted = content.members(path,original)
    if submitted != old:
        raise ValueError('Exchange content differs from its native predecessor')
    suffix = _items(submitted)+_END
    if not original.endswith(b'\r\n'+suffix):
        raise ValueError('Unsupported exchange content formatting')

    # A name may be reused only for the same registered class, parent and body.
    a,b = left.state,right.state
    root = b['root_id']
    if a['entries'][root] != b['entries'][root]:
        inventory.registered(root,'Configuration',historical_types.body_bytes(right,root),
                             b['objects'],b['platform'])
    names = {}
    for oid in before.keys() & after.keys():
        first, last = a['objects'][oid],b['objects'].get(oid)
        if not last or any(first[f] != last[f] for f in ('parent_id','class_id')):
            raise ValueError('Changed exchange participant binding: '+oid)
        if a['entries'][oid] == b['entries'][oid]:
            names[oid] = prior[oid]
        elif first['local'] == last['local']:
            raise ValueError('Exchange participant changed under unchanged token')
    missing = after.keys() - names.keys()
    if missing:
        names.update(historical_types.registered(right,missing))
    target = _members(right,after,names)
    result = original[:-len(suffix)]+_items(target)+_END
    if content.members(path,result) != target:
        raise ValueError('Incomplete projected exchange content')
    return result
