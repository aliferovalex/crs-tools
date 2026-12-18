"""Read scalar XML type names."""

Q='{http://v8.1c.ru/8.1/data/core}'
CONFIG_NAMESPACE='http://v8.1c.ru/8.1/data/enterprise/current-config'


def canonical(qname):
    if qname==(CONFIG_NAMESPACE,'AnyRef'):return CONFIG_NAMESPACE,'AnyIBRef'
    return qname


def text(node):
    if node.attrib or len(node):raise ValueError('Unsupported Type structure')
    return node.text or ''
