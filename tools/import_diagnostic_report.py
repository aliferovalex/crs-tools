"""Import a trusted local diagnostic report into a single environment, without 1C access."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.agent.config import load_json
from crs_tools.workspace import diagnostic_history, environment


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--profile', required=True)
    parser.add_argument('report', type=Path)
    args = parser.parse_args()
    try:
        path = args.config.resolve()
        config = environment.settings(load_json(path.read_bytes()), path, args.profile)
        raw = args.report.read_bytes()
        print(diagnostic_history.import_report(config, load_json(raw, limit=len(raw))))
    except diagnostic_history.ERRORS as exc:
        parser.error('Report import failed: ' + type(exc).__name__)


if __name__ == '__main__':
    main()
