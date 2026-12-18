"""Use the stock reader for witnessed chart and planner variants."""

from dataclasses import dataclass

from crs_tools.metadata.forms import native_form_reader as forms
from crs_tools.formats.native_metadata import splice
from crs_tools.formats import native_metadata as native
from crs_tools.formats import xml_namespaces


CHART = '{http://v8.1c.ru/8.2/data/chart}'
PLANNER = '{http://v8.1c.ru/8.3/data/planner}'
CHART_TYPE = '3543ef08-3316-4f7e-9447-0cd0a1cbf1d5'
PLANNER_TYPE = '43dc7f37-5b1d-42a7-8f28-f545080d0255'
CHART_PATTERN = '{"Pattern",{"#",'+CHART_TYPE+'}}'
PLANNER_PATTERN = '{"Pattern",{"#",'+PLANNER_TYPE+'}}'
VARIANTS = {'8':'Bar','45':'Donut'}


@dataclass(frozen=True)
class Setting:
    tag: str
    before: str
    after: str
    rebuild: str = ''


def chart_variant(holder):
    if (len(holder)!=4 or tuple(map(native.render,holder[:3]))!=('"#"',CHART_TYPE,'{11}')):
        return None
    record = holder[3]
    if not isinstance(record,list) or len(record)!=223 or native.render(record[0])!='75':
        return None
    code = native.render(record[20])
    if code not in VARIANTS:
        return None
    rebuild = native.render(record[139])
    if not rebuild.isascii() or not rebuild.isdecimal():
        raise ValueError('Unverified native chart rebuild time')
    return record[20],Setting(CHART+'chartType','Line',VARIANTS[code],rebuild)


def planner_variant(holder):
    if len(holder)!=3 or tuple(map(native.render,holder[:2]))!=('"#"',PLANNER_TYPE):
        return None
    record = holder[2]
    if not isinstance(record,list) or len(record)<33 or native.render(record[0])!='8':
        return None
    count = native.render(record[1])
    if not count.isascii() or not count.isdecimal() or len(record)!=33+int(count):
        return None
    tail = record[2+int(count):]
    if tuple(native.render(tail[index]) for index in (0,17,19,22))!=('0','1','0','1'):
        return None
    return tail[22],Setting(PLANNER+'itemsBehaviorWhenSpaceInsufficient','CollapseItems','ShowAllItems')


def project(raw):
    """Replace only the witnessed value slot in the temporary design record."""
    if b'"Chart"' not in raw and b'"Planner"' not in raw:
        return raw,{}
    edits = []
    settings = {}
    profiles = {CHART_PATTERN:('"Chart"',chart_variant),PLANNER_PATTERN:('"Planner"',planner_variant)}
    for row in forms.attribute_entries(forms.bundle(raw)):
        if len(row)!=16 or native.render(row[0])!='9':
            continue
        profile = profiles.get(native.render(row[5]))
        if profile is None:
            continue
        name,read_variant = profile
        outer = row[14]
        if not isinstance(outer,list) or len(outer)!=4 or tuple(map(native.render,outer[:3]))!=('0','1',name):
            continue
        variant = read_variant(outer[3]) if isinstance(outer[3],list) else None
        if variant is None:
            continue
        slot,setting = variant
        identity = native.val(row[1][0]),native.val(row[3])
        if identity in settings:
            raise ValueError('Duplicate native visual settings owner')
        settings[identity] = setting
        edits.append((slot.start,slot.end,'0'))
    return (splice(raw,raw.decode('utf-8-sig'),edits),settings) if edits else (raw,{})


def restore(raw, settings):
    """Restore the variant on its verified attribute without rewriting the remaining settings."""
    if not settings:
        return raw
    root,scopes = xml_namespaces.parse(raw.decode('utf-8-sig'))
    pending = dict(settings)
    for node in root.findall(forms.Q+'Attributes/'+forms.Q+'Attribute'):
        identity = node.get('id'),node.get('name')
        if identity not in pending:
            continue
        setting = pending.pop(identity)
        design = node.findall(forms.Q+'Settings')
        if len(design)!=1:
            raise ValueError('Missing compiled visual settings')
        values = list(design[0].iter(setting.tag))
        if len(values)!=1 or values[0].attrib or len(values[0]) or values[0].text!=setting.before:
            raise ValueError('Compiled visual settings differ from the native owner')
        if setting.rebuild:
            times = list(design[0].iter(CHART+'rebuildTime'))
            if len(times)!=1 or times[0].attrib or len(times[0]) or times[0].text!=setting.rebuild:
                raise ValueError('Compiled visual settings differ from the native owner')
        values[0].text = setting.after
    if pending:
        raise ValueError('The exporter omitted an owner of visual settings')
    return xml_namespaces.render(root,'',scopes).encode('utf-8-sig' if raw.startswith(b'\xef\xbb\xbf') else 'utf-8')
