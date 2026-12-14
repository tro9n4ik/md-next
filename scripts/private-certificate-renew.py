#!/usr/bin/python3
"""Finite root certificate renewal. No caller-selected paths, names or commands."""
import base64
from contextlib import closing
from datetime import datetime,timedelta,timezone
import hashlib
import hmac
import http.client
import importlib.util
import json
import os
from pathlib import Path
import re
import socket
import sqlite3
import ssl
import stat
import sys
import time
from urllib.parse import urlsplit
import uuid

ROOT=Path('/opt/md-next')
sys.path.insert(0,str(ROOT/'backend'))
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from app.services.private_access import pki
from app.services.private_access.renewal import RenewalError,validate,verify,ERRORS
from app.services.crypto import encrypt_secret


class Renewal:
    def __init__(self,runtime,*,now=None):
        self.m=runtime;self.now=now or datetime.now(timezone.utc)
        self.folder=runtime.STATE/'certificate-renewal'
        self.manifest=None;self.agent=None;self.secret=None;self.domain=None

    def read_file(self,path,*,root=True):
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
        try:
            info=os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_mode&0o022 or (root and info.st_uid!=0):raise RenewalError('PNA_RENEW_STATE')
            with os.fdopen(fd,'rb',closefd=False) as stream:return stream.read(1024*1024)
        finally:os.close(fd)

    def owned_directory(self,path,mode=0o700):
        if not path.exists():path.mkdir(mode=mode)
        if path.is_symlink() or path.stat().st_uid!=0 or path.stat().st_mode&0o022:raise RenewalError('PNA_RENEW_STATE')
        # The privileged helper runs with umask 077; certificate directories
        # must still be traversable by the dedicated service group.
        os.chmod(path,mode)

    def authorize(self,value):
        self.m.private_state();self.manifest=self.m.read(self.m.STATE/'manifest.json')
        if self.manifest.get('ready') is not True:raise RenewalError('PNA_RENEW_STATE')
        for path in (self.m.ACCESS,self.m.RELAY):
            # ACCESS intentionally has a named API write ACL and sticky bit.
            forbidden=0o002 if path==self.m.ACCESS else 0o022
            if not self.m.owns(path,self.manifest['id']) or path.stat().st_uid!=0 or path.stat().st_mode&forbidden:raise RenewalError('PNA_RENEW_STATE')
        from dotenv import dotenv_values
        environment=dotenv_values(self.m.ROOT/'backend/.env',interpolate=False)
        if environment.get('MDNEXT_MIGRATION_STAGING')=='1' or not self.m.feature_enabled():raise RenewalError()
        primary=self.m.contract.primary_url(environment.get('PANEL_PUBLIC_URL',''))
        self.secret=environment.get('JWT_SECRET_KEY')
        if not self.secret or self.manifest.get('binding')!=hashlib.sha256((primary+'\0'+self.secret).encode()).hexdigest():raise RenewalError('PNA_RENEW_STATE')
        self.domain=urlsplit(primary).hostname
        self.agent=json.loads(self.read_file(self.m.STATE/'bundle/agent/agent.json'))
        if value['agent_id']!=self.agent['agent_id']:raise RenewalError()
        with closing(sqlite3.connect((self.m.ACCESS/'registry/agents.db').as_uri()+'?mode=ro',uri=True,timeout=2)) as registry:
            row=registry.execute('SELECT credential_hash,revoked FROM agents WHERE id=?',(value['agent_id'],)).fetchone()
        if not row or row[1] or not hmac.compare_digest(row[0],hashlib.sha256(value['credential'].encode()).hexdigest()):raise RenewalError()
        trusted=self.read_file(self.m.STATE/'bundle/agent/agent.pem')
        return verify(value,trusted,now=self.now.timestamp())

    def consume_nonce(self,value):
        path=self.folder/'nonces.json'
        old=json.loads(self.read_file(path)) if path.exists() else {}
        if not isinstance(old,dict):raise RenewalError('PNA_RENEW_STATE')
        entries={k:v for k,v in old.items() if isinstance(v,(int,float)) and v>self.now.timestamp()-600}
        digest=hashlib.sha256(value['nonce'].encode()).hexdigest()
        if digest in entries:raise RenewalError('PNA_RENEW_REPLAY')
        if len(entries)>=256:raise RenewalError('PNA_RENEW_BUSY')
        entries[digest]=self.now.timestamp();self.m.write(path,entries)

    def current(self):
        path=self.folder/'current.json'
        return json.loads(self.read_file(path)) if path.exists() else None

    def metadata(self,current):
        path=self.m.ACCESS/'management.json'
        info=path.lstat()
        existing=json.loads(self.read_file(path,root=False))
        # All secret material comes from root's original bundle, never an
        # API-writable recovery JSON. Approved targets are added by recovery API.
        bundle=self.m.contract.agent_bundle(self.m.STATE/'bundle')
        bundle['certificates']['ca_pem']=current['ca_pem']
        bundle['certificates']['certificate_pem']=current['certificate_pem']
        allowed={k:existing[k] for k in ('ui_url','ui_password_encrypted','device_management','managed_setup') if k in existing}
        allowed.update(bundle_encrypted=encrypt_secret(json.dumps(bundle),installation_secret=self.secret),
            expires_at=current['expires_at'],renewal_enabled=True,renewal_checked_at=self.now.timestamp(),
            renewal_updated_at=current['updated_at'],server_expires_at=current['server_expires_at'])
        self.m.write(path,allowed,0o640,info.st_uid,info.st_gid)

    def active_services(self):
        result=[]
        for name in ('md-next-private-relay','md-next-private-control'):
            path=self.m.UNITS/(name+'.service')
            if path.is_symlink() or path.stat().st_uid!=0 or hashlib.sha256(path.read_bytes()).hexdigest()!=self.manifest['units'].get(name):raise RenewalError('PNA_RENEW_STATE')
            if self.m.run('systemctl','is-active','--quiet',name,check=False).returncode==0:result.append(name)
        return result

    def restart(self,names,*,rollback=False):
        if rollback:
            names=[name for name in names if
                self.m.run('systemctl','is-active','--quiet',name,check=False).returncode==0 or
                self.m.run('systemctl','is-failed','--quiet',name,check=False).returncode==0]
        if not names:return
        operation='restart' if rollback else 'try-restart'
        if self.m.run('systemctl',operation,*names,check=False).returncode:raise RenewalError('PNA_RENEW_SERVICES')

    def restore(self,journal):
        gid=self.m.RELAY.stat().st_gid
        for name in ('frps.json','control.json'):
            self.m.write(self.m.RELAY/name,base64.b64decode(journal['previous'][name]),0o640,0,gid)
        self.restart(journal['active'],rollback=True)

    def recover(self):
        pending=self.folder/'pending.json'
        if not pending.exists():return
        journal=json.loads(self.read_file(pending));current=self.current()
        if current and current['generation']==journal['generation']:self.metadata(current)
        else:self.restore(journal)
        pending.unlink()

    def authority(self,current):
        if current:
            identity=current['issuer']
            if not re.fullmatch('[a-f0-9]{32}',identity):raise RenewalError('PNA_RENEW_STATE')
            directory=self.folder/('issuer-'+identity)
            cert=x509.load_pem_x509_certificate(self.read_file(directory/'ca.pem'))
            key=serialization.load_pem_private_key(self.read_file(directory/'ca.key'),password=None)
            if pki.public_bytes(cert.public_key())!=pki.public_bytes(key.public_key()):raise RenewalError('PNA_RENEW_STATE')
            if cert.not_valid_after_utc>self.now+timedelta(days=180):return identity,cert,key
            cert,key=pki.create_authority(self.agent['agent_id'],now=self.now)
        elif (self.m.STATE/'bundle/server/ca.key').exists():
            cert=x509.load_pem_x509_certificate(self.read_file(self.m.STATE/'bundle/server/ca.pem'))
            key=serialization.load_pem_private_key(self.read_file(self.m.STATE/'bundle/server/ca.key'),password=None)
            if cert.not_valid_after_utc<=self.now+timedelta(days=180):cert,key=pki.create_authority(self.agent['agent_id'],now=self.now)
        else:cert,key=pki.create_authority(self.agent['agent_id'],now=self.now)
        identity=uuid.uuid4().hex;directory=self.folder/('issuer-'+identity);self.owned_directory(directory)
        self.m.write(directory/'ca.pem',cert.public_bytes(serialization.Encoding.PEM));self.m.write(directory/'ca.key',pki.key_bytes(key))
        return identity,cert,key

    def verify_control(self,generation,active):
        if 'md-next-private-control' not in active:return
        context=ssl.create_default_context(cafile=str(generation/'ca.pem'))
        context.load_cert_chain(generation/'agent.pem',self.m.STATE/'bundle/agent/agent.key')
        end=time.monotonic()+20
        while time.monotonic()<end:
            try:
                with socket.create_connection(('127.0.0.1',self.m.contract.CONTROL_PORT),timeout=2) as connection:
                    with context.wrap_socket(connection,server_hostname=self.domain) as secured:
                        secured.sendall(b'GET /health HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n')
                        response=http.client.HTTPResponse(secured);response.begin()
                        if response.status==200 and json.loads(response.read(1024)).get('status')=='ready':return
            except (OSError,http.client.HTTPException,ValueError,AttributeError):pass
            time.sleep(0.25)
        raise RenewalError('PNA_RENEW_SERVICES')

    def apply(self,key):
        current=self.current();issuer,ca,ca_key=self.authority(current)
        ca_pem=ca.public_bytes(serialization.Encoding.PEM).decode('ascii')
        initial=self.m.STATE/'bundle'
        previous_client=x509.load_pem_x509_certificate((current['certificate_pem'].encode() if current else self.read_file(initial/'agent/agent.pem')))
        same_ca=(current['issuer']==issuer) if current else ca.public_bytes(serialization.Encoding.PEM)==self.read_file(initial/'server/ca.pem')
        renew_client=not same_ca or previous_client.not_valid_after_utc<=self.now+timedelta(days=pki.RENEW_BEFORE_DAYS)
        client=pki.issue_certificate(ca,ca_key,key,self.agent['agent_id'],now=self.now) if renew_client else previous_client
        previous_server=x509.load_pem_x509_certificate(current['server_pem'].encode() if current else self.read_file(initial/'server/server.pem'))
        renew_server=not same_ca or previous_server.not_valid_after_utc<=self.now+timedelta(days=pki.RENEW_BEFORE_DAYS)
        if current and not renew_client and not renew_server:self.metadata(current);return current
        identity=uuid.uuid4().hex
        holder=self.m.RELAY/'certificates';self.owned_directory(holder,0o750)
        gid=self.m.RELAY.stat().st_gid;os.chown(holder,0,gid)
        generation=holder/identity;self.owned_directory(generation,0o750);os.chown(generation,0,gid)
        if renew_server:
            server_key=ec.generate_private_key(ec.SECP256R1())
            server=pki.issue_certificate(ca,ca_key,server_key.public_key(),self.domain,server_names=(self.domain,),now=self.now)
            server_key_bytes=pki.key_bytes(server_key)
        else:
            server=previous_server
            server_key_bytes=self.read_file(Path(current['server_key_path']) if current else initial/'server/server.key')
        values={'ca.pem':ca_pem.encode(),'agent.pem':client.public_bytes(serialization.Encoding.PEM),
            'server.pem':server.public_bytes(serialization.Encoding.PEM),'server.key':server_key_bytes}
        for name,data in values.items():self.m.write(generation/name,data,0o640,0,gid)
        result={'generation':identity,'issuer':issuer,'ca_pem':ca_pem,
            'certificate_pem':values['agent.pem'].decode('ascii'),'expires_at':client.not_valid_after_utc.isoformat(),
            'server_pem':values['server.pem'].decode('ascii'),'server_key_path':str(generation/'server.key'),
            'server_expires_at':server.not_valid_after_utc.isoformat(),'updated_at':self.now.timestamp()}
        journal=None
        if renew_server:
            previous={name:base64.b64encode(self.read_file(self.m.RELAY/name)).decode() for name in ('frps.json','control.json')}
            active=self.active_services();journal={'generation':identity,'previous':previous,'active':active}
            self.m.write(self.folder/'pending.json',journal)
            try:
                frps=json.loads(base64.b64decode(previous['frps.json']))
                frps['transport']['tls'].update(certFile=str(generation/'server.pem'),keyFile=str(generation/'server.key'),trustedCaFile=str(generation/'ca.pem'))
                control=json.loads(base64.b64decode(previous['control.json']))
                control.update(certificate=str(generation/'server.pem'),private_key=str(generation/'server.key'),agent_ca=str(generation/'ca.pem'))
                self.m.write(self.m.RELAY/'frps.json',frps,0o640,0,gid);self.m.write(self.m.RELAY/'control.json',control,0o640,0,gid)
                self.restart(active);self.verify_control(generation,active)
            except Exception:
                self.restore(journal);(self.folder/'pending.json').unlink(missing_ok=True)
                raise RenewalError('PNA_RENEW_SERVICES') from None
        self.m.write(self.folder/'current.json',result)
        self.metadata(result)
        if journal:(self.folder/'pending.json').unlink(missing_ok=True)
        return result

    def renew(self,value):
        validate(value)
        try:
            with self.m.locked(self.m.STATE.parent/'maintenance.lock'):
                key=self.authorize(value);self.owned_directory(self.folder)
                self.consume_nonce(value);self.recover();result=self.apply(key)
                # Renewal is not an authorization lease or a heartbeat.
                return {'ca_pem':result['ca_pem'],'certificate_pem':result['certificate_pem'],
                    'expires_at':result['expires_at'],'check_after_seconds':86400}
        except RenewalError:raise
        except Exception as error:
            if getattr(error,'code',None)=='PNA_BUSY':raise RenewalError('PNA_RENEW_BUSY') from None
            raise RenewalError('PNA_RENEW_STATE') from None


class LegacyRenewal(Renewal):
    """Explicit root-enrolled preview installations; never adopted by HTTP."""
    def authorize(self,value):
        self.m.private_state()
        self.manifest=json.loads(self.read_file(self.m.STATE/'manifest.json'))
        if self.manifest.get('legacy_version')!=1:raise RenewalError('PNA_RENEW_STATE')
        from dotenv import dotenv_values
        env=dotenv_values(self.m.ROOT/'backend/.env',interpolate=False)
        primary=self.m.contract.primary_url(env.get('PANEL_PUBLIC_URL',''))
        self.secret=env.get('JWT_SECRET_KEY')
        if env.get('MDNEXT_MIGRATION_STAGING')=='1' or not self.m.feature_enabled():raise RenewalError()
        if not self.secret or self.manifest['binding']!=hashlib.sha256((primary+'\0'+self.secret).encode()).hexdigest():raise RenewalError('PNA_RENEW_STATE')
        self.domain=urlsplit(primary).hostname
        self.agent=json.loads(self.read_file(self.m.STATE/'bundle/agent/agent.json'))
        if value['agent_id']!=self.agent['agent_id']:raise RenewalError()
        registry=self.m.ACCESS.parent/'md-next-private-relay/registry.db'
        with closing(sqlite3.connect(registry.as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
            row=db.execute('SELECT credential_hash,revoked FROM agents WHERE id=?',(value['agent_id'],)).fetchone()
        if not row or row[1] or not hmac.compare_digest(row[0],hashlib.sha256(value['credential'].encode()).hexdigest()):raise RenewalError()
        return verify(value,self.read_file(self.m.STATE/'bundle/agent/agent.pem'),now=self.now.timestamp())


def legacy_runtime(runtime):
    from types import SimpleNamespace
    result=SimpleNamespace(**vars(runtime))
    result.STATE=runtime.STATE.with_name('private-legacy')
    def secure_state():
        for path in (result.STATE,*result.STATE.parents):
            info=path.lstat()
            if stat.S_ISLNK(info.st_mode) or info.st_uid!=0 or info.st_mode&0o022:raise RenewalError('PNA_RENEW_STATE')
        if result.STATE.stat().st_mode&0o077:raise RenewalError('PNA_RENEW_STATE')
    result.private_state=secure_state
    return result


def adopt_legacy(runtime,source):
    """Root CLI only. Source is a root-owned bundle obtained from the owner's NAS."""
    if (runtime.STATE/'manifest.json').exists():raise RenewalError('PNA_RENEW_STATE')
    target=legacy_runtime(runtime)
    if target.STATE.exists():raise RenewalError('PNA_RENEW_STATE')
    check=Renewal(runtime)
    # Refuse writable or symlinked ancestors of the recovery bundle and services.
    for path in (source,*source.parents,runtime.RELAY,*runtime.RELAY.parents,*runtime.ACCESS.parents):
        info=path.lstat()
        if stat.S_ISLNK(info.st_mode) or info.st_uid!=0 or info.st_mode&(0o002 if path==runtime.ACCESS else 0o022):raise RenewalError('PNA_RENEW_STATE')
    # Legacy ACCESS is intentionally owned by the API account, not a trust anchor.
    if runtime.ACCESS.is_symlink() or runtime.ACCESS.stat().st_mode&0o002:raise RenewalError('PNA_RENEW_STATE')
    if source.stat().st_mode&0o077:raise RenewalError('PNA_RENEW_STATE')
    bundle=json.loads(check.read_file(source))
    agent=bundle['config'];certs=bundle['certificates']
    if bundle.get('format')!=1 or not re.fullmatch('[a-f0-9]{32}',agent['agent_id']):raise RenewalError()
    from dotenv import dotenv_values
    env=dotenv_values(runtime.ROOT/'backend/.env',interpolate=False)
    primary=runtime.contract.primary_url(env.get('PANEL_PUBLIC_URL',''));secret=env.get('JWT_SECRET_KEY')
    if not secret or not runtime.feature_enabled() or env.get('MDNEXT_MIGRATION_STAGING')=='1':raise RenewalError()
    if urlsplit(agent['control_url']).hostname!=urlsplit(primary).hostname:raise RenewalError()
    certificate=x509.load_pem_x509_certificate(certs['certificate_pem'].encode())
    key=serialization.load_pem_private_key(certs['private_key_pem'].encode(),password=None)
    if not isinstance(key,ec.EllipticCurvePrivateKey) or not isinstance(key.curve,ec.SECP256R1):raise RenewalError()
    if pki.public_bytes(certificate.public_key())!=pki.public_bytes(key.public_key()):raise RenewalError()
    names=certificate.subject.get_attributes_for_oid(x509.oid.NameOID.COMMON_NAME)
    if len(names)!=1 or names[0].value!=agent['agent_id']:raise RenewalError()
    # The current server CA, rather than API-writable encrypted recovery JSON,
    # must vouch for the explicitly supplied certificate (even if it expired).
    ca=x509.load_pem_x509_certificate(check.read_file(runtime.RELAY/'ca.pem'))
    certificate.verify_directly_issued_by(ca)
    policy=json.loads((runtime.ACCESS/'access.json').read_text('utf-8'))
    registry=runtime.ACCESS.parent/'md-next-private-relay/registry.db'
    if policy.get('agent_id')!=agent['agent_id'] or policy.get('agent_registry')!=str(registry):raise RenewalError()
    with closing(sqlite3.connect(registry.as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
        row=db.execute('SELECT credential_hash,revoked FROM agents WHERE id=?',(agent['agent_id'],)).fetchone()
    if not row or row[1] or not hmac.compare_digest(row[0],hashlib.sha256(agent['credential'].encode()).hexdigest()):raise RenewalError()
    units={}
    for name in ('md-next-private-control','md-next-private-relay'):
        path=runtime.UNITS/(name+'.service');units[name]=hashlib.sha256(check.read_file(path)).hexdigest()
    control=json.loads(check.read_file(runtime.RELAY/'control.json'))
    expected={'registry':str(registry),'certificate':str(runtime.RELAY/'server.pem'),'private_key':str(runtime.RELAY/'server.key'),'agent_ca':str(runtime.RELAY/'ca.pem'),'resource_policy':str(runtime.ACCESS/'access.json')}
    if any(control.get(k)!=v for k,v in expected.items()):raise RenewalError('PNA_RENEW_STATE')
    frps=json.loads(check.read_file(runtime.RELAY/'frps.json'))
    tls=frps['transport']['tls']
    if any(tls.get(k)!=str(runtime.RELAY/v) for k,v in {'certFile':'server.pem','keyFile':'server.key','trustedCaFile':'ca.pem'}.items()):raise RenewalError('PNA_RENEW_STATE')
    # Check every input before publishing root trust. This operation never
    # changes resource permissions, registries, unit files or active services.
    with runtime.locked(runtime.STATE.parent/'maintenance.lock'):
        target.STATE.mkdir(mode=0o700)
        target.private_state()
        for role in ('agent','server'):(target.STATE/'bundle'/role).mkdir(parents=True,mode=0o700)
        for name,value in {'agent.json':json.dumps(agent).encode(),'agent.pem':certs['certificate_pem'].encode(),'agent.key':certs['private_key_pem'].encode(),'ca.pem':check.read_file(runtime.RELAY/'ca.pem')}.items():runtime.write(target.STATE/'bundle/agent'/name,value)
        for name in ('server.pem','server.key','ca.pem'):runtime.write(target.STATE/'bundle/server'/name,check.read_file(runtime.RELAY/name))
        runtime.write(target.STATE/'manifest.json',{'legacy_version':1,'binding':hashlib.sha256((primary+'\0'+secret).encode()).hexdigest(),'units':units})
    return {'ok':True,'message':'Старая установка зарегистрирована для автопродления. Агент повторит запрос автоматически.'}


def main():
    if os.geteuid()!=0:raise RenewalError('PNA_RENEW_STATE')
    spec=importlib.util.spec_from_file_location('certificate_runtime',Path(__file__).with_name('private-network-setup.py'))
    runtime=importlib.util.module_from_spec(spec);spec.loader.exec_module(runtime)
    if len(sys.argv)==3 and sys.argv[1]=='--adopt-legacy':return adopt_legacy(runtime,Path(sys.argv[2]))
    if (runtime.STATE.with_name('private-legacy')/'manifest.json').exists():
        runtime=legacy_runtime(runtime);handler=LegacyRenewal(runtime)
    else:handler=Renewal(runtime)
    payload=sys.stdin.buffer.read(32769)
    if len(payload)>32768:raise RenewalError()
    return handler.renew(json.loads(payload))


if __name__=='__main__':
    try:print(json.dumps(main()))
    except Exception as error:
        code=getattr(error,'code','PNA_RENEW_STATE')
        if code not in ERRORS:code='PNA_RENEW_STATE'
        print(json.dumps({'code':code,'message':ERRORS[code][1]}));raise SystemExit(1)
