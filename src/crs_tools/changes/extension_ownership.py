"""Check stored extension owners independently of lifecycle preparation."""
from crs_tools.changes import extension_adopted_type, extension_assignments, extension_body_relations
from crs_tools.changes import extension_image, extension_property_states
from crs_tools.changes.extension_adopted_type import is_own
from crs_tools.changes.external_owner_headers import CREATION_OWNERS, EDITABLE_KINDS
from crs_tools.metadata import metadata_structure


ACCOUNTING_KINDS = {'ChartOfAccounts','ChartOfCharacteristicTypes','AccountingRegister','CalculationRegister'}
STANDARD_FORM_OWNERS = {'DocumentJournal','Enum','FilterCriterion','SettingsStorage'}
FORM_OWNERS = {'AccumulationRegister','BusinessProcess','Catalog','ChartOfCalculationTypes',
               'DataProcessor','Document','ExchangePlan','InformationRegister','Report','Task'} | ACCOUNTING_KINDS | STANDARD_FORM_OWNERS
COMMAND_KINDS = {'CommonCommand','CommandGroup'}
SERVICE_KINDS = {'HTTPService','IntegrationService','WebService','WSReference','XDTOPackage'}
TYPE_AND_OPTION_KINDS = extension_body_relations.TYPE_KINDS | extension_body_relations.OPTION_KINDS
STORED_ROOT_KINDS = ({'CommonModule','CommonForm','CommonTemplate','CommonPicture','Role','Sequence','Style','StyleItem','Subsystem',
                      'ExternalDataSource'}
                     | FORM_OWNERS | COMMAND_KINDS | SERVICE_KINDS | TYPE_AND_OPTION_KINDS
                     | extension_body_relations.HANDLER_FIELDS.keys() | extension_assignments.TARGET_KINDS
                     | extension_image.ROOT_COLLECTION_FEATURES.keys())
FORMS = {'CommonForm','Form'}
TEMPLATES = extension_property_states.TEMPLATE_OWNERS
ADOPTABLE_ROOT_KINDS = (extension_property_states.OWNER_ROUTES.keys()|extension_adopted_type.TYPE_OWNERS
                        |{'CommonForm','CommonTemplate','ExternalDataSource','IntegrationService','Language','Role',
                          'Subsystem','Task','XDTOPackage'})
COMPOUND_RESOURCE_CODECS = {'Catalog':'Predefined','ChartOfCharacteristicTypes':'Predefined','ChartOfAccounts':'Predefined',
                            'ChartOfCalculationTypes':'Predefined',
                            'CommonPicture':'Picture','WSReference':'WSDefinition','BusinessProcess':'Flowchart'}
STORED_CHILD_KINDS = {'Form','Subsystem','Template','Recalculation'}
ADOPTED_OWNER_CHILD_KINDS = {'Form','Subsystem','Template'}
ADOPTABLE_CHILD_KINDS = {'Form','Template'}


def supports_child_registration(row, root, kind):
    if kind=='Form':
        return row['kind'] in EDITABLE_KINDS or (row['kind'] in FORM_OWNERS and row['parent_id']==root)
    if kind=='Subsystem':
        return row['kind']=='Subsystem'
    if kind in EDITABLE_KINDS:
        return row['kind']==CREATION_OWNERS[kind]
    return kind in STORED_CHILD_KINDS and any(rule['storage']=='stored_name' and rule['item_type']==kind
                                    for rule in metadata_structure.profile(row['kind'])['collections'])


def is_own_child_owner(inventory, oid, root, kind):
    row=inventory.get(oid)
    return row is not None and is_own(row) and supports_child_registration(row,root,kind)
