"""Byte-preserving three-way updates of existing task modules."""
from pathlib import Path
import re
import tempfile


class Conflict(ValueError):
    """The three inputs do not prove an independent line edit."""


def _lines(data):
    # Split on LF only, retaining the BOM, CRLF and missing final newline.
    chunks = data.split(b'\n')
    return [s + b'\n' for s in chunks[:-1]] + ([chunks[-1]] if chunks[-1] else [])


def _edits(git, original, changed):
    """Return zero-based half-open edits. Git's normal merge groups adjacent lines."""
    with tempfile.TemporaryDirectory(prefix='crs-lines-') as folder:
        left, right = Path(folder) / 'base', Path(folder) / 'side'
        left.write_bytes(original)
        right.write_bytes(changed)
        diff = git.execute('diff', '--no-index', '--no-color', '--no-ext-diff', '--no-textconv',
                           '--no-indent-heuristic', '--minimal', '--text', '--inter-hunk-context=0',
                           '-U0', '--', left, right, allowed=(0, 1)).stdout
    lines = _lines(changed)
    edits = []
    for hunk in re.finditer(rb'(?m)^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@', diff):
        start, length, pos, count = map(int, hunk.groups(b'1'))
        start -= int(length > 0)
        pos -= int(count > 0)
        edits.append((start, start + length, b''.join(lines[pos:pos + count])))
    return edits


def _apply(lines, edits):
    result = []
    cursor = 0
    insertion = None
    for start, end, value in edits:
        if start < cursor or start == end == insertion:
            raise Conflict('Competing module edits')
        result.extend(lines[cursor:start])
        result.append(value)
        cursor = end
        insertion = start if start == end else None
    result.extend(lines[cursor:])
    chunks = [chunk for chunk in result if chunk]
    if any(not chunk.endswith(b'\n') for chunk in chunks[:-1]):
        raise Conflict('Unterminated line before an insertion')
    return b''.join(chunks)


def merge_lines(git, base, local, incoming):
    for raw in (base, local, incoming):
        if b'\0' in raw:
            raise Conflict('Binary module')
        raw.decode('utf-8')
    if local == base:
        return incoming
    if incoming == base or incoming == local:
        return local
    lines = _lines(base)
    edits = set()
    for side in (local, incoming):
        changes = _edits(git, base, side)
        if _apply(lines, changes) != side:
            raise Conflict('Incomplete line diff')
        edits.update(changes)
    return _apply(lines, sorted(edits))
