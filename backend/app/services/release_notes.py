"""Bounded, plain-text release notes for the web updater."""
import json
import re
from pathlib import Path

def version_tuple(value):
    if not isinstance(value,str) or not re.fullmatch(r'\d+\.\d+\.\d+(?:\.\d+)?',value):
        return (0,0,0,0)
    parts=tuple(map(int,value.split('.')))
    return parts+(0,)*(4-len(parts))


def parse_notes(content,installed=None):
    if len(content)>131072:raise ValueError('Release notes too large')
    rows=json.loads(content).get('releases',[])
    result=[]
    for row in rows[:30]:
        if installed and version_tuple(row.get('version',''))<=version_tuple(installed):continue
        sections=[]
        for section in row.get('sections',[])[:12]:
            items=[str(item)[:1000] for item in section.get('items',[])[:30]]
            if items:sections.append({'title':str(section.get('title','Изменения'))[:120],'items':items})
        if sections:result.append({'version':str(row.get('version',''))[:30],'title':str(row.get('title',''))[:160],'sections':sections})
    return result

def installed_notes(root):
    try:return parse_notes((Path(root)/'release-notes.json').read_bytes())[:1]
    except (OSError,ValueError,TypeError,AttributeError):return []
