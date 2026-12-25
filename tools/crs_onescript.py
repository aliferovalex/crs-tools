"""OneScript entry point for file requests and the client preparation dialogue."""
from functools import partial
from pathlib import Path
import sys

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
    from crs_tools.runtime.tool_version import require_python
    require_python()


def handler(operation):
    """Import only the handler selected by the OneScript adapter."""
    if operation == 'object_changes':
        from crs_tools.changes import object_changes
        return lambda request: (object_changes.stream_manifest(request)
                                if request.get('mode') == 'streams' else object_changes.compare(request))
    if operation == 'object_xml_changes':
        from crs_tools.exports.object_xml_changes import dispatch
        return dispatch
    if operation == 'preparation_journal':
        from crs_tools.cache.repository_cache import preparation_state
        from crs_tools.changes.preparation_journal import run
        return partial(run, load_state=preparation_state)
    if operation == 'repository_cache':
        from crs_tools.cache.repository_cache import run
        return run
    if operation == 'file_exchange':
        from crs_tools.repository.file_exchange import run
        return run
    if operation == 'direct_package':
        from crs_tools.direct.package import run
        return run
    if operation == 'repository_baseline':
        from crs_tools.workspace.repository_baseline import run
        return run
    if operation == 'configuration_version':
        from crs_tools.changes.configuration_version import read
        return read
    if operation == 'commit_artifacts':
        from crs_tools.changes.commit_artifacts import run
        return run
    if operation == 'xml_git':
        from crs_tools.workspace.xml_git import reconcile
        return reconcile
    if operation == 'configuration_export':
        from crs_tools.exports.configuration_export import plan
        return plan
    if operation == 'configuration_commit':
        from crs_tools.build.configuration_commit import run
        return run
    if operation == 'module_commit':
        from crs_tools.changes.module_commit import prepare
        return prepare
    if operation == 'external_data':
        from crs_tools.repository.external_data import from_request
        return from_request
    if operation == 'metadata_classes':
        from crs_tools.metadata.metadata_classes import catalog
        return catalog
    raise ValueError('Unknown OneScript operation')


def main():
    if len(sys.argv) != 4:
        raise SystemExit('Expected operation, request file and response file')
    operation = sys.argv.pop(1)
    if operation == 'client_preparation':
        from crs_tools.direct.client_preparation import main as prepare
        prepare(sys.argv[1:])
    else:
        from crs_tools.runtime import serializer_cli
        serializer_cli.run(handler(operation))


if __name__ == '__main__':
    main()
