"""Shared ibcmd-rs driver for CF and CFE export and compilation."""
from contextlib import ExitStack, contextmanager
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import uuid
from xml.etree import ElementTree as E

from crs_tools.changes import xml_compare
from crs_tools.compiler import ibcmd_runtime
from crs_tools.compiler.compiler_report import CompilationRejected, ExportMismatch, require_export_disk_space
from crs_tools.exports import configuration_export
from crs_tools.formats import cf_records, native_metadata as s
from crs_tools.repository import cf_versions
from crs_tools.runtime import resource_limits as limits


def require_complete_export(image, records, files, *, root_feature=None):
    from crs_tools.exports import export_coverage
    try:
        return export_coverage.require_complete_export(image,records,files,root_feature=root_feature)
    except (ValueError,IndexError,UnicodeError) as exc:
        raise ExportMismatch(str(exc)) from exc


def normalize_configuration_assets(source,candidate,platform):
    """Bind compiler asset names to the declared common feature, without changing payloads.

    ibcmd 0.4.1 locates the feature through literal xr tags in one helper.
    Equivalent prefixes can produce correct bytes under the configuration UUID.
    Only known outer storage keys and their service version keys are relocated.
    """
    from crs_tools.metadata import native_streams
    from crs_tools.metadata import native_configuration_reader
    path=Path(source)/'Configuration.xml'
    if not path.is_file():return {}
    routes=native_streams.routes('Configuration')
    if not any((Path(source)/rule['path']).is_file() for rule in routes.values()):return {}
    if path.is_symlink() or path.stat().st_size>limits.get('export_file_bytes'):raise ValueError('Unsafe or oversized compiler configuration XML')
    raw=path.read_bytes();xml_compare.document(raw.decode('utf-8-sig'));tree=E.fromstring(raw)
    q='{http://v8.1c.ru/8.3/MDClasses}';xr='{http://v8.1c.ru/8.3/xcf/readable}'
    if tree.tag!=q+'MetaDataObject' or len(tree)!=1 or tree[0].tag!=q+'Configuration':return {}
    node=tree[0];oid=str(uuid.UUID(node.get('uuid','')))
    features=[row.findtext(xr+'ObjectId') for row in node.findall(q+'InternalInfo/'+xr+'ContainedObject')
        if row.findtext(xr+'ClassId')==native_configuration_reader.ROOT_FEATURE_CLASS]
    service=cf_records.read_records(candidate,{'versions'})['versions'];versions=cf_versions.versions(service)
    candidates={oid+suffix for suffix in routes if oid+suffix in versions}
    if not candidates:return {}
    if len(features)!=1 or not features[0] or features[0]==oid:raise ValueError('Configuration assets require one distinct declared common feature')
    feature=str(uuid.UUID(features[0]));aliases={name:feature+name[len(oid):] for name in candidates}
    names,_=cf_records.record_fingerprints(candidate)
    if set(aliases.values())&names.keys():raise ValueError('Compiler produced ambiguous configuration asset owners')
    body=cf_records.read_records(candidate,{oid})[oid]
    groups=native_configuration_reader.contained_objects(s.Parser(body.decode('utf-8-sig')).documents(),oid,platform)
    if groups.get(native_configuration_reader.ROOT_FEATURE_CLASS)!=feature:raise ValueError('Compiler configuration asset feature differs from native body')
    version_docs=s.Parser(service.decode('utf-8-sig')).documents()
    if not aliases.keys()<=versions.keys() or set(aliases.values())&versions.keys():raise ValueError('Compiler configuration asset versions are ambiguous or missing')
    for index in range(2,len(version_docs[0]),2):
        key=s.val(version_docs[0][index])
        if key in aliases:version_docs[0][index]=s.atom(aliases[key],True)
    payloads=cf_records.read_records(candidate,aliases)
    updates={aliases[key]:value for key,value in payloads.items()};updates['versions']=s.text_bytes(version_docs)
    with tempfile.TemporaryDirectory(prefix='crs-asset-names-',dir=Path(candidate).parent) as temporary:
        target=Path(temporary)/'normalized.cf'
        cf_records.replace_records(candidate,target,updates,aliases,expected_source=names,file_backed=True)
        os.replace(target,candidate)
    return aliases


class Driver:
    """Run ibcmd-rs in an isolated work directory and verify its reports."""

    def __init__(self, request, *, base_free=False):
        options = request.get('compiler')
        required={'backend','executable'} if base_free else {'backend','executable','base_cf'}
        if not isinstance(options, dict) or set(options) != required or options['backend'] != 'ibcmd':
            raise ValueError('Compiler requires backend=ibcmd, executable and base_cf')
        self.executable = Path(options['executable']).resolve()
        self.base = None if base_free else Path(options['base_cf']).resolve()
        if not self.executable.is_file() or self.base is not None and not self.base.is_file():
            raise ValueError('Missing ibcmd executable or base CF')
        self.temp = None
        self.indexed_roots = {}
        self.indexed_subsystems = {}
        self.extension_reference = None
        self.timeout_seconds=request.get('compiler_timeout_seconds')

    def with_base(self, base):
        """Create an independent compiler for a staged CF or CFE."""
        options = dict(backend='ibcmd', executable=str(self.executable), base_cf=str(base))
        return type(self)(dict(compiler=options, compiler_timeout_seconds=self.timeout_seconds))

    def __enter__(self):
        self.temp = tempfile.TemporaryDirectory(prefix='crs-ibcmd-')
        self.work = Path(self.temp.name)
        self.images = ExitStack()
        return self

    def __exit__(self, *error):
        try:
            return self.images.__exit__(*error)
        finally:
            self.temp.cleanup()

    def execute(self, *args):
        if args[:2]==('cf','bootstrap') and len(args)>=4 and '--base-free' in args and '--platform' in args:
            from crs_tools.changes import root_dynamic_settings_compilation

            result = root_dynamic_settings_compilation.bootstrap(self._bootstrap, args)
            if result is not None:
                return result
            return self._bootstrap(*args)
        return self._execute(*args)

    def _bootstrap(self, *args):
        from crs_tools.changes import graphical_template_compile

        result = graphical_template_compile.bootstrap(self._execute, args)
        return self._execute(*args) if result is None else result

    @contextmanager
    def cfe_compiler_input(self, source):
        from crs_tools.changes import extension_image

        source=Path(source).resolve()
        features=extension_image.read_manifest(source).required_features
        if not features:
            yield source,features
            return
        with tempfile.TemporaryDirectory(prefix='cfe-features-',dir=self.work) as folder:
            projected=Path(folder)/'compiler-input.cfe'
            extension_image.write_required_features(source,projected,())
            yield projected,features

    def compile_extension(self, source, output, platform):
        from crs_tools.changes import extension_image

        with self.cfe_compiler_input(self.base) as (base,features):
            candidate=base.with_name('compiler-output.cfe') if features else output
            report=self._compile_extension_source('load',source,candidate,'--base',base,'--platform',platform)
            if features:
                extension_image.write_required_features(candidate,output,features)
                report['base']=str(self.base)
                report['output']=str(Path(output).resolve())
            return report

    def bootstrap_extension(self, source, output, platform, *, source_cfe=None):
        baseline=('--source-cfe',source_cfe) if source_cfe is not None else ()
        return self._compile_extension_source('bootstrap',source,output,'--platform',platform,*baseline)

    def _compile_extension_source(self, operation, source, output, *arguments):
        def compile_tree(directory):
            return self._execute('cf',operation,directory,output,*arguments,
                                 normalize_configuration=False,preserve_platform=True)

        code, message = {
            'bootstrap': ('extension_compile_failed', 'compiled extension export differs in'),
            'load': ('load_failed', 'the loaded file does not export back to the edited tree'),
        }[operation]
        try:
            return compile_tree(source)
        except CompilationRejected as error:
            diagnostic = str(error)
            layout_mismatch = diagnostic.startswith('ibcmd failed: '+message)
            xdto_prefix = 'WebServices/' in diagnostic and 'undeclared XML prefix' in diagnostic
            if Path(output).exists():
                raise
            reported=None
            if operation=='bootstrap' and error.codes in ({code,'extension_roundtrip_file_changed'},
                                                         {code,'extension_row_compile_failed'}):
                report=error.report or {}
                errors=report.get('errors',())
                if (report.get('command')!=operation or not isinstance(errors,list)
                        or any(not isinstance(row,dict) or row.get('code') not in error.codes for row in errors)):
                    raise
                rows=[row for row in errors if row['code']!=code]
                if 'extension_row_compile_failed' in error.codes and any(
                        'undeclared XML prefix' not in row.get('message','') or
                        not str(row.get('element','')).startswith('WebServices/') for row in rows):
                    raise
                paths=[row.get('element') for row in rows]
                if not paths or any(not isinstance(path,str) or not path.endswith('.xml')
                                    or path.startswith('.ibcmd/') for path in paths):
                    raise
                reported=set(paths)
                layout_mismatch=True
            elif error.codes != {code} or not (layout_mismatch or xdto_prefix):
                raise

            def stage(name, raw):
                if layout_mismatch and name.endswith('/Ext/Form.xml') and not name.startswith('.ibcmd/'):
                    return xml_compare.stage_form_layout(name,raw)
                return xml_compare.stage_metadata_layout(name, raw, xdto_types=True, child_groups=True)

            files = configuration_export.index_files(source)
            transform=stage
            if reported is not None:
                if not reported<=files.keys():
                    raise
                replacements={}
                for name in reported:
                    raw=files[name]
                    replacements[name]=stage(name,raw)
                    if replacements[name]==raw:
                        raise
                transform=replacements.get
            else:
                for name in files:
                    if name.endswith('.xml') and not name.startswith('.ibcmd/'):
                        raw = files[name]
                        if stage(name, raw) != raw:
                            break
                else:
                    raise
            from crs_tools.exports.export_snapshot import write_files

            with tempfile.TemporaryDirectory(prefix='cfe-xml-layout-',dir=self.work) as directory:
                write_files(directory,files,exclusive=True,file_backed=True,transform=transform)
                return compile_tree(directory)

    def export_extension(self, source, output, platform):
        with self.cfe_compiler_input(source) as (projected,features):
            try:
                report=self._execute('cf','export',projected,output,'--platform',platform,'--fail-on-opaque',
                                     preserve_platform=True)
            except CompilationRejected as error:
                if features and error.report and Path(error.report.get('input','')).resolve()==projected:
                    error.report['input']=str(Path(source).resolve())
                raise
            if features:
                if Path(report.get('input','')).resolve()!=projected:
                    raise ValueError('ibcmd CFE export report refers to a different input')
                report['input']=str(Path(source).resolve())
            return report

    def _execute(self, *args, normalize_configuration=True, preserve_platform=False):
        if 'IBCMD_RS_LOAD_NO_VERIFY' in os.environ:
            raise ValueError('Unverified ibcmd diagnostic mode is forbidden for repository preparation')
        timeout=str(self.timeout_seconds) if self.timeout_seconds is not None else os.environ.get('CRS_COMPILER_TIMEOUT_SECONDS','240')
        if not re.fullmatch(r'[0-9]{1,5}',timeout) or not 1<=int(timeout)<=86400:
            raise ValueError('CRS_COMPILER_TIMEOUT_SECONDS must be an integer from 1 to 86400')
        ibcmd_runtime.require(self.executable)
        args=list(args)
        native_platform = None
        fallback_errors = ()
        if '--platform' in args:
            from crs_tools.runtime import platform_profiles

            position = args.index('--platform') + 1
            native_platform = str(args[position])
            # Some callers already supply a three-part release selector.
            if native_platform.count('.') == 3:
                selector = platform_profiles.compiler_version(native_platform)
                if not preserve_platform:
                    args[position] = selector
                elif selector != native_platform:
                    prefix = f"error: invalid value '{native_platform}' for '--platform <VERSION>': "
                    fallback_errors = ((prefix + 'unknown platform build ').encode(),)
                    # A registered older build can lack an XML profile entirely.
                    if selector != native_platform.rsplit('.', 1)[0]:
                        fallback_errors += ((
                            prefix + f'platform {native_platform} is not supported: ibcmd-rs reads and writes only the XML '
                        ).encode(),)
        from crs_tools.runtime.operation_lock import child_options

        def invoke():
            with child_options() as options:
                return subprocess.run([str(self.executable), *map(str, args)], stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, timeout=int(timeout), **options)

        try:
            result = invoke()
            if (fallback_errors and result.returncode == 2 and not result.stdout
                    and result.stderr.startswith(fallback_errors)):
                args[position] = selector
                result = invoke()
        except subprocess.TimeoutExpired:
            raise ValueError('ibcmd compilation timed out') from None
        try:
            audit = args[:1] == ['audit-empty-stage'] and '--output' in args
            if audit and not result.returncode:
                # This command writes a human summary to stdout and JSON to --output.
                from crs_tools.compiler.export_xml import read
                payload = read(args[args.index('--output') + 1])
            else:
                payload = (result.stdout or (result.stderr if result.returncode else b'')).decode('utf-8-sig')
            # cf load also runs model export when verifying the compiled tree.
            if result.returncode and not result.stdout and args[:2] in (['cf', 'export'], ['cf', 'load']):
                payload = re.sub(r'\A(?:model export: [^\r\n]*\r?\n)+', '', payload, count=1)
            report = json.loads(payload)
        except (UnicodeError, ValueError):
            raise ValueError('ibcmd returned an invalid JSON report') from None
        if not isinstance(report, dict):
            raise ValueError('ibcmd returned an invalid JSON report')
        # Local row dumps and module packs return structured evidence without an ok flag.
        implicit_ok = (args[:1] == ['module-blob-pack'] or
                       (audit and report.get('failures') == 0) or
                       (args[:2] == ['mssql-dump-config', '--rows-dir'] and
                        isinstance(report.get('tables'), list)))
        if result.returncode or report.get('ok', implicit_ok) is not True:
            raise CompilationRejected.from_report(report)
        if args[:2]==['cf','bootstrap'] and len(args)>=4:
            aliases=normalize_configuration_assets(args[2],args[3],native_platform)
            if aliases:report['crs_configuration_asset_aliases']=aliases
            if native_platform is not None:
                from crs_tools.changes import chart_tabular_compile
                from crs_tools.changes import form_layout_properties

                chart_tabular_compile.normalize_compiled(
                    self, args[2], args[3], native_platform,
                    inventory=lambda: configuration_export.inventory(args[2], file_backed=True)[2])
                form_layout_properties.normalize_compiled(args[2],args[3],native_platform)
        if (normalize_configuration and args[:2] in (['cf','bootstrap'],['cf','load'])
                and len(args)>=4 and native_platform is not None):
            from crs_tools.changes import zero_subkonto_predefined

            base=args[args.index('--base')+1] if '--base' in args else None
            zero_subkonto_predefined.normalize_compiled(args[2],args[3],native_platform,base=base)
        return report

    def export_configuration(self, source, directory, platform, *, allow_partial=False, recover_standalone=True,
                             recover_configuration_assets=True,indexed=False):
        """Export the actual CF and recover proven assets omitted by ibcmd."""
        from crs_tools.exports import root_prefix_projection

        projection = root_prefix_projection.export_body(source, platform)
        masked_xml = None
        if projection is None:
            report = self._stock_export(source, directory, platform, allow_partial=True, indexed=indexed)
        else:
            with tempfile.TemporaryDirectory(prefix='root-export-', dir=self.work) as temporary:
                projected = Path(temporary)/'source.cf'
                cf_records.replace_records(source, projected, {projection.root: projection.body}, file_backed=True)
                report = self._stock_export(projected, directory, platform, allow_partial=True, indexed=indexed)
                masked_xml = root_prefix_projection.bind_export(report, source, projected, directory, projection, indexed=indexed)
                if root_prefix_projection.source_stamp(source) != projection.stamp:
                    raise ValueError('The source CF changed during Configuration export')
        report = self.supplement_export(source, directory, platform, report, indexed=indexed,
                                        allow_partial=allow_partial, recover_standalone=recover_standalone,
                                        recover_configuration_assets=recover_configuration_assets)
        if indexed:
            from crs_tools.runtime import platform_profiles
            from crs_tools.changes import root_dynamic_settings_compilation

            if platform_profiles.legacy(platform):
                key = (Path(source).resolve(), Path(directory).resolve())
                proof = root_dynamic_settings_compilation.indexed_source(source,directory,masked_xml,projection)
                if proof is not None:
                    self.indexed_roots[key] = proof
                else:
                    self.indexed_roots.pop(key,None)
        return report

    def supplement_export(self, source, directory, platform, report, *, indexed, allow_partial,
                          recover_configuration_assets, recover_standalone=True, require_whole_forms=False):
        """Complete verified native resources after the stock CF export."""
        from crs_tools.exports import calculation_form_export
        from crs_tools.exports import chart_flag_export
        from crs_tools.exports import calculation_predefined_export
        from crs_tools.changes import external_form_types
        from crs_tools.changes import external_function_types
        from crs_tools.exports import form_picture_export
        from crs_tools.exports import projected_index_export
        from crs_tools.exports import legacy_form_visual_export
        from crs_tools.exports import module_asset_export
        from crs_tools.exports import native_export_recovery
        from crs_tools.changes import zero_subkonto_predefined
        legacy_form_visual_export.supplement(self,source,directory,platform,report,indexed=indexed,
                                             allow_partial=allow_partial and not require_whole_forms)
        native_export_recovery.supplement(self,source,directory,platform,report,indexed=indexed)
        if not allow_partial and report.get('ok') is False:
            projected_index_export.supplement(source,directory,report,indexed=indexed,failed_only=True)
            if report.get('ok') is False:
                raise CompilationRejected.from_report(report)
        form_picture_export.supplement(source,directory,report,indexed=indexed)
        calculation_form_export.supplement(source,directory,platform,report,indexed=indexed)
        report=chart_flag_export.supplement(self,source,directory,platform,report,indexed=indexed)
        report=calculation_predefined_export.supplement(self,source,directory,platform,report,indexed=indexed)
        report=zero_subkonto_predefined.supplement(self,source,directory,platform,report,indexed=indexed)
        report=module_asset_export.supplement(source,directory,report,indexed=indexed)
        report=projected_index_export.supplement(source,directory,report,indexed=indexed)
        external_form_types.supplement(source,directory,platform,report,indexed=indexed)
        external_function_types.supplement(source,directory,report,indexed=indexed)
        if recover_configuration_assets:
            from crs_tools.exports import root_asset_export
            report = root_asset_export.supplement(self,source,directory,platform,report,recover_standalone=recover_standalone)
        return report

    def _stock_export(self, source, directory, platform, *, allow_partial, indexed):
        indexed_subsystems={} if indexed else None
        if indexed:
            self.indexed_subsystems[Path(directory).resolve()]=indexed_subsystems
        try:
            args=('cf','export',source,directory,'--platform',platform)
            if indexed:args+=('--index',)
            report=self.execute(*args)
        except CompilationRejected as error:
            if error.report is not None:
                require_export_disk_space(error.report)
            if (error.codes!={'entry_export_failed'} or error.report is None or error.report.get('ok') is not False):
                raise
            report=error.report
            from crs_tools.exports import external_form_export

            if external_form_export.recover(source,directory,platform,report,
                    allow_partial=allow_partial,compiler=self,indexed_subsystems=indexed_subsystems) is None and not allow_partial:
                raise
        return report
