"""Incremental I/O for large, line-framed local JSON documents."""
import hashlib
import json
import math
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from crs_tools.runtime import resource_limits as limits


BLOCK_CHARS = 64 * 1024
MAX_LINE_BYTES = 32 * 1024 * 1024
MAX_DEPTH = 128
SPACE = re.compile(r'[ \t\r\n]*')
PUNCTUATION = '{}[],:'
HEADER = b'{"data":\n'


def nonfinite(_):
    raise ValueError('Non-finite commit JSON')


def finite_float(text):
    value = float(text)
    if not math.isfinite(value):
        nonfinite(text)
    return value


def decode(raw):
    def unique(pairs):
        result = {}
        for key,value in pairs:
            if key in result:
                raise ValueError('Duplicate commit JSON key: '+key)
            result[key] = value
        return result
    return json.loads(raw.decode('utf-8-sig'),object_pairs_hook=unique,
                      parse_constant=nonfinite,parse_float=finite_float)


def blocks(value, *, sort_keys=False):
    encoder = json.JSONEncoder(ensure_ascii=False,sort_keys=sort_keys,separators=(',',':'),allow_nan=False)
    parts = []
    length = 0
    for token in encoder.iterencode(value):
        parts.append(token)
        length += len(token)
        if length >= BLOCK_CHARS:
            yield ''.join(parts).encode('utf-8')
            parts.clear()
            length = 0
    if parts:
        yield ''.join(parts).encode('utf-8')


def canonical_hash(value):
    result = hashlib.sha256()
    for block in blocks(value,sort_keys=True):
        result.update(block)
    return result.hexdigest()


def write_document(path, value):
    return write_blocks(path,blocks(value))


def write_sealed(path, data):
    def envelope():
        body_hash = hashlib.sha256()
        yield HEADER.rstrip(b'\n')
        for block in blocks(data,sort_keys=True):
            body_hash.update(block)
            yield block
        yield b',"schema":1,"sha256":"' + body_hash.hexdigest().encode('ascii') + b'"}'
    return write_blocks(path,envelope())


def write_blocks(path, lines):
    path = Path(path)
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent,prefix='.commit-',delete=False) as stream:
            temporary = Path(stream.name)
            file_hash = hashlib.sha256()
            space = limits.OutputSpace(path.parent,purpose='commit JSON')

            def write(raw):
                space.consume(len(raw))
                file_hash.update(raw)
                stream.write(raw)

            for block in lines:
                if len(block)+1 > MAX_LINE_BYTES:
                    raise ValueError('Oversized commit JSON line')
                write(block)
                write(b'\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary,path)
        return file_hash.hexdigest()
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def tokens(stream, size, checksum):
    decoder = json.JSONDecoder(parse_constant=nonfinite,parse_float=finite_float)
    count = 0
    while True:
        raw = stream.readline(MAX_LINE_BYTES+1)
        if not raw:
            break
        if len(raw) > MAX_LINE_BYTES:
            raise ValueError('Oversized commit JSON line')
        line = raw.decode('utf-8-sig' if count == 0 else 'utf-8')
        count += len(raw)
        if count > size:
            raise ValueError('Commit JSON changed while reading')
        checksum.update(raw)
        position = 0
        while True:
            position = SPACE.match(line,position).end()
            if position == len(line):
                break
            char = line[position]
            if char in PUNCTUATION:
                yield char,None
                position += 1
            else:
                value,position = decoder.raw_decode(line,position)
                yield 'scalar',value
    if count != size:
        raise ValueError('Commit JSON changed while reading')


def read_large(stream, size):
    """Keep JSON tokens local to a line, and hash exactly the parsed bytes."""
    digest = hashlib.sha256()
    source = tokens(stream,size,digest)
    eof = (None,None)

    def value(token,depth):
        kind,raw = token
        if kind == 'scalar':
            return raw
        if depth >= MAX_DEPTH:
            raise ValueError('Commit JSON nesting is too deep')
        if kind == '{':
            rows = {}
            entry = next(source,eof)
            if entry[0] == '}':
                return rows
            while True:
                if entry[0] != 'scalar' or not isinstance(entry[1],str) or next(source,eof)[0] != ':':
                    raise ValueError('Invalid commit JSON object')
                key = entry[1]
                if key in rows:
                    raise ValueError('Duplicate commit JSON key')
                rows[key] = value(next(source,eof),depth+1)
                separator = next(source,eof)[0]
                if separator == '}':
                    return rows
                if separator != ',':
                    raise ValueError('Invalid commit JSON object separator')
                entry = next(source,eof)
        if kind == '[':
            rows = []
            entry = next(source,eof)
            if entry[0] == ']':
                return rows
            while True:
                rows.append(value(entry,depth+1))
                separator = next(source,eof)[0]
                if separator == ']':
                    return rows
                if separator != ',':
                    raise ValueError('Invalid commit JSON array separator')
                entry = next(source,eof)
        raise ValueError('Invalid commit JSON value')

    result = value(next(source,eof),0)
    if next(source,eof) != eof:
        raise ValueError('Trailing commit JSON data')
    return result,digest.hexdigest()
