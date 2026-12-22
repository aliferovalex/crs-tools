"""Local rule identities, v8std references and the per-module index of diagnostic reports."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re


SNAPSHOT = Path(__file__).with_name('diagnostic_rules.json')
EQUIVALENCES = Path(__file__).with_name('diagnostic_equivalences.json')
RULE_ID = re.compile(r'([a-z][a-z0-9_-]*):([A-Za-z0-9_][A-Za-z0-9_.-]*)')
STANDARD = re.compile(r'https://v8std\.ru/std/([1-9][0-9]*)/(?:#[A-Za-z0-9_.-]+)?')
SCHEMA = """
CREATE TABLE IF NOT EXISTS analyzers (
  id TEXT PRIMARY KEY NOT NULL);
CREATE TABLE IF NOT EXISTS analyzer_versions (
  analyzer TEXT NOT NULL REFERENCES analyzers(id), version TEXT NOT NULL,
  PRIMARY KEY(analyzer,version));
CREATE TABLE IF NOT EXISTS rules (
  analyzer TEXT NOT NULL REFERENCES analyzers(id), code TEXT NOT NULL,
  v8std_known INTEGER CHECK(v8std_known IN (0,1)),
  PRIMARY KEY(analyzer,code));
CREATE TABLE IF NOT EXISTS standards (
  id TEXT PRIMARY KEY NOT NULL, url TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS rule_standards (
  analyzer TEXT NOT NULL, code TEXT NOT NULL, standard TEXT NOT NULL REFERENCES standards(id),
  url TEXT NOT NULL, PRIMARY KEY(analyzer,code,standard,url),
  FOREIGN KEY(analyzer,code) REFERENCES rules(analyzer,code));
CREATE INDEX IF NOT EXISTS by_standard ON rule_standards(standard,analyzer,code);
CREATE TABLE IF NOT EXISTS catalog_import (
  source TEXT PRIMARY KEY NOT NULL, digest TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS report_analyzers (
  report TEXT PRIMARY KEY NOT NULL REFERENCES reports(fingerprint), analyzer TEXT NOT NULL,
  version TEXT NOT NULL, UNIQUE(report,analyzer),
  FOREIGN KEY(analyzer,version) REFERENCES analyzer_versions(analyzer,version));
CREATE TABLE IF NOT EXISTS report_rules (
  report TEXT NOT NULL, path TEXT NOT NULL, analyzer TEXT NOT NULL, code TEXT NOT NULL,
  occurrences INTEGER NOT NULL CHECK(occurrences > 0),
  PRIMARY KEY(report,path,analyzer,code),
  FOREIGN KEY(report,analyzer) REFERENCES report_analyzers(report,analyzer),
  FOREIGN KEY(analyzer,code) REFERENCES rules(analyzer,code));
CREATE INDEX IF NOT EXISTS by_rule ON report_rules(analyzer,code,report);
CREATE TABLE IF NOT EXISTS rule_equivalences (
  family TEXT NOT NULL, analyzer TEXT NOT NULL, version TEXT NOT NULL, code TEXT NOT NULL,
  PRIMARY KEY(analyzer,version,code), UNIQUE(family,analyzer,version),
  FOREIGN KEY(analyzer,code) REFERENCES rules(analyzer,code));
CREATE INDEX IF NOT EXISTS observations_by_component ON observations(revision,component,report);
"""


def standard_id(url):
    match = STANDARD.fullmatch(url)
    if not match:
        raise ValueError('Invalid v8std reference')
    return 'std' + match[1]


def _replace_links(db, snapshot):
    if snapshot['schema'] != 1 or snapshot['source'] != 'v8std_explain_diagnostics' or not snapshot['rules']:
        raise ValueError('Invalid v8std catalog')
    db.execute('DELETE FROM rule_standards')
    db.execute('UPDATE rules SET v8std_known=NULL WHERE v8std_known IS NOT NULL')
    for key, urls in snapshot['rules'].items():
        match = RULE_ID.fullmatch(key)
        if not match or (urls is not None and not isinstance(urls, list)):
            raise ValueError('Invalid v8std rule')
        analyzer, code = match.groups()
        db.execute('INSERT OR IGNORE INTO analyzers VALUES(?)', (analyzer,))
        db.execute('''INSERT INTO rules VALUES(?,?,?)
                      ON CONFLICT(analyzer,code) DO UPDATE SET v8std_known=excluded.v8std_known''',
                   (analyzer, code, int(urls is not None)))
        for url in urls or ():
            standard = standard_id(url)
            db.execute('INSERT OR IGNORE INTO standards VALUES(?,?)', (standard, url.partition('#')[0]))
            db.execute('INSERT INTO rule_standards VALUES(?,?,?,?)', (analyzer, code, standard, url))
    db.execute('DELETE FROM standards WHERE NOT EXISTS (SELECT 1 FROM rule_standards WHERE standard=standards.id)')


def index_report(db, report, profile, results):
    """Keep the original report once, including empty modules and unknown rules."""
    analyzer = profile.get('analyzer', 'bslls')
    version = profile.get('version', 'unknown')
    db.execute('INSERT OR IGNORE INTO analyzers VALUES(?)', (analyzer,))
    db.execute('INSERT OR IGNORE INTO analyzer_versions VALUES(?,?)', (analyzer, version))
    db.execute('INSERT INTO report_analyzers VALUES(?,?,?)', (report, analyzer, version))
    for path, findings in results.items():
        counts = Counter(item['rule'] for item in findings)
        db.executemany('INSERT OR IGNORE INTO rules(analyzer,code) VALUES(?,?)',
                       ((analyzer, code) for code in counts))
        db.executemany('INSERT INTO report_rules VALUES(?,?,?,?,?)',
                       ((report, path, analyzer, code, count) for code, count in counts.items()))


def _replace_equivalences(db, families):
    db.execute('DELETE FROM rule_equivalences')
    for family, members in families.items():
        if not family or len({row[0] for row in members}) < 2:
            raise ValueError('Expected rules from different analyzers')
        for analyzer, version, code in members:
            if not version or not RULE_ID.fullmatch(analyzer + ':' + code):
                raise ValueError('Invalid versioned rule')
            db.execute('INSERT OR IGNORE INTO analyzers VALUES(?)', (analyzer,))
            db.execute('INSERT OR IGNORE INTO rules(analyzer,code) VALUES(?,?)', (analyzer, code))
            db.execute('INSERT INTO rule_equivalences VALUES(?,?,?,?)', (family, analyzer, version, code))


def initialize(db, analyzer=None):
    """Import once per snapshot. Only the original schema needs a report backfill."""
    raw = SNAPSHOT.read_bytes()
    digest = sha256(raw).hexdigest()
    with db:
        db.execute('BEGIN IMMEDIATE')
        pairs = EQUIVALENCES.read_bytes()
        checksum = sha256(pairs).hexdigest()
        if not db.execute("SELECT 1 FROM catalog_import WHERE source='equivalence' AND digest=?",
                          (checksum,)).fetchone():
            _replace_equivalences(db, json.loads(pairs))
            db.execute("INSERT OR REPLACE INTO catalog_import VALUES('equivalence',?)", (checksum,))
        previous = db.execute("SELECT digest FROM catalog_import WHERE source='v8std'").fetchone()
        if not previous or previous[0] != digest:
            _replace_links(db, json.loads(raw))
            if not previous:
                for key, profile, results in db.execute(
                        'SELECT fingerprint,analyzer,results FROM reports WHERE NOT EXISTS '
                        '(SELECT 1 FROM report_analyzers WHERE report=fingerprint)'):
                    index_report(db, key, json.loads(profile), json.loads(results))
            db.execute("INSERT OR REPLACE INTO catalog_import VALUES('v8std',?)", (digest,))
        if analyzer is None:
            return
        links = {}
        for code, standard in db.execute(
                'SELECT DISTINCT code,standard FROM rule_standards WHERE analyzer=? ORDER BY code,standard',
                (analyzer,)):
            links.setdefault(code, []).append(standard)
    return links
