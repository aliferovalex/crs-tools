"""Shared preparation actions for command schemas, dispatch and local reports."""

MODULE_RESTORE = 'history.restore_module'
OBJECT_RESTORE = 'history.restore_object'
OBJECTS_RESTORE = 'history.restore_objects'
OBJECTS_RECREATE = 'history.recreate_objects'
MODULE_PREPARE_ACTIONS = ('modules.prepare', MODULE_RESTORE)
RESTORE_ACTIONS = (MODULE_RESTORE, OBJECT_RESTORE, OBJECTS_RESTORE, OBJECTS_RECREATE)
PREPARATION_ACTIONS = ('changes.prepare', 'modules.prepare', *RESTORE_ACTIONS)
