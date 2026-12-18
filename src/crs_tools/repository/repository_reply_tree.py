"""Compatibility tree for the public OneScript XML report result."""
import base64
from dataclasses import dataclass, field
from pathlib import Path
from xml.parsers import expat

from crs_tools.runtime import resource_limits as limits


def mapping(kind, values):
    return dict(kind=kind, entries=[dict(name=name, value=value) for name, value in values.items()])


def xml_name(name, *, qualified=False):
    parts = name.split('|')
    if len(parts) == 3:
        _, local, prefix = parts
        return f'{prefix}:{local}' if qualified else local
    return parts[-1]


@dataclass
class Node:
    name: str
    attributes: dict = field(default_factory=dict)
    children: dict = field(default_factory=dict)
    repeated: list = field(default_factory=list)
    pending: list = field(default_factory=list)
    text: str = None

    def finish_text(self):
        if self.pending:
            data = ''.join(self.pending)
            self.pending.clear()
            if data.strip():
                self.text = data

    def add_child(self, name, value):
        if self.repeated or self.children.get(name) is not None:
            if not self.repeated:
                self.repeated.extend(mapping('map', {key: item}) for key, item in self.children.items())
                self.children.clear()
            self.repeated.append(mapping('map', {name: value}))
        else:
            self.children[name] = value

    def value(self):
        children = self.repeated or (mapping('map', self.children) if self.children else None)
        if not self.attributes:
            if children is None:
                return self.text
            if self.text is None:
                return children
        properties = {}
        if self.attributes:
            properties['_Атрибуты'] = mapping('map', self.attributes)
        if children is not None:
            properties['_Элементы'] = children
        if self.text is not None:
            properties['_Значение'] = self.text
        return mapping('structure', properties)


def read(path):
    path = Path(path)
    budget = limits.get('message_bytes')
    if path.stat().st_size > budget:
        raise ValueError('XML response exceeds message byte limit')
    parser = expat.ParserCreate(namespace_separator='|')
    parser.namespace_prefixes = True
    stack = [Node('')]
    declarations = {}
    error = None

    def namespace(prefix, uri):
        declarations['xmlns' if prefix is None else 'xmlns:'+prefix] = (uri or '').strip()

    def start(name, attrs):
        if len(stack) > 64:
            raise ValueError('Excessive repository XML nesting')
        stack[-1].finish_text()
        attributes = declarations.copy()
        declarations.clear()
        attributes.update((xml_name(key, qualified=True), value.strip()) for key, value in attrs.items())
        stack.append(Node(xml_name(name), attributes))

    def end(_name):
        nonlocal error
        node = stack.pop()
        node.finish_text()
        if len(stack) == 1 and node.name == 'call_exception':
            encoded = ''.join((node.text or '').split())
            error = base64.b64decode(encoded, validate=True).decode('utf-8-sig')
        stack[-1].add_child(node.name, node.value())

    def characters(text):
        stack[-1].pending.append(text)

    def text_boundary(*_args):
        stack[-1].finish_text()

    def forbidden(*_args):
        raise ValueError('DTD and entity declarations are forbidden')

    parser.StartNamespaceDeclHandler = namespace
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = characters
    parser.CommentHandler = parser.ProcessingInstructionHandler = text_boundary
    parser.StartCdataSectionHandler = parser.EndCdataSectionHandler = text_boundary
    parser.StartDoctypeDeclHandler = parser.EntityDeclHandler = parser.ExternalEntityRefHandler = forbidden
    try:
        with path.open('rb') as source:
            consumed = 0
            for block in iter(lambda: source.read(64 * 1024), b''):
                consumed += len(block)
                if consumed > budget:
                    raise ValueError('XML response exceeds message byte limit')
                parser.Parse(block, False)
        parser.Parse(b'', True)
    except expat.ExpatError:
        raise ValueError('Malformed repository response XML') from None
    return dict(error=error, tree=None if error is not None else stack[0].value())
