"""Render shared stack templates with an explicitly selected public network profile."""
from copy import deepcopy
from pathlib import Path
import re
import yaml

STACKS = Path(__file__).resolve().parent/'stacks'
TOKEN = re.compile(r'__([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*)__')


def read(path):
    try:
        return yaml.safe_load(Path(path).read_text())
    except yaml.YAMLError:
        raise ValueError('invalid stack/profile YAML') from None


def profile(path):
    data=read(path)
    if (not isinstance(data,dict) or data.get('schema')!=1
            or not isinstance(data.get('values'),dict)
            or not isinstance(data.get('components'),dict)):
        raise ValueError('invalid network profile')
    return data


def merge(base, override):
    if isinstance(base,dict) and isinstance(override,dict):
        result=deepcopy(base)
        for key,value in override.items():
            result[key]=merge(result[key],value) if key in result else deepcopy(value)
        return result
    return deepcopy(override)


def expand(value, values):
    if isinstance(value,str):
        match=TOKEN.fullmatch(value)
        if match:
            if match[1] not in values:raise ValueError('missing network profile value')
            return deepcopy(values[match[1]])
        def substitute(match):
            if match[1] not in values or isinstance(values[match[1]],(dict,list)):
                raise ValueError('invalid embedded profile value: '+match[1])
            return str(values[match[1]])
        return TOKEN.sub(substitute,value)
    if isinstance(value,list):
        result=[]
        for item in value:
            rendered=expand(item,values)
            if isinstance(item,str) and TOKEN.fullmatch(item) and isinstance(rendered,list):
                result.extend(rendered)
            else:result.append(rendered)
        return result
    if isinstance(value,dict):
        result={}
        for key,item in value.items():
            match=TOKEN.fullmatch(item) if isinstance(item,str) else None
            if match and match[1] in values and values[match[1]] is None:continue
            result[expand(key,values) if isinstance(key,str) and TOKEN.fullmatch(key) else key]=expand(item,values)
        return result
    return value


def load(network, component):
    data=profile(network)
    if component not in data['components']:raise ValueError('component is not enabled for this network')
    entry=data['components'][component]
    if not isinstance(entry,dict):raise ValueError('invalid component settings')
    name=entry.get('template',component)
    if not isinstance(name,str) or not re.fullmatch(r'[a-z0-9-]+',name):raise ValueError('invalid template name')
    document=read(STACKS/(name+'.yml'))
    if not isinstance(document,dict) or set(document)!={'template'}:raise ValueError('invalid stack template')
    values={**data['values'],**entry.get('values',{})}
    spec=expand(document['template'],values)
    if not isinstance(spec,dict) or not isinstance(spec.get('services'),dict) or not spec['services']:
        raise ValueError('template must define services')
    selected=entry.get('services',list(spec['services']))
    if not isinstance(selected,list) or not selected or any(role not in spec['services'] for role in selected):
        raise ValueError('invalid service selection')
    subset=set(selected)!=set(spec['services'])
    spec['services']={role:spec['services'][role] for role in selected}
    if subset:
        for section in ('volumes','networks','secrets','configs'):
            used=set()
            for service in spec['services'].values():
                for item in service.get(section,[]):
                    used.add(item.split(':',1)[0] if isinstance(item,str) else item['source'])
            if section in spec:spec[section]={k:v for k,v in spec[section].items() if k in used}
    for section in ('configs','secrets','volumes','networks'):
        if not spec.get(section):spec.pop(section,None)
    for section in ('configs','secrets'):
        for definition in spec.get(section,{}).values():
            if 'file' in definition:definition['file']=str((STACKS/definition['file']).resolve())
    return spec


render=load
