"""An update must not start disabled services or claim unowned units."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark=pytest.mark.skipif(os.name!='posix',reason='POSIX ownership and permissions')


@pytest.fixture
def runtime(tmp_path,monkeypatch):
    spec=importlib.util.spec_from_file_location('private_refresh_test',Path(__file__).resolve().parents[2]/'scripts/private-network-setup.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    state=tmp_path/'private-setup';state.mkdir(mode=0o700)
    units=tmp_path/'units';units.mkdir();root=tmp_path/'app';(root/'backend').mkdir(parents=True)
    monkeypatch.setattr(module,'STATE',state);monkeypatch.setattr(module,'UNITS',units);monkeypatch.setattr(module,'ROOT',root)
    # CI test user is not root; preserve real mode/symlink tests while mapping
    # only ownership for this disposable fixture. Real root checks run in systemd CI.
    original=Path.stat
    def stat(path,*args,**kwargs):
        value=original(path,*args,**kwargs)
        if path==state or path.parent==units:
            return SimpleNamespace(st_uid=0,st_mode=value.st_mode)
        return value
    monkeypatch.setattr(Path,'stat',stat)
    manifest={'ready':True,'units':{}}
    for name in ('md-next-private-control','md-next-private-gateway'):
        path=units/(name+'.service');path.write_text(name);path.chmod(0o644)
        manifest['units'][name]=hashlib.sha256(path.read_bytes()).hexdigest()
    (state/'manifest.json').write_text(json.dumps(manifest))
    calls=[]
    def run(*args,**kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=1 if args[-1]=='md-next-private-gateway' and 'is-active' in args else 0)
    monkeypatch.setattr(module,'run',run)
    return module,calls


def test_refresh_active_owned_consumers_only(runtime):
    module,calls=runtime
    assert module.refresh_services()==['md-next-private-control']
    assert calls[-1]==('systemctl','try-restart','md-next-private-control')
    assert not any('md-next-private-relay' in call for call in calls)


def test_refresh_refuses_changed_unit_before_any_restart(runtime):
    module,calls=runtime
    (module.UNITS/'md-next-private-gateway.service').write_text('foreign service')
    with pytest.raises(module.Error) as error:module.refresh_services()
    assert error.value.code=='PNA_OCCUPIED'
    assert not any('try-restart' in call for call in calls)


def test_refresh_skips_isolated_staging(runtime):
    module,calls=runtime
    (module.ROOT/'backend/.env').write_text('MDNEXT_MIGRATION_STAGING=1\n')
    assert module.refresh_services()==[] and not calls
