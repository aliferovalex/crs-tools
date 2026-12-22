"""Build the offline rule snapshot from public v8std_explain_diagnostics responses."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.workspace.diagnostic_catalog import RULE_ID, SNAPSHOT, standard_id


def build(requested, responses):
    requested = list(requested)
    pending = {key.casefold(): key for key in requested}
    if not pending or len(pending) != len(requested) or not all(RULE_ID.fullmatch(k) for k in requested):
        raise ValueError('Expected distinct namespaced analyzer codes')
    rules = {}
    for batch in responses:
        for record in batch['diagnostics']:
            code = record['id']
            if pending.pop(code.casefold(), None) != code:
                raise ValueError('Unexpected or duplicate diagnostic: ' + code)
            urls = set()
            for link in record['standards']:
                if link['relation'] != 'standard':
                    continue
                if link['type'] != 'standard' or standard_id(link['url']) != link['id']:
                    raise ValueError('Inconsistent standard: ' + code)
                urls.add(link['url'])
            rules[code] = sorted(urls)
        for record in batch['unknown_codes']:
            code = pending.pop(record['code'].casefold(), None)
            if code is None:
                raise ValueError('Unexpected unresolved diagnostic')
            rules[code] = None
    if pending:
        raise ValueError('Incomplete v8std responses')
    return dict(schema=1, source='v8std_explain_diagnostics', rules=rules)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path, help='JSON with requested codes and responses')
    parser.add_argument('--output', type=Path, default=SNAPSHOT)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    data = json.loads(args.input.read_bytes())
    catalog = build(data['requested'], data['responses'])
    if args.check:
        return int(json.loads(args.output.read_bytes()) != catalog)
    args.output.write_text(json.dumps(catalog, indent=2, sort_keys=True) + '\n', encoding='utf8')
    return 0


if __name__ == '__main__':
    sys.exit(main())
