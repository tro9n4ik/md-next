import json
import pytest
from app.services.release_notes import parse_notes,installed_notes

def test_notes_include_all_new_versions_and_render_plain_text(tmp_path):
    payload={'releases':[{'version':'2.6.0','title':'Новая версия','sections':[{'title':'Сеть','items':['Добавил доступ','<script>plain text</script>']}]},{'version':'2.5.14','sections':[{'items':['Старое']}]}]}
    data=json.dumps(payload).encode()
    result=parse_notes(data,'2.5.14')
    assert len(result)==1 and result[0]['version']=='2.6.0' and result[0]['sections'][0]['items'][1]=='<script>plain text</script>'
    assert parse_notes(data,'2.6.0')==[]
    assert installed_notes(tmp_path)==[]
    (tmp_path/'release-notes.json').write_bytes(data)
    assert installed_notes(tmp_path)[0]['title']=='Новая версия'
    with pytest.raises(ValueError):parse_notes(b' '*131073)


def test_hotfix_versions_are_newer_and_displayed_after_three_part_release():
    from app.services.release_notes import version_tuple
    assert version_tuple('2.6.1')==version_tuple('2.6.1.0')
    assert version_tuple('2.6.1')<version_tuple('2.6.1.1')<version_tuple('2.6.2')
    payload={'releases':[{'version':'2.6.1.1','title':'Фикс агента','sections':[{'items':['Закрыл SQLite']}]}]}
    data=json.dumps(payload).encode()
    assert parse_notes(data,'2.6.1')[0]['version']=='2.6.1.1'
    assert parse_notes(data,'2.6.1.1')==[]
    assert version_tuple('2.6.1.1.1')==(0,0,0,0)
