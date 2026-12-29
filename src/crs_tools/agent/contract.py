"""Public action parameters shared by the JSON CLI and MCP."""
from crs_tools.agent.labels import APPLY as LABEL_APPLY, PLAN as LABEL_PLAN
from crs_tools.agent.queries import (COMPARISON_FORMATS, MAINTENANCE_OPERATIONS, MAINTENANCE_PREVIEW, OBJECT_COMPARISON,
                           RELEASE_PREVIEW, VERSION_COMPARISON)

from crs_tools.agent.actions import MODULE_RESTORE, OBJECT_RESTORE, OBJECTS_RESTORE, OBJECTS_RECREATE


def obj(properties, required=()):
    return dict(type='object', properties=properties, required=list(required), additionalProperties=False)


def text_schema(**extra):
    return dict(type='string', minLength=1, **extra)


def operations(allow_user_writes=False,allow_configuration_writes=False):
    """Explicit schemas describe the CLI contract, never credentials or config paths."""
    uuid = text_schema(format='uuid')
    number = dict(type='integer', minimum=1, maximum=2**31 - 1)
    label = dict(version=number, name=text_schema(maxLength=256), comment=dict(type='string', maxLength=65536),
                 operation=dict(type='string', enum=['create', 'replace', 'delete'], default='create'))
    pagination = dict(offset=dict(type='integer', minimum=0, maximum=10000000),
                      limit=dict(type='integer', minimum=1, maximum=1000))
    owner_filter = dict(user_id=uuid, user_name=text_schema(description='Exact repository login, case-insensitive.'),
                        include_user_names=dict(type='boolean', default=False))
    user = dict(operation=dict(type='string', enum=['create', 'update', 'delete', 'restore']),
                user_id=uuid, name=text_schema(),
                role=dict(type='string', enum=['read_only', 'developer', 'developer_extended', 'admin']),
                password_env=text_schema(description='Name of an environment variable inherited by the server; never a password.'),
                password_prompt=dict(type='boolean', const=True, description=(
                    'Prompt locally at apply time for a new password. Default on create without password_env. '
                    'On update omit both to keep the current password. Mutually exclusive with password_env.')))
    expected = obj(dict(id=uuid, name=dict(type='string'), role=dict(type='string'),
                        rights=dict(type='string'), deleted=dict(type='boolean')),
                   ('id', 'name', 'role', 'rights', 'deleted'))
    rows = [
        ('auth.set_password', 'Only on explicit request. Ask locally to save a Windows profile password in Credential Manager or the configured user environment variable. Requires confirmation in the dialog. No repository connection.',
         dict(execute=dict(type='boolean', const=True)), ('execute',), False),
        ('connect', 'Check repository authorization and current version. Does not retain a session.', {}, (), True),
        ('history.versions', 'List repository versions from newest to oldest. Combine author, dates, label, inclusive repository version bounds, an exact configuration version string, and an object UUID (including deletions).',
         dict(pagination, user=text_schema(), include_user_names=dict(type='boolean', default=False),
              date_from=text_schema(format='date'),
              date_to=text_schema(format='date'), label=text_schema(),
              from_version=number, to_version=number, config_version=dict(type='string'),
              object_id=uuid), (), True),
        ('history.labels', 'List existing repository labels, optionally filtered by version number and exact label name.',
         dict(pagination, version=number, label=text_schema()), (), True),
        (LABEL_PLAN, 'Preview creating, replacing or deleting a label on a specific existing version. For delete, supply the exact current label name and omit comment. Show the full plan and plan_sha256 for approval.',
         label, ('version', 'name'), True),
        ('history.object', 'List historical descriptors for an object UUID, including deletions, within optional inclusive version bounds.',
         dict(pagination, object_id=uuid, from_version=number, to_version=number), ('object_id',), True),
        (VERSION_COMPARISON, 'Compare two committed versions. By default returns descriptions only. Set content to xml or native for addressed comparisons. Native includes streams[].bsl for recognized changed modules without XML conversion.',
         dict(pagination, before_version=number, after_version=number,
              content=dict(type='string', enum=list(COMPARISON_FORMATS))), ('before_version', 'after_version'), True),
        (OBJECT_COMPARISON, 'Compare one object UUID at two committed versions using addressed snapshots. For BSL use format=native first. It returns body and stream hashes and streams[].bsl with status and text diff for recognized module streams, without a compiler. Use xml for XML files.',
         dict(object_id=uuid, before_version=number, after_version=number,
              format=dict(type='string', enum=['xml', 'native'], default='xml')),
         ('object_id', 'before_version', 'after_version'), True),
        ('history.export_cf', 'Save a committed version to a new local CF file. Pass expected_version_id to require the UUID selected in history. Does not change the repository.',
         dict(version=number, output_file=text_schema(), expected_version_id=uuid), ('version', 'output_file'), False),
        (MAINTENANCE_PREVIEW, 'Inspect affected versions and labels and the expected history boundaries after maintenance. Rollback or truncate takes version. Merge takes from_version and to_version. Compare snapshot_sha256 across pages. Read only.',
         dict(pagination, operation=dict(type='string', enum=list(MAINTENANCE_OPERATIONS)), version=number,
              from_version=number, to_version=number), ('operation',), True),
        (MODULE_RESTORE, 'Prepare a local patch restoring one existing module, including a managed-form module, to the selected historical version. Review the diff before requesting a separate commit plan. No capture, commit or history modification.',
         dict(version=number, object_id=uuid, module_path=text_schema(), output_directory=text_schema()),
         ('version', 'object_id', 'module_path', 'output_directory'), False),
        (OBJECT_RESTORE, 'Compile a local restore of one existing object from its whole historical files. With restore_names=true, also restore its former name under the same owner. Set restore_children=true to restore the complete stored subtree, including creation and removal. Review the diff before requesting a separate commit plan. No repository write.',
         dict(version=number, object_id=uuid, output_directory=text_schema(), restore_names=dict(type='boolean',default=False),
              restore_children=dict(type='boolean',default=False)),
         ('version', 'object_id', 'output_directory'), False),
        (OBJECTS_RESTORE, 'Restore whole historical files of multiple existing objects in one local packet. Set restore_names=true to restore their former names under the same owners. Set restore_children=true to restore the complete stored subtrees, including creation and removal. Review the combined diff before requesting a separate commit plan. No repository write.',
         dict(version=number, object_ids=dict(type='array', items=uuid, minItems=2, uniqueItems=True),
              output_directory=text_schema(), restore_names=dict(type='boolean',default=False),
              restore_children=dict(type='boolean',default=False)), ('version', 'object_ids', 'output_directory'), False),
        (OBJECTS_RECREATE, 'Locally prepare recreation of deleted objects and their stored descendants from one historical version. Keep their UUIDs and add their registrations to current owners. Include independently deleted dependencies explicitly. Review the diff before requesting a separate commit plan. No repository write.',
         dict(version=number, object_ids=dict(type='array', items=uuid, minItems=1, uniqueItems=True),
              output_directory=text_schema()), ('version', 'object_ids', 'output_directory'), False),
        ('locks.list', 'List current repository object locks. Filter by object UUID, owner UUID or repository login and optionally return owner logins.',
         dict(pagination, **owner_filter, object_id=uuid), (), True),
        (RELEASE_PREVIEW, 'Inspect the current capture of one object UUID and count the owner\'s active sessions. The snapshot_sha256 identifies the observation. Does not release the capture.',
         dict(object_id=uuid), ('object_id',), True),
        ('sessions.list', 'List repository sessions grouped by user UUID. Filter by owner UUID or repository login and optionally return owner logins or include offline sessions.',
         dict(pagination, **owner_filter, include_offline=dict(type='boolean', default=False)), (), True),
        ('objects.search', 'Find current object descriptors by name/UUID and metadata kind. Not BSL full-text search.',
         dict(query=dict(type='string'), kind=text_schema(), class_id=uuid,
              offset=dict(type='integer', minimum=0, maximum=10000000),
              limit=dict(type='integer', minimum=1, maximum=1000)), (), True),
        ('objects.describe', 'Read the current descriptor and repository version by object UUID without loading the body or streams.',
         dict(object_id=uuid), ('object_id',), True),
        ('objects.root_collections', 'Read the root object version and a native root plan with ordered registrations, supported text properties and default assignments. Checks the root body against the matching cache index or live descriptors without downloading the full graph.',
         {}, (), True),
        ('objects.read', 'Read one current object. format=native returns the native body and streams without OneScript or a compiler. For XML, scoped=true returns the selected files and reads only required context bodies and named-value streams. With declaration_only=true, return the selected XML declaration and version. Inspect representation.status.',
         dict(object_id=uuid, format=dict(type='string', enum=['xml', 'native'], default='xml'),
              scoped=dict(type='boolean',default=False),declaration_only=dict(type='boolean',default=False)), ('object_id',), True),
        ('modules.read', 'Read the exact BSL and source SHA256 of an existing module from its current native snapshot. For a managed form use its UUID and Ext/Form/Module.bsl. No compiler or layout XML required. With output_file, create a new UTF-8 file and return its path and hash.',
         dict(object_id=uuid, module_path=text_schema(), output_file=text_schema()), ('object_id', 'module_path'), False),
        ('workspace.diff', 'Review effective task changes against the integrated mirror. Checks live heads unless sync=false. If needs_update, update and review again. Use diff_sha256 for local preparation.',
         dict(task=text_schema(maxLength=80), sync=dict(type='boolean', default=True),
              expected_commit=text_schema(pattern='^[0-9a-f]{40}$'), expected_task_commit=text_schema(pattern='^[0-9a-f]{40}$')), ('task',), True),
        ('workspace.transfer', 'Replay one author’s individual placements into a separate task at the current target. Use source_environment, source user and a half-open server-local interval since/until (YYYY-MM-DDTHH:MM:SS). Preview first. Apply only locally with dry_run=false and expected_transfer_sha256. Check conflicts and exclusions. No 1C writes.',
         dict(task=text_schema(maxLength=80), source_environment=text_schema(), user=text_schema(),
              since=text_schema(), until=text_schema(), component=text_schema(), dry_run=dict(type='boolean', default=True),
              expected_commit=text_schema(pattern='^[0-9a-f]{40}$'), expected_transfer_sha256=text_schema(pattern='^[0-9a-f]{64}$')),
         ('task', 'source_environment', 'user', 'since', 'until'), False),
        ('workspace.export_cf', 'Export the reviewed task as complete local CF and CFE files for Designer comparison. Requires the shared native cache and a platform tool (ibcmd or Designer) for extensions. Omitting component selects all changes. No repository write.',
         dict(task=text_schema(maxLength=80), component=text_schema(), expected_diff_sha256=text_schema(pattern='^[0-9a-f]{64}$'),
              output_directory=text_schema()), ('task', 'expected_diff_sha256', 'output_directory'), False),
        ('workspace.prepare', 'Build a local packet for one reviewed task component. Pass diff_sha256 as expected_diff_sha256. Select component by src/cf or src/cfe/<name> if several changed. For CF object removal, edit the parent registration and delete the whole subtree. For a complete extension, CRS builds a temporary CFE from the pinned revision 6 archive unless base_cfe is supplied. Use target_profile for changes.plan. No capture or repository write.',
         dict(task=text_schema(maxLength=80), component=text_schema(), expected_diff_sha256=text_schema(pattern='^[0-9a-f]{64}$'),
              output_directory=text_schema(), base_cfe=text_schema(), main_cf=text_schema()), ('task', 'expected_diff_sha256', 'output_directory'), False),
        ('workspace.update', 'Preview or update an existing task. Reads 1C through workspace.sync unless sync=false. Set dry_run=false to refresh local Git and integrate if conflict-free. Merge independent BSL edits, XML properties and compatible managed form control additions, deletions and moves. Inspect pending_sync, ready, auto_merged and conflicts. Never writes to 1C.',
         dict(task=text_schema(maxLength=80), dry_run=dict(type='boolean', default=True), sync=dict(type='boolean', default=True),
              expected_commit=text_schema(pattern='^[0-9a-f]{40}$'), expected_task_commit=text_schema(pattern='^[0-9a-f]{40}$')), ('task',), False),
        ('workspace.create', 'Create a sparse worktree from storage/<profile> using the environment task directory and branch prefix. Use the returned entry and branch. Select literal paths under src/cf or src/cfe/<extension>. Object XML includes its subtree. Optional expected_commit pins the local mirror. No sync or 1C access.',
         dict(task=text_schema(maxLength=80), paths=dict(type='array', minItems=1, uniqueItems=True, items=text_schema()),
              expected_commit=text_schema(pattern='^[0-9a-f]{40}$')), ('task', 'paths'), False),
        ('workspace.edit', 'Add literal paths and required declarations to a local sparse task. Use the returned tasks entry. No sync or 1C access.',
         dict(task=text_schema(maxLength=80), paths=dict(type='array', minItems=1, uniqueItems=True, items=text_schema()),
              expected_commit=text_schema(pattern='^[0-9a-f]{40}$'), expected_task_commit=text_schema(pattern='^[0-9a-f]{40}$')), ('task', 'paths'), False),
        ('workspace.close', 'Preview closing a local task. Apply with dry_run=false and expected_task_commit from preview. Remove only a clean checkout and its entry. Preserve branch and start ref. No 1C access.',
         dict(task=text_schema(maxLength=80), dry_run=dict(type='boolean', default=True),
              expected_commit=text_schema(pattern='^[0-9a-f]{40}$'), expected_task_commit=text_schema(pattern='^[0-9a-f]{40}$')), ('task',), False),
        ('workspace.instructions', 'Render the local task workflow for CLI, MCP or both. Returns Markdown. Does not install files or connect to 1C.',
         dict(interface=dict(type='string', enum=['cli','mcp','both'], default='both')), (), True),
        ('workspace.storage', 'Measure configured local sources, caches, Git, registered tasks and RLM. Default scope includes all environments sharing the Git mirror. No 1C access.',
         dict(scope=dict(type='string', enum=['project','environment'], default='project')), (), True),
        ('workspace.cleanup', 'Preview obsolete index generations of this environment. Apply locally with dry_run=false and plan_sha256 from preview. Never remove worktrees or contact 1C.',
         dict(dry_run=dict(type='boolean', default=True), plan_sha256=text_schema(pattern='^[0-9a-f]{64}$')), (), False),
        ('workspace.compact', 'Preview SQLite VACUUM for the workspace index or shared native cache. Apply one database locally with dry_run=false and plan_sha256. May block other environments. No 1C access.',
         dict(database=dict(type='string', enum=['workspace','native'], default='workspace'),
              dry_run=dict(type='boolean', default=True), plan_sha256=text_schema(pattern='^[0-9a-f]{64}$')), (), False),
        ('workspace.diagnostics', 'Review changed BSL modules against the parent or an earlier commit. '
         'Accepts two revision numbers for one component instead of Git IDs. Uses only this local environment. '
         'May run the configured local analyzer and cache results. Recommendations are separate from violations. '
         'For saved reports select a component and view=reports, then view=groups with report IDs for one snapshot.',
         dict(pagination, component=text_schema(), from_version=number, to_version=number,
              view=dict(type='string', enum=['changes','reports','groups','scope'], default='changes',
                        description='Use scope with one component to preview module support without running an analyzer.'),
              exclude_vendor_locked=dict(type='boolean', description='Override the environment filter for locked supplier objects.'),
              only_grouped=dict(type='boolean', description='Show only groups containing several analyzers.'),
              reports=dict(type='array', items=text_schema(pattern='^[0-9a-f]{64}$'),
                           minItems=2, maxItems=8, uniqueItems=True),
              commit=text_schema(pattern='^[0-9a-f]{40}$'), from_commit=text_schema(pattern='^[0-9a-f]{40}$')), (), False),
        ('workspace.status', 'Read environment Git, cache, XML, sources, RLM and active tasks. Offline by default. Includes sync_progress for live operations and sync_history for recent timings. last_sync_only=true reads these and last_sync without inspecting the checkout. check_remote=true previews repository versions. preview_cleanup=true estimates obsolete index files and unshared SQLite payload without deleting data.',
         dict(task=text_schema(maxLength=80), check_remote=dict(type='boolean', default=False), last_sync_only=dict(type='boolean', default=False),
              preview_cleanup=dict(type='boolean', default=False)), (), True),
        ('workspace.sync', 'Compare CF and all registered extensions to the local Git branch of an environment profile. Defaults to preview. Explicit dry_run=false exports changes and publishes to local Git only. Pass expected_commit from the preview. One Git commit per revision by default. Set commit_mode=combined for a single snapshot. Never writes to 1C.',
         dict(dry_run=dict(type='boolean', default=True), expected_commit=text_schema(pattern='^[0-9a-f]{40}$'),
              commit_mode=dict(type='string', enum=['per_revision','combined'])), (), False),
        ('workspace.refresh', 'Refresh the local native cache. For CF, plan_only previews a delta. With shared_native_directory, materialize_cf=true also builds a full local CF. Otherwise source_cache can supply streams. For CFE, supply base_cfe and a new output_file, optionally source_archive. Does not publish to Git or write to 1C.',
         dict(source_cache=text_schema(), plan_only=dict(type='boolean'), materialize_cf=dict(type='boolean'), base_cfe=text_schema(),
              output_file=text_schema(), source_archive=text_schema()), (), False),
        ('workspace.init', 'Initialize or refresh a Git environment via sync_environment. Edit files in task worktrees. Omit allow_partial to inherit coverage. Explicit false completes a synchronized partial Git baseline using local platform inventory and shared SQLite. Defaults to per_revision unless configured. Set commit_mode=combined for a single Git snapshot.',
         dict(allow_partial=dict(type='boolean'), commit_mode=dict(type='string', enum=['per_revision','combined'])), (), False),
        ('changes.prepare',
         'Compile whole XML/BSL files into a local packet and review. With object_id and expected_version, '
         'prepare from pinned addressed snapshots without full CF, cache or workspace.init. '
         'Matching indexed edits reuse verified SQLite records and fetch missing data automatically. '
         'For a one-off full configuration, provide baseline_directory with the original ConfigDumpInfo.xml and directory with edited XML. Input files are not updated after commit. '
         'For BSL-only edits, submit whole canonical module files of existing owners and select one containing '
         'object as object_id. Nonempty BSL can create a first standalone stream. An empty file clears existing BSL. '
         'To remove a standalone module stream, map its canonical path to its current stream version in '
         'Configuration.Resources.json with schema=1. For addressed preparation use the configuration root as '
         'anchor when the same manifest removes a root resource. Addressed and full XML preparations use '
         'the same manifest with a verified baseline. A manifest can accompany whole XML declarations, '
         'Configuration.Children.json, or other BSL edits. For a layout change, submit the whole Form.xml '
         'and intended module text. Use form_cf to supply a compiled layout for an existing or new managed form. '
         'Addressed edits select the form and its expected version. With form_cf, a whole addressed layout '
         'without BSL clears the module. Indexed edits preserve files omitted from the selection. '
         'Creation also takes the form declaration and parent registration. Whole calculation plan Predefined.xml '
         'files can be compiled with Base and Leading links. resource_cf can supply an already compiled stream. '
         'For addressed preparation and full XML exports, resource_cf can also supply '
         'an existing function block for a whole ExternalDataSource declaration. Whole external source declarations '
         'can also be compiled directly from XML. For addressed preparation and full XML exports, resource_cf can supply '
         'existing Table, Cube or DimensionTable bodies with their whole matching declarations. A full XML export can also create a Table '
         'in an existing external source or a DimensionTable in an existing cube using resource_cf and the updated owner declaration. '
         'Use resource_cf to create a whole new Cube branch with dimension tables and managed forms under an existing external source. '
         'Use Configuration.xml or Configuration.Children.json to register a whole new ExternalDataSource branch supplied in resource_cf. '
         'For new managed forms in these branches, resource_cf supplies their declarations and native layout streams with the embedded BSL. '
         'An information register AdditionalIndexes.xml '
         'can be compiled directly from the whole XML. An empty collection clears it. resource_cf can supply the native stream. '
         'Use base_cfe with the complete XML export of an extension for supported declaration properties, managed form edits and standalone module additions, changes or removals. '
         'With base_cfe, resource_cf can supply the complete compiled target CFE. Review the XML diff and native record plan. This supports adding or removing stored tables, cubes and dimension tables in own external data sources when the complete target XML is exportable. '
         'With base_cfe, main_cf can verify the main configuration when adding adopted objects, including HTTP and web services. Provide the main CF matching the deployment, without resource_cf. '
         'It can supply inherited attributes, tables and columns for first adoption of a Catalog, Document, Report, DataProcessor or ExchangePlan when the main declarations are exportable. '
         'It also supports inherited inline data of a BusinessProcess and Task, including a main-configuration Task assignment and inherited task addressing. '
         'For an existing adopted XDTO, addressed preparation accepts a whole XDTOPackages/<Name>/Ext/Package.bin with an optional unchanged declaration. '
         'Own external managed forms use the full ExternalDataSources path, including Form.xml and any embedded module. The target CFE can supply an added form or a layout edit with a default form assignment. '
         'Own embedded commands use the whole owner declaration and complete Commands/<Name>/Ext/CommandModule.bsl when present. For a rename retain the UUID, move the module file and check renamed_command_modules. Check reused_command_modules for different stream keys at the same path. Review incoming references before deletion. '
         'Own languages and document numerators support whole declaration and root registration changes. Review DefaultLanguage and Document.Numerator assignments and retained references in the plan. '
         'The root CommonModule collection also supports stored object creation, deletion and replacement. '
         'Own root report branches with managed forms and common managed forms can be deleted with their verified streams. '
         'Own root reports can be created with their object and manager modules and owned managed forms. A new common form can use the generated report type. '
         'Owned managed forms of existing own reports can be added or removed with their verified default assignments. '
         'Own data processors support the same creation, owned form edits, and branch deletion. '
         'Own catalogs and documents support creation, managed form collection edits and branch deletion with verified DefaultObjectForm assignments. '
         'Own business processes, tasks, exchange plans, charts of calculation types and information and accumulation registers support creation and branch deletion with verified default managed forms. '
         'New business processes and their tasks can share a packet with verified native dependencies. '
         'Own charts of accounts and characteristic types and own accounting and calculation registers support creation and branch removal with verified links and root registrations. '
         'These owners also support adding or removing managed forms and switching defaults between retained forms without rewriting their streams. '
         'Own document journals, enumerations, filter criteria and settings storages support the same managed form and branch operations. '
         'Own document journals support changes to RegisteredDocuments, and filter criteria support Content and Type changes with verified links. '
         'Own journal columns and sequence dimensions support whole declaration edits with verified inline identities and document field mappings. Own sequences support branch creation and removal, including their record set module. '
         'Own root common managed forms can also be created from their full layout and optional module. Existing common and owned managed forms support verified generated type relation edits. '
         'Own common and owned text, binary, spreadsheet and HTML templates support creation, content changes and deletion. Supply complete template files and HTML companions. '
         'Own common and owned data composition schema templates support creation, content changes and deletion with verified generated type relations. '
         'Own appearance and graphical schema templates support creation, content changes and deletion with verified style relations and graphical picture files. '
         'Own common pictures and style items support creation and deletion. Submit complete picture assets or the whole style item XML for literal RGB color changes. '
         'Own extension roles support creation, deletion and whole Rights.xml changes. Keep the root role registration in sync and review the verified object and field relations. '
         'Own extension subsystem declarations support nested branches, child order and whole typed Content changes. Review child descriptor positions and Content links. '
         'Own subsystem command interfaces support whole-file addition, edits and removal. Review the native stream and command links with any simultaneous Content change. '
         'Own common commands and command groups support creation and removal, Group reassignment and command-module edits. Common commands can also carry a whole CommandInterface.xml. Review both sets of relations. '
         'Own extension constants, functional options and option parameters support creation and removal. Submit complete declarations for verified Type, Location, Content, PrivilegedGetMode and Use changes. '
         'Own defined types and session parameters support creation, removal and verified Type changes. Preserve existing generated type identities and review links from dependent objects. '
         'Own enumerations support creation, removal and whole-file value edits. Review dependent forms and rebound_form_records when replacing a value under the same name. '
         'Use whole own declarations for catalogs, documents, reports, data processors and register fields. Review the final field identities, dependencies and rebound_data_records. '
         'Use whole declarations for tables of own business processes, tasks, exchange plans, charts of accounts and charts of calculation and characteristic types. '
         'The profile supplies the current native archive. '
         'For other resources submit whole owner metadata XML and changed whole files '
         'including companions. Unsubmitted resources retain their versions. Output must be a new separate '
         'directory. No capture or configuration commit.',
         dict(directory=text_schema(), baseline_directory=text_schema(), output_directory=text_schema(),object_id=uuid,expected_version=dict(type='integer',minimum=1),form_cf=text_schema(),resource_cf=text_schema(),base_cfe=text_schema(),main_cf=text_schema()),
         ('directory', 'output_directory'), False),
        ('modules.prepare', 'Prepare one existing module from its addressed snapshot using ibcmd. For managed forms use Ext/Form/Module.bsl with the form UUID, even if its layout cannot be exported. No full CF, capture or commit. expected_source_sha256 is SHA256 of the original UTF-8 BSL without BOM, with original line endings. Output must be a new separate directory.',
         dict(object_id=uuid, module_path=text_schema(), source_file=text_schema(),
              expected_source_sha256=text_schema(pattern='^[0-9a-f]{64}$'), output_directory=text_schema()),
         ('object_id', 'module_path', 'source_file', 'expected_source_sha256', 'output_directory'), False),
        ('users.list', 'List repository users with roles and raw rights, excluding passwords and hashes.', {}, (), True),
        ('users.plan', 'Plan a user create/update/delete/restore without writing. Review before/after and obtain approval before apply.',
         user, ('operation',), True),
        ('users.copy.plan', 'Preview copying all eligible active users from source_profile into profile. Show the source, destination, users, skipped names and plan_sha256 for approval.',
         dict(source_profile=text_schema()), ('source_profile',), True),
        ('changes.plan','Build a concrete commit plan from a prepared packet and review. Read-only repository preflight, no capture or commit. Show the human the target, user, full changes and diff, comment and label. For summary_only, open the exact plan_file and diff_file before approval. The label is written separately to the version returned by commit.',
         dict(prepared_directory=text_schema(),comment=text_schema(),label=text_schema()),('prepared_directory','comment'),False),
        ('changes.status','Inspect a commit attempt, captures, and current descriptors for changes, creations and removals. For incomplete confirmation with matching descriptors, report separate native readback evidence. No capture, release or replay. Use after an uncertain result; never retry the write automatically.',
         dict(plan_file=text_schema(),plan_sha256=text_schema(pattern='^[0-9a-f]{64}$')),('plan_file','plan_sha256'),True),
    ]
    if allow_configuration_writes:
        rows.append((LABEL_APPLY, 'WRITE: create, replace or delete a label after human approval of the exact plan_sha256. Check history.labels after an unknown outcome. Never retry automatically.',
                     dict(label, approved_plan_sha256=text_schema(pattern='^[0-9a-f]{64}$'),
                          execute=dict(type='boolean', const=True)),
                     ('version', 'name', 'approved_plan_sha256', 'execute'), False))
        rows.append(('changes.commit','WRITE: execute one specifically human-approved commit plan once, including capture and release of only this operation\'s captures. Require explicit approval of the exact plan_sha256, repository, objects, diff and comment. Enabling this tool is not permission. Inspect status after any uncertain outcome; never resend automatically.',
             dict(plan_file=text_schema(),approved_plan_sha256=text_schema(pattern='^[0-9a-f]{64}$'),execute=dict(type='boolean',const=True)),
             ('plan_file','approved_plan_sha256','execute'),False))
        rows.append(('changes.cleanup','WRITE: resume finalization of the exact human-approved plan after a recorded send. Confirms history and contents, releases only proven operation captures, and verifies the approved label. Does not resend the packet. Use changes.status to inspect the outcome.',
             dict(plan_file=text_schema(),approved_plan_sha256=text_schema(pattern='^[0-9a-f]{64}$'),execute=dict(type='boolean',const=True)),
             ('plan_file','approved_plan_sha256','execute'),False))
    if allow_user_writes:
        rows.append(('users.apply', 'WRITE: apply an explicitly approved user plan once. Pass before as expected for an existing user. On outcome_unknown inspect state before retrying.',
                     dict(user, execute=dict(type='boolean', const=True), expected=expected), ('operation', 'execute'), False))
        rows.append(('users.copy.apply', 'WRITE: copy the approved source users through the repository API with passwords and rights. Require human approval for the exact plan_sha256. Check destination users after outcome_unknown.',
                     dict(source_profile=text_schema(), approved_plan_sha256=text_schema(pattern='^[0-9a-f]{64}$'),
                          execute=dict(type='boolean', const=True)), ('source_profile', 'approved_plan_sha256', 'execute'), False))
    return rows


def _action_fields():
    fields = {}
    for action, _, properties, required, _ in operations(True, True):
        if action in fields or 'profile' in properties or not set(required) <= properties.keys():
            raise ValueError('Invalid operation contract: ' + action)
        fields[action] = frozenset(properties)
    return fields


ACTIONS = _action_fields()
WRITE_ACTIONS = frozenset(ACTIONS).difference(row[0] for row in operations())
