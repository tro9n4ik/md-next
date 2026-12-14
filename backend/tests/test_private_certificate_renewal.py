import base64
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from app.services.private_access import pki
from app.services.private_access.renewal import RenewalError, message, verify

AGENT='a'*32
NOW=datetime.now(timezone.utc).replace(microsecond=0)


def proof(material, *, timestamp=None, nonce='b'*48):
    timestamp=int(NOW.timestamp()) if timestamp is None else timestamp
    key=serialization.load_pem_private_key(material['agent.key'],None)
    signature=key.sign(message(AGENT,timestamp,nonce),ec.ECDSA(hashes.SHA256()))
    return {'agent_id':AGENT,'timestamp':timestamp,'nonce':nonce,'certificate':material['agent.pem'].decode(),
        'signature':base64.urlsafe_b64encode(signature).rstrip(b'=').decode(),'credential':'c'*43}


def test_offline_expired_certificate_requires_original_key_and_fresh_proof():
    old=pki.issue_pair(AGENT,('panel.example.com',),now=NOW-timedelta(days=3700))
    request=proof(old)
    assert verify(request,old['agent.pem'],now=NOW.timestamp())
    foreign=pki.issue_pair(AGENT,('panel.example.com',))
    for changed in (request|{'nonce':'d'*48},proof(foreign),request|{'agent_id':'d'*32}):
        with pytest.raises(RenewalError,match='PNA_RENEW_AUTH'):verify(changed,old['agent.pem'],now=NOW.timestamp())
    with pytest.raises(RenewalError,match='PNA_RENEW_TIME'):
        verify(proof(old,timestamp=int(NOW.timestamp())-301),old['agent.pem'],now=NOW.timestamp())


def test_issuer_key_is_opt_in_and_never_part_of_default_bundle():
    assert 'ca.key' not in pki.issue_pair(AGENT,('panel.example.com',))
    material=pki.issue_pair(AGENT,('panel.example.com',),retain_issuer=True)
    ca=x509.load_pem_x509_certificate(material['ca.pem'])
    wrong=ec.generate_private_key(ec.SECP256R1())
    with pytest.raises(ValueError):pki.issue_certificate(ca,wrong,wrong.public_key(),AGENT)


@pytest.fixture
def signer(tmp_path,monkeypatch):
    path=Path(__file__).resolve().parents[2]/'scripts/private-certificate-renew.py'
    spec=importlib.util.spec_from_file_location('certificate_signer_test',path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    state=tmp_path/'state';relay=tmp_path/'relay';access=tmp_path/'access'
    for folder in (state,relay,access):folder.mkdir()
    material=pki.issue_pair(AGENT,('panel.example.com',),now=NOW-timedelta(days=3700))
    for role in ('agent','server'):
        folder=state/'bundle'/role;folder.mkdir(parents=True)
        for name in ('ca.pem',role+'.pem',role+'.key'):(folder/name).write_bytes(material[name])
    original={'frps.json':{'transport':{'tls':{}}},'control.json':{}}
    for name,value in original.items():(relay/name).write_text(json.dumps(value))
    def write(path,value,*args):
        data=value if isinstance(value,bytes) else json.dumps(value).encode()
        path.write_bytes(data)
    runtime=SimpleNamespace(STATE=state,RELAY=relay,ACCESS=access,write=write)
    instance=module.Renewal(runtime,now=NOW)
    instance.agent={'agent_id':AGENT};instance.domain='panel.example.com'
    # Real UID, O_NOFOLLOW, service ownership and mTLS checks run separately on
    # the disposable root/systemd runner. This fixture exercises transactions.
    monkeypatch.setattr(instance,'read_file',lambda path,**kw:Path(path).read_bytes())
    monkeypatch.setattr(instance,'owned_directory',lambda path,*args:path.mkdir(exist_ok=True))
    monkeypatch.setattr(module.os,'chown',lambda *args:None,raising=False)
    instance.owned_directory(instance.folder)
    calls=[];metadata=[]
    monkeypatch.setattr(instance,'active_services',lambda:['md-next-private-control'])
    monkeypatch.setattr(instance,'restart',lambda names,**kw:calls.append((names,kw)))
    monkeypatch.setattr(instance,'verify_control',lambda *args:None)
    monkeypatch.setattr(instance,'metadata',lambda current:metadata.append(current))
    key=serialization.load_pem_private_key(material['agent.key'],None).public_key()
    return instance,key,calls,metadata,material,original


def test_legacy_expired_ca_recovers_and_lost_response_reuses_certificate(signer):
    instance,key,calls,metadata,old,_=signer
    result=instance.apply(key)
    cert=x509.load_pem_x509_certificate(result['certificate_pem'].encode())
    assert pki.public_bytes(cert.public_key())==pki.public_bytes(key)
    assert cert.not_valid_after_utc==NOW+timedelta(days=90)
    assert result['ca_pem']!=old['ca.pem'].decode()
    assert calls==[(['md-next-private-control'],{})]
    assert not (instance.folder/'pending.json').exists()
    assert instance.apply(key)==result and len(calls)==1
    assert (instance.m.STATE/'bundle/agent/agent.key').read_bytes()==old['agent.key']
    assert all('PRIVATE KEY' not in value for name,value in result.items() if isinstance(value,str))


def test_service_failure_restores_both_configs_without_committing(signer,monkeypatch):
    instance,key,calls,_,_,original=signer
    def fail(*args):raise OSError('private diagnostic must not escape')
    monkeypatch.setattr(instance,'verify_control',fail)
    with pytest.raises(RenewalError,match='PNA_RENEW_SERVICES'):instance.apply(key)
    assert calls[-1]==(['md-next-private-control'],{'rollback':True})
    assert instance.current() is None
    assert not (instance.folder/'pending.json').exists()
    for name,value in original.items():assert json.loads((instance.m.RELAY/name).read_text())==value


def test_interrupted_commit_repairs_metadata_without_reverting_certificates(signer,monkeypatch):
    instance,key,calls,metadata,_,_=signer
    original=instance.metadata
    monkeypatch.setattr(instance,'metadata',lambda value:(_ for _ in ()).throw(OSError('disk error')))
    with pytest.raises(OSError):instance.apply(key)
    committed=instance.current()
    assert committed and (instance.folder/'pending.json').exists()
    monkeypatch.setattr(instance,'metadata',original)
    instance.recover()
    assert metadata[-1]==committed and len(calls)==1
    assert not (instance.folder/'pending.json').exists()


def test_nonce_replay_is_rejected_and_old_nonces_are_pruned(signer):
    instance,*_=signer
    request={'nonce':'a'*48}
    instance.consume_nonce(request)
    with pytest.raises(RenewalError,match='PNA_RENEW_REPLAY'):instance.consume_nonce(request)
    instance.now+=timedelta(seconds=601)
    instance.consume_nonce(request)


def test_root_enrolled_legacy_requires_original_key_registry_and_enabled_feature(tmp_path,monkeypatch):
    import hashlib,sqlite3
    spec=importlib.util.spec_from_file_location('legacy_signer_test',Path(__file__).resolve().parents[2]/'scripts/private-certificate-renew.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    root=tmp_path/'panel';(root/'backend').mkdir(parents=True)
    (root/'backend/.env').write_text('PANEL_PUBLIC_URL=https://panel.example.com\nJWT_SECRET_KEY=test-secret\n')
    state=tmp_path/'private-legacy';(state/'bundle/agent').mkdir(parents=True)
    registry=tmp_path/'md-next-private-relay/registry.db';registry.parent.mkdir()
    with sqlite3.connect(registry) as db:
        db.execute('CREATE TABLE agents(id TEXT,credential_hash TEXT,revoked INTEGER)')
        db.execute('INSERT INTO agents VALUES(?,?,0)',(AGENT,hashlib.sha256(('c'*43).encode()).hexdigest()))
    material=pki.issue_pair(AGENT,('panel.example.com',),now=NOW-timedelta(days=3700))
    (state/'bundle/agent/agent.json').write_text(json.dumps({'agent_id':AGENT}))
    (state/'bundle/agent/agent.pem').write_bytes(material['agent.pem'])
    (state/'manifest.json').write_text(json.dumps({'legacy_version':1,'binding':hashlib.sha256(b'https://panel.example.com\0test-secret').hexdigest()}))
    enabled=[True]
    runtime=SimpleNamespace(STATE=state,ROOT=root,ACCESS=tmp_path/'access',contract=SimpleNamespace(primary_url=lambda x:x),feature_enabled=lambda:enabled[0],private_state=lambda:None)
    signer=module.LegacyRenewal(runtime,now=NOW)
    monkeypatch.setattr(signer,'read_file',lambda path,**kw:Path(path).read_bytes())
    request=proof(material)
    assert signer.authorize(request)
    with pytest.raises(RenewalError):signer.authorize(proof(pki.issue_pair(AGENT,('panel.example.com',))))
    with sqlite3.connect(registry) as db:db.execute('UPDATE agents SET revoked=1')
    with pytest.raises(RenewalError):signer.authorize(request)
    with sqlite3.connect(registry) as db:db.execute('UPDATE agents SET revoked=0')
    enabled[0]=False
    with pytest.raises(RenewalError):signer.authorize(request)
    enabled[0]=True
    (state/'manifest.json').write_text('{}')
    with pytest.raises(RenewalError,match='PNA_RENEW_STATE'):signer.authorize(request)


@pytest.mark.skipif(__import__('os').name!='posix',reason='POSIX permission modes')
def test_certificate_directories_are_service_readable_under_strict_umask(tmp_path,monkeypatch):
    import os,stat
    spec=importlib.util.spec_from_file_location('directory_modes_test',Path(__file__).resolve().parents[2]/'scripts/private-certificate-renew.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    # CI runs unprivileged; root ownership checks have their own integration runner.
    original=Path.stat
    def root_stat(path,*args,**kw):
        value=original(path,*args,**kw)
        from types import SimpleNamespace
        return os.stat_result((value.st_mode,value.st_ino,value.st_dev,value.st_nlink,0,value.st_gid,value.st_size,value.st_atime,value.st_mtime,value.st_ctime))
    monkeypatch.setattr(Path,'stat',root_stat)
    signer=module.Renewal(SimpleNamespace(STATE=tmp_path))
    previous=os.umask(0o077)
    try:
        directory=tmp_path/'certificates'
        signer.owned_directory(directory,0o750)
        assert stat.S_IMODE(original(directory).st_mode)==0o750
        directory.chmod(0o700)
        signer.owned_directory(directory,0o750)
        assert stat.S_IMODE(original(directory).st_mode)==0o750
    finally:os.umask(previous)
