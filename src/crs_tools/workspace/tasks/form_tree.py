"""Reconcile active managed-form controls before merging their XML properties."""
from collections import defaultdict
from xml.etree import ElementTree as ET

from crs_tools.formats import xml_namespaces
from crs_tools.changes.xml_compare import FORM, XML_START_TAG, element_spans, indent_element_containers, known_version

ITEMS = FORM + 'ChildItems'
ROOT = ''


class Tree:
    """An item has one stable id. Its list belongs to a control or its inline helper."""

    def __init__(self, data):
        self.data = data
        root, scopes = xml_namespaces.parse(data.decode('utf-8-sig'))
        if root.tag != FORM + 'Form' or not known_version(root):
            raise ValueError('Expected managed form')
        self.nodes = {ROOT: root}
        self.parent = {}
        self.groups = {}
        self.sequences = {}
        self.bindings = {}
        self.names = {}
        visual_ids = set()

        def identify(item):
            uid, name = item.get('id'), item.get('name', '').casefold()
            if not uid or not name or uid in visual_ids or name in self.names:
                raise ValueError('Missing or reused control identity')
            self.names[name] = uid
            visual_ids.add(uid)
            return uid

        def visit(node, owner, helpers):
            for field in node:
                if field.tag == ITEMS:
                    group = (owner, helpers)
                    if group in self.groups or field.attrib or scopes.declarations[field]:
                        raise ValueError('Ambiguous child collection')
                    self.groups[group] = field
                    self.sequences[group] = tuple(item.get('id') for item in field)
                    for item in field:
                        if not item.tag.startswith(FORM):
                            raise ValueError('Unexpected control namespace')
                        uid = identify(item)
                        self.nodes[uid] = item
                        self.parent[uid] = group
                        self.bindings[uid] = scopes[field]
                        visit(item, uid, ())
                elif (field.tag.startswith(FORM) and field.tag != FORM + 'BaseForm'
                      and field.get('id') and field.get('name')):
                    identify(field)
                    visit(field, owner, helpers + ((field.tag, field.get('id'), field.get('name')),))

        visit(root, ROOT, ())
        selected = {child for owner in self.nodes.values() for child in owner}
        self.spans = spans = element_spans(data, root, selected | set(self.nodes.values()) | set(self.groups.values()))
        self.ranges = {key: spans[n] for key, n in self.nodes.items()}
        self.ranges[ROOT] = (0, len(data))
        self.slots = {key: spans[n] for key, n in self.groups.items()}
        self.prefix = {}
        self.tail = {}
        for group, (start, end) in self.slots.items():
            first = data.index(b'>', start) + 1
            if data[first-2:first] == b'/>':
                self.tail[group] = b''
                continue
            for uid in self.sequences[group]:
                left, right = self.ranges[uid]
                self.prefix[uid] = data[first:left]
                if self.prefix[uid].strip():
                    raise ValueError('Non-whitespace between controls')
                first = right
            self.tail[group] = data[first:data.rindex(b'</', start, end)]
            if self.tail[group].strip():
                raise ValueError('Unsupported child collection content')

    def insert_group(self, uid, template, group, block):
        """Locate the first collection before its next sibling, or at the end of the owner."""
        if group[1]:
            raise ValueError('Missing inline collection anchor')
        first, last = template.slots[group]
        prefix = template.data[:first]
        block = prefix[len(prefix.rstrip()):] + block
        owner = template.nodes[uid]
        siblings = list(owner)
        following = siblings[siblings.index(template.groups[group]) + 1:]
        start, end = self.spans[self.nodes[uid]]
        if following:
            matches = self.nodes[uid].findall(following[0].tag)
            if len(matches) != 1:
                raise ValueError('Ambiguous child collection position')
            at = self.spans[matches[0]][0]
        elif self.data[end-2:end] == b'/>':
            tag = self.data[start+1:end-2].split()[0]
            closing = template.data.rindex(b'</', last, template.spans[owner][1])
            padding = template.data[last:closing]
            if padding.strip():
                raise ValueError('Unexpected content after child collection')
            return end-2, end, b'>' + block + padding + b'</' + tag + b'>'
        else:
            at = self.data.rindex(b'</', start, end)
        at = len(self.data[:at].rstrip())
        return at, at, block

    def self_closing(self, uid):
        _, end = self.spans[self.nodes[uid]]
        return self.data[end-2:end] == b'/>'

    def remove_group(self, group, trees):
        """The last item may remove the wrapper and collapse an otherwise empty owner."""
        uid, helpers = group
        a, b = self.slots[group]
        owner = self.nodes[uid]
        if (not helpers and len(owner) == 1
                and any(t.self_closing(uid) for t in trees if uid in t.nodes)):
            start, end = self.spans[owner]
            opening_end = XML_START_TAG.match(self.data, start).end()
            if self.data[opening_end:a].strip() or self.data[b:self.data.rindex(b'</', start, end)].strip():
                raise ValueError('Control has additional content')
            return opening_end - 1, end, b'/>'
        return len(self.data[:a].rstrip()), b, b''

    def raw(self, uid):
        start, end = self.ranges[uid]
        return self.data[start:end]

    def moved(self, uid, other):
        group = self.parent[uid]
        if group != other.parent[uid]:
            return True
        a, b = self.sequences[group], other.sequences[group]
        shared = set(a).intersection(b)
        return shared.intersection(a[:a.index(uid)]) != shared.intersection(b[:b.index(uid)])


def _members(trees, choose):
    base, left, right = trees
    names, parents = {}, {}
    for uid in base.parent.keys() | left.parent.keys() | right.parent.keys():
        present = [tree for tree in trees if uid in tree.parent]
        signatures = {(t.nodes[uid].tag, t.nodes[uid].get('name')) for t in present}
        if len(signatures) != 1 or any(t.bindings[uid] != present[0].bindings[uid] for t in present):
            raise ValueError('Changed control identity or namespace context')
        name = signatures.pop()[1].casefold()
        if names.setdefault(name, uid) != uid:
            raise ValueError('Reused control name')
        if uid not in base.parent:
            if len(present) == 2 and left.raw(uid) != right.raw(uid):
                raise ValueError('Competing control additions')
        elif len(present) != 3:
            if len(present) == 2 and (base.raw(uid) != present[1].raw(uid) or base.moved(uid, present[1])):
                raise ValueError('Deleted control edited or moved')
            continue
        else:
            for moved, other in ((left, right), (right, left)):
                if (moved.parent[uid] != base.parent[uid] == other.parent[uid]
                        and base.moved(uid, other)):
                    raise ValueError('Conflicting control destinations')
        parents[uid] = choose(*(t.parent.get(uid) for t in trees))
    return parents


def _order(trees, group, members, choose):
    """Combine independent reorder blocks and anchor new runs between retained siblings."""
    rows = [tuple(x for x in t.sequences.get(group, ()) if x in members) for t in trees]
    stable = members.intersection(*rows)
    core = [tuple(x for x in row if x in stable) for row in rows]
    order, start = [], 0
    prefixes = [set() for _ in core]
    for i, ids in enumerate(zip(*core), 1):
        for prefix, uid in zip(prefixes, ids):
            prefix.add(uid)
        if prefixes[0] == prefixes[1] == prefixes[2]:
            order.extend(choose(*(seq[start:i] for seq in core)))
            start = i
            for prefix in prefixes:
                prefix.clear()
    anchors = list(zip([None] + order, order + [None]))
    runs = {}
    for row in rows[1:]:
        before, pending = None, []
        for uid in (*row, None):
            if uid is not None and uid not in stable:
                pending.append(uid)
                continue
            if pending:
                gap = (before, uid)
                if runs.setdefault(gap, pending) != pending:
                    raise ValueError('Ambiguous insertion order')
                pending = []
            before = uid
    result = []
    for gap in anchors:
        result.extend(runs.pop(gap, ()))
        if gap[1] is not None:
            result.append(gap[1])
    if runs or len(result) != len(members) or set(result) != members:
        raise ValueError('Unresolved control order')
    return tuple(result)


def _project(trees, parents, sequences):
    """Align the three XML inputs to one checked hierarchy, retaining their own properties."""
    by_owner = defaultdict(list)
    for group in sequences:
        by_owner[group[0]].append(group)
    donors = {uid: next(t for t in trees if t.parent.get(uid) == group)
              for uid, group in parents.items()}

    def render(tree, uid, seen):
        if uid in seen:
            raise ValueError('Control hierarchy cycle')
        seen.add(uid)
        source = tree if uid in tree.nodes else donors[uid]
        start, end = source.ranges[uid]
        changes = []
        for group in by_owner[uid]:
            order = sequences[group]
            slots = [t for t in trees if group in t.slots]
            missing = any(group not in t.slots and uid in t.nodes for t in trees)
            if group not in source.slots and not order:
                continue
            if not order and missing:
                changes.append(source.remove_group(group, trees))
                continue
            template = next((t for t in slots if t.sequences[group] == order), None)
            if template is None:
                template = next((t for t in slots if t.sequences[group]), slots[0])
            first, last = template.slots[group]
            opening = template.data[first:template.data.index(b'>', first)+1]
            closing = template.data[template.data.rindex(b'</', first, last):last] if not opening.endswith(b'/>') else b''
            chunks = [opening]
            for item in order:
                spacing = template if template.parent.get(item) == group else donors[item]
                chunks.extend((spacing.prefix[item], render(tree, item, seen)))
            chunks.extend((template.tail[group], closing))
            block = b''.join(chunks)
            if group in source.slots:
                changes.append((*source.slots[group], block))
            else:
                changes.append(source.insert_group(uid, template, group, block))
        parts = []
        for a, b, raw in sorted(changes):
            if not start <= a <= b <= end:
                raise ValueError('Invalid child collection range')
            parts.extend((source.data[start:a], raw))
            start = b
        return b''.join(parts) + source.data[start:end]

    for tree in trees:
        seen = set()
        result = render(tree, ROOT, seen)
        if seen != parents.keys() | {ROOT}:
            raise ValueError('Unreachable control or missing parent')
        yield result


def _indent_moved(raw, moved):
    """Normalize structural gaps of moved subtrees only, never the inherited form."""
    tree = Tree(raw)
    if not moved <= tree.nodes.keys():
        raise ValueError('Missing moved control')
    selected = {child for uid in moved for child in tree.nodes[uid].iter()}
    return indent_element_containers(raw, tree.nodes[ROOT], selected=selected)


def reconcile(inputs, choose, merge_aligned):
    """Called only after all inputs have passed the managed XML parser."""
    try:
        trees = [Tree(raw) for raw in inputs]
        if trees[0].sequences == trees[1].sequences == trees[2].sequences:
            raise ValueError('No control structure change to reconcile')
        parents = _members(trees, choose)
        members = defaultdict(set)
        for uid, group in parents.items():
            members[group].add(uid)
        groups = set().union(*(t.groups for t in trees))
        sequences = {g: _order(trees, g, members[g], choose) for g in groups
                     if g[0] == ROOT or g[0] in parents}
        aligned = tuple(_project(trees, parents, sequences))
        try:
            result = merge_aligned(*aligned, form=True)
        except ValueError:
            moved = {uid for uid, group in parents.items()
                     if uid in trees[0].parent and trees[0].parent[uid] != group}
            if not moved:
                raise
            result = merge_aligned(*(_indent_moved(raw, moved) for raw in aligned), form=True)
        verified = Tree(result)
        if verified.parent != parents or any(verified.sequences.get(g, ()) != seq for g, seq in sequences.items()):
            raise ValueError('Merged control hierarchy failed verification')
        return result
    except (RecursionError, ET.ParseError) as exc:
        raise ValueError('Invalid managed form hierarchy') from exc
