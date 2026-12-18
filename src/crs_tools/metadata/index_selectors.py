"""Standard field selectors and stream bindings for additional indexes."""
from crs_tools.metadata import native_streams


REGISTER_FIELDS = {-2: 'Period', -3: 'Recorder', -4: 'LineNumber', -5: 'Active'}
STANDARD_FIELDS = {
    'Catalog': {-2:'Code', -3:'Description', -4:'Parent', -5:'Owner', -6:'IsFolder',
                -7:'DeletionMark', -8:'Ref', -10:'Predefined', -13:'PredefinedDataName'},
    'Document': {-2:'Number', -3:'Date', -4:'DeletionMark', -5:'Ref', -7:'Posted'},
    'AccumulationRegister': REGISTER_FIELDS | {-9:'RecordType'},
    'InformationRegister': REGISTER_FIELDS,
    'AccountingRegister': REGISTER_FIELDS,
    'ChartOfAccounts': {-2:'Ref', -4:'DeletionMark', -5:'Predefined', -6:'Parent', -7:'Code',
                        -8:'Description', -10:'Type', -11:'OffBalance', -28:'PredefinedDataName'},
    'BusinessProcess': {-2:'Number', -3:'Date', -4:'DeletionMark', -5:'Ref', -7:'Completed', -9:'Started'},
    'Task': {-2:'Number', -3:'Date', -4:'DeletionMark', -5:'Ref', -7:'BusinessProcess', -8:'RoutePoint',
             -9:'Description', -10:'Executed'},
    'ExchangePlan': {-2:'Code', -3:'Description', -4:'DeletionMark', -6:'Ref', -9:'SentNo',
                     -10:'ReceivedNo', -13:'ThisNode', -14:'ExchangeDate'},
    'ChartOfCalculationTypes': {-2:'Code', -3:'Description', -6:'Ref'},
    'ChartOfCharacteristicTypes': {-2:'Ref', -4:'DeletionMark', -5:'Predefined',
                                   -8:'Code', -9:'Description', -14:'PredefinedDataName'},
    'CalculationRegister': {-2:'Recorder', -3:'LineNumber', -4:'CalculationType', -10:'Active',
                            -11:'ReversingEntry', -13:'RegistrationPeriod'},
    'DocumentJournal': {-2:'Number', -4:'DeletionMark', -7:'Posted', -100:'Date', -101:'Ref'},
    'Sequence': {-2:'Recorder', -3:'Period'},
}
ROUTES = {kind: next((suffix, rule) for suffix, rule in native_streams.routes(kind).items()
                    if rule['codec'] == 'AdditionalIndexes') for kind in STANDARD_FIELDS}

# Designer 8.5.1.1529 native selectors for an ordinary tabular table.
TABULAR_LINE_NUMBER = {
    'Catalog':-10, 'Document':-10,
    'BusinessProcess':-10, 'Task':-10, 'ExchangePlan':-10, 'ChartOfCharacteristicTypes':-10,
    'ChartOfAccounts':-16, 'ChartOfCalculationTypes':-100,
}
