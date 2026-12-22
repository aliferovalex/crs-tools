"""Local BSL Language Server batch analysis."""
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from urllib.request import url2pathname
from zipfile import ZipFile

from crs_tools.runtime.resource_limits import file_digest
from crs_tools.workspace.environment_snapshot import checked_path


METHOD = re.compile(r'^\s*(?:Процедура|Функция|Procedure|Function)\s+(\w+)', re.I)
END = re.compile(r'^\s*(?:КонецПроцедуры|КонецФункции|EndProcedure|EndFunction)\b', re.I)
LEVELS = {'Error': 4, 'Warning': 3, 'Information': 2, 'Hint': 1}
METRICS = {'LineLength', 'MethodSize', 'CognitiveComplexity', 'CyclomaticComplexity', 'NumberOfParams'}


def digest(raw):
    return sha256(raw).hexdigest()


def identity(data):
    return digest(json.dumps(data, sort_keys=True, ensure_ascii=False).encode())


def settings(value, base):
    flags = {'bslls','v8std','exclude_vendor_locked'}
    if (not isinstance(value, dict) or set(value) - flags - {'java','jar','rules','context','timeout_seconds'}
            or any(type(value.get(k, False)) is not bool for k in flags)):
        raise ValueError('Invalid diagnostics options')
    if not value.get('bslls') and not value.get('v8std'):
        return None
    result = dict(value)
    for k in ('java', 'jar', 'rules'):
        if k == 'rules' and k not in value:
            continue
        if not isinstance(value.get(k), str) or not value[k].strip():
            raise ValueError('Missing diagnostics setting: ' + k)
        result[k] = (base / value[k]).resolve()
    limit = result.setdefault('timeout_seconds', 900)
    if type(limit) is not int or not 1 <= limit <= 86400 or not isinstance(value.get('context',''), str):
        raise ValueError('Invalid diagnostics context or timeout')
    return result


def profile(config):
    with ZipFile(config['jar']) as archive:
        manifest = archive.read('META-INF/MANIFEST.MF').decode()
    version = re.search(r'^Implementation-Version: ([^\r\n]+)', manifest, re.M)
    if not version:
        raise ValueError('Unknown analyzer version')
    rules = config['rules'].read_bytes() if config.get('rules') else b''
    binary = file_digest(config['jar'])
    return dict(schema=1, version=version[1], jar=binary,
                rules=digest(rules), context=config.get('context',''), java=digest(config['java'].read_bytes()))


def findings(raw, diagnostics):
    lines = raw.decode('utf-8-sig').splitlines() + ['']
    method = ''
    methods = []
    for line in lines:
        match = METHOD.match(line)
        if match:
            method = match[1]
        methods.append(method)
        if END.match(line):
            method = ''
    result = []
    for item in diagnostics:
        point = item['range']
        start, end = point['start']['line'], point['end']['line']
        rule, severity = item['code'], item['severity']
        if not 0 <= start <= end < len(lines) or not isinstance(rule, str) or severity not in LEVELS:
            raise ValueError('Invalid diagnostic')
        text = lines[start].strip()
        metric = None
        if rule == 'LineLength':
            metric = len(lines[start])
        elif rule in METRICS:
            number = re.search(r'\d+', item['message'])
            metric = int(number[0]) if number else None
        anchor = '' if rule in METRICS - {'LineLength'} else text
        result.append(dict(rule=rule, method=methods[start], severity=severity, message=item['message'],
                           start=start+1, end=end+1, column=point['start']['character']+1,
                           end_column=point['end']['character']+1, anchor=digest(anchor.encode()), metric=metric))
    return result


def analyze(config, files, timeout):
    with TemporaryDirectory(prefix='crs-diagnostics-') as name:
        work = Path(name).resolve()
        source = work/'modules'
        for path, data in files.items():
            dest = source/checked_path(path)
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open('xb') as f:
                f.write(data)
        cmd = [str(config['java']), '-Xmx2g', '-XX:ActiveProcessorCount=4', '-jar', str(config['jar']),
               'analyze', '-q', '-r', 'json', '-s', str(source), '-o', str(work)]
        if config.get('rules'):
            cmd.extend(['-c', str(config['rules'])])
        subprocess.run(cmd, cwd=work, timeout=timeout, check=True, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        report = json.loads((work/'bsl-json.json').read_bytes())
        result = {}
        for record in report['fileinfos']:
            uri = urlsplit(record['path'])
            if uri.scheme != 'file' or uri.netloc:
                raise ValueError('Invalid diagnostic path')
            path = Path(url2pathname(uri.path)).resolve().relative_to(source).as_posix()
            if path not in files or path in result:
                raise ValueError('Unexpected diagnostic file')
            result[path] = findings(files[path], record['diagnostics'])
        if result.keys() != files.keys():
            raise ValueError('Incomplete BSL analysis')
        return result
