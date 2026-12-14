#!/usr/bin/python3
"""Finite root-owned first setup. Never receives keys, paths or executable names from HTTP."""
import argparse
from contextlib import contextmanager,closing
try:
    import fcntl
except ImportError:
    fcntl=None
import hashlib
import http.client
import importlib.util
import io
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import socket
import sqlite3
import ssl
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import urllib.error
import uuid

ROOT=Path('/opt/md-next')
LIB=Path('/usr/local/lib/md-next')
STATE=Path('/var/lib/md-next/private-setup')
ACCESS=Path('/var/lib/md-next-private-access')
RELAY=Path('/etc/md-next-private-relay')
BINARY=LIB/'private-network/frps'
UNITS=Path('/etc/systemd/system')
DB=Path('/var/lib/md-next/data/md_next.db')
NAMES=('md-next-private-gateway','md-next-private-control','md-next-private-relay','md-next-private-network')
USERS=('md-private-control','md-private-frp','md-private-relay')
GROUPS=('md-private-data','md-private-server')
INPUT_CHAIN='MDNEXT_PNET_IN'
OUTPUT_CHAIN='MDNEXT_PNET_OUT'
# Official release digests, pinned with version as in build-private-agent.py.
# Installing a node must not depend on anonymous GitHub API quotas.
FRP_SHA256={
    'amd64':'daf719b32ca2778770bb92955e231a07414d754378b9af328aa2642862479804',
    'arm64':'02180b857480302fd934e9ddbd50fe2f73229f99062f88756abc6de9df5e95cf',
}


def schema():
    source=Path(__file__).with_name('private-network-schema.py')
    if not source.exists():source=Path(__file__).resolve().parents[1]/'backend/app/services/private_access/setup.py'
    spec=importlib.util.spec_from_file_location('private_network_schema',source)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


contract=schema()
Error=contract.SetupError


def run(*args,check=True,timeout=45):
    result=subprocess.run(list(map(str,args)),capture_output=True,text=True,timeout=timeout,
        env={'PATH':'/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin','LC_ALL':'C'})
    if check and result.returncode:raise Error('PNA_SERVICES')
    return result


def private_state():
    if any(p.is_symlink() for p in (STATE,*STATE.parents)):raise Error('PNA_OCCUPIED')
    STATE.mkdir(parents=True,mode=0o700,exist_ok=True)
    info=STATE.stat()
    if info.st_uid!=0 or info.st_mode&0o077:raise Error('PNA_OCCUPIED')


def write(path,value,mode=0o600,uid=0,gid=0):
    if any(p.is_symlink() for p in (path,*path.parents)):raise Error('PNA_OCCUPIED')
    data=value if isinstance(value,bytes) else json.dumps(value,ensure_ascii=False).encode()
    fd,temporary=tempfile.mkstemp(prefix='.private-',dir=path.parent)
    try:
        view=memoryview(data)
        while view:view=view[os.write(fd,view):]
        os.fchmod(fd,mode)
        if os.name=='posix':os.fchown(fd,uid,gid)
        os.fsync(fd)
        os.replace(temporary,path)
        directory=os.open(path.parent,os.O_RDONLY|getattr(os,'O_DIRECTORY',0))
        try:os.fsync(directory)
        finally:os.close(directory)
    finally:os.close(fd);Path(temporary).unlink(missing_ok=True)


def read(path):
    if path.is_symlink():raise Error('PNA_OCCUPIED')
    return json.loads(path.read_text('utf-8'))


@contextmanager
def locked(path,*,blocking=False):
    fd=os.open(path,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
    try:
        info=os.fstat(fd)
        # Install/update may have created the shared, empty lock with mode 0644.
        # It is not a private state file. Keep its inode so other maintenance
        # operations still synchronize on exactly the same flock.
        shared=path==STATE.parent/'maintenance.lock'
        forbidden=0o022 if shared else 0o077
        if not stat.S_ISREG(info.st_mode) or info.st_uid!=0 or info.st_mode&forbidden:raise Error('PNA_OCCUPIED')
        try:fcntl.flock(fd,fcntl.LOCK_EX|(0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError:raise Error('PNA_BUSY') from None
        if shared:os.fchmod(fd,0o600)
        yield
    finally:os.close(fd)


def unit_name(manifest):return 'md-next-private-setup-'+manifest['id']+'.service'


def status():
    private_state()
    if not (STATE/'manifest.json').exists():
        return {'phase':'configured' if (ACCESS/'access.json').exists() else 'idle','configured':(ACCESS/'access.json').exists(),
            'message':'Существующая приватная сеть сохранена.' if (ACCESS/'access.json').exists() else 'Подготовьте сервер и получите конфиг для своего NAS.'}
    manifest=read(STATE/'manifest.json')
    try:data=read(STATE/'job.json')
    except (FileNotFoundError,ValueError):data={'phase':'error','error_code':'PNA_INTERRUPTED','message':contract.MESSAGES['PNA_INTERRUPTED']}
    data={key:data[key] for key in ('phase','stage','message','error_code','updated_at') if key in data}
    data['configured']=bool(manifest.get('ready') and (ACCESS/'access.json').is_file() and (ACCESS/'management.json').is_file())
    data['parameters']=contract.validate(manifest['parameters'])
    if data['configured']:data.update(phase='ready',stage='ready',message=contract.STAGES['ready'])
    elif data.get('phase')=='working':
        active=run('systemctl','is-active',unit_name(manifest),check=False,timeout=5)
        if active.stdout.strip() not in ('active','activating','reloading','deactivating') and time.time()-data.get('updated_at',0)>60:
            data.update(phase='error',error_code='PNA_INTERRUPTED',message=contract.MESSAGES['PNA_INTERRUPTED'])
    return data


def stage(name):write(STATE/'job.json',{'phase':'working','stage':name,'message':contract.STAGES[name],'updated_at':time.time()})


def start(parameters):
    parameters=contract.validate(parameters);private_state()
    with locked(STATE/'control.lock'):
        if (STATE/'manifest.json').exists():
            manifest=read(STATE/'manifest.json')
            if manifest['parameters']!=parameters:raise Error('PNA_BINDING')
            if manifest.get('ready'):return status()
            active=run('systemctl','is-active',unit_name(manifest),check=False,timeout=5)
            if active.stdout.strip() in ('active','activating','reloading','deactivating'):raise Error('PNA_BUSY')
        else:
            if (ACCESS/'access.json').exists():raise Error('PNA_OCCUPIED')
            manifest={'id':uuid.uuid4().hex,'parameters':parameters,'ready':False,'units':{}}
            write(STATE/'manifest.json',manifest)
        stage('preflight')
        result=run('systemd-run','--quiet','--collect','--unit='+unit_name(manifest),
            '--property=RuntimeMaxSec=900','--property=KillMode=control-group',
            ROOT/'backend/venv/bin/python','-I',LIB/'private-network-setup.py','worker',check=False,timeout=15)
        if result.returncode:
            write(STATE/'job.json',{'phase':'error','stage':'preflight','message':contract.MESSAGES['PNA_INTERNAL'],'error_code':'PNA_INTERNAL'})
            raise Error('PNA_INTERNAL')
        return status()


def owns(path,identity):
    marker=path/'.md-next-private-owner'
    return not path.is_symlink() and marker.is_file() and not marker.is_symlink() and marker.stat().st_uid==0 and marker.read_text()==identity


def claim(path,identity):
    if path.exists():
        if not owns(path,identity):raise Error('PNA_OCCUPIED')
        return
    if any(p.is_symlink() for p in path.parents):raise Error('PNA_OCCUPIED')
    path.mkdir(mode=0o700)
    write(path/'.md-next-private-owner',identity.encode())


def feature_enabled():
    try:
        with closing(sqlite3.connect(DB.as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
            row=db.execute("SELECT value FROM settings WHERE key='private_networks.enabled'").fetchone()
        return bool(row and row[0]=='true')
    except sqlite3.Error:raise Error('PNA_DISABLED') from None


def available_ports():
    for port in (contract.CONTROL_PORT,contract.RELAY_PORT,contract.GATEWAY_PORT,*contract.RESOURCE_PORTS):
        try:
            with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as candidate:
                # Match the servers: closed connections in TIME_WAIT are not
                # live listeners and must not block an immediate reinstall.
                candidate.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
                candidate.bind(('0.0.0.0',port))
        except OSError:raise Error('PNA_PORTS') from None


def get(url,limit=128*1024*1024):
    request=urllib.request.Request(url,headers={'User-Agent':'MDNext-private-setup'})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request,timeout=30) as response:
                data=response.read(limit+1)
            break
        except (urllib.error.URLError,TimeoutError,OSError) as error:
            if isinstance(error,urllib.error.HTTPError) and error.code not in (429,500,502,503,504):raise
            if attempt==2:raise
            time.sleep(1+attempt)
    if len(data)>limit:raise Error('PNA_DOWNLOAD')
    return data


def install_frp(manifest):
    BINARY.parent.chmod(0o755)
    if manifest.get('frps_sha256'):
        if BINARY.is_symlink() or not BINARY.is_file() or hashlib.sha256(BINARY.read_bytes()).hexdigest()!=manifest['frps_sha256']:raise Error('PNA_OCCUPIED')
        return
    try:
        arch={'x86_64':'amd64','aarch64':'arm64','arm64':'arm64'}[platform.machine().lower()]
        name='frp_0.72.0_linux_'+arch+'.tar.gz'
        url='https://github.com/fatedier/frp/releases/download/v0.72.0/'+name
        blob=get(url)
        if hashlib.sha256(blob).hexdigest()!=FRP_SHA256[arch]:raise ValueError()
        with tarfile.open(fileobj=io.BytesIO(blob),mode='r:gz') as archive:
            member=archive.getmember('frp_0.72.0_linux_'+arch+'/frps')
            if not member.isfile() or member.size>128*1024*1024:raise ValueError()
            binary=archive.extractfile(member).read()
        if not binary.startswith(b'\x7fELF'):raise ValueError()
        write(BINARY,binary,0o755)
        write(STATE/'frp.tar.gz',blob)
        manifest['frps_sha256']=hashlib.sha256(binary).hexdigest()
        write(STATE/'manifest.json',manifest)
    except Error:raise
    except Exception:raise Error('PNA_DOWNLOAD') from None
    if run(BINARY,'--version').stdout.strip()!='0.72.0':raise Error('PNA_DOWNLOAD')


def accounts(manifest):
    import pwd,grp
    if not manifest.get('accounts_claimed'):
        for name in USERS:
            try:pwd.getpwnam(name)
            except KeyError:continue
            raise Error('PNA_OCCUPIED')
        for name in GROUPS:
            try:grp.getgrnam(name)
            except KeyError:continue
            raise Error('PNA_OCCUPIED')
        manifest['accounts_claimed']=True;write(STATE/'manifest.json',manifest)
    for name in GROUPS:
        try:grp.getgrnam(name)
        except KeyError:run('groupadd','--system',name)
    for name in USERS:
        try:account=pwd.getpwnam(name)
        except KeyError:
            run('useradd','--system','--gid','md-private-server' if name=='md-private-frp' else 'md-private-data',
                '--home-dir','/nonexistent','--shell','/usr/sbin/nologin',name)
            account=pwd.getpwnam(name)
        if account.pw_uid==0 or account.pw_shell!='/usr/sbin/nologin' or account.pw_dir!='/nonexistent':raise Error('PNA_OCCUPIED')
    return {name:pwd.getpwnam(name).pw_uid for name in USERS},grp.getgrnam('md-private-data').gr_gid,grp.getgrnam('md-private-server').gr_gid,pwd.getpwnam('md-next').pw_uid


def material(manifest,primary):
    folder=STATE/'bundle'
    if folder.exists():
        if not manifest.get('credentials_started'):raise Error('PNA_OCCUPIED')
        if not (folder/'server/control.json').is_file() or not (folder/'agent/agent.json').is_file():raise Error('PNA_OCCUPIED')
        return folder
    from app.services.private_access.bootstrap import prepare
    parameters=manifest['parameters']
    manifest['credentials_started']=True;write(STATE/'manifest.json',manifest)
    pending=STATE/'bundle-pending'
    if pending.exists():
        if pending.is_symlink():raise Error('PNA_OCCUPIED')
        shutil.rmtree(pending)
    prepare(pending,primary_url=primary,retain_issuer=True,targets=[{'domain':'device-1.private.invalid','address':parameters['local_address'],
        'port':parameters['local_port'],'protocol':parameters['scheme']}])
    with closing(sqlite3.connect(pending/'server/registry.db')) as database:
        database.execute('UPDATE agents SET name=?',(parameters['name'],));database.commit()
    pending.rename(folder)
    return folder


def unit_files():
    network='''[Unit]
Description=MD-Next private network isolation
After=network-online.target
Before=md-next-private-relay.service md-next-private-control.service md-next-private-gateway.service
[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/bin/python3 {lib}/private-network-setup.py firewall
ExecStop=/usr/bin/python3 {lib}/private-network-setup.py firewall-remove
UMask=0077
[Install]
WantedBy=multi-user.target
'''.format(lib=LIB)
    result={'md-next-private-network':network}
    for name,user,group,command,writable in (
        ('md-next-private-relay','md-private-frp','md-private-server',str(BINARY)+' -c '+str(RELAY/'frps.json'),''),
        ('md-next-private-control','md-private-control','md-private-server',
         str(ROOT/'backend/venv/bin/python')+' -I -c "import sys;sys.path.insert(0,\''+str(ROOT/'backend')+'\');from app.services.private_access.control import main;main()" --config '+str(RELAY/'control.json'),str(ACCESS/'registry')),
        ('md-next-private-gateway','md-private-relay','md-private-data',
         str(ROOT/'backend/venv/bin/python')+' -I -c "import sys;sys.path.insert(0,\''+str(ROOT/'backend')+'\');from app.services.private_access.gateway import main;main()" --config '+str(ACCESS/'access.json'),'')):
        result[name]='''[Unit]
Description=MD-Next private network component
Wants=network-online.target
Requires=md-next-private-network.service
After=network-online.target md-next-private-network.service
[Service]
User={user}
Group={group}
SupplementaryGroups={supplementary}
WorkingDirectory={backend}
ExecStart={command}
Restart=on-failure
RestartSec=3
TimeoutStopSec=15
UMask=0027
Environment=PYTHONDONTWRITEBYTECODE=1
NoNewPrivileges=true
PrivateTmp=true
ProtectHome=true
ProtectSystem=strict
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX
CapabilityBoundingSet=
{writable}
[Install]
WantedBy=multi-user.target
'''.format(user=user,group=group,supplementary='md-private-data' if user=='md-private-control' else '',backend=ROOT/'backend',command=command,writable='ReadWritePaths='+writable if writable else '')
    return result


def expected_rules(uid):
    return {INPUT_CHAIN:[['-p','tcp','--dport',str(port),'-j','ACCEPT'] for port in (contract.CONTROL_PORT,contract.RELAY_PORT)],
        OUTPUT_CHAIN:[['-d','127.0.0.1/32','-p','tcp','--dport','18000:18063','-m','owner','!','--uid-owner',str(uid),'-j','DROP']]}


def normalized(tokens):
    result=[];i=0
    while i<len(tokens):
        if tokens[i:i+2]==['-m','tcp']:i+=2;continue
        result.append(tokens[i]);i+=1
    return result


def chain_rules(chain):
    result=run('/usr/sbin/iptables','-w','5','-S',chain,check=False)
    if result.returncode:
        # A foreign/incompatible chain must never be treated as absent.
        # iptables-nft 1.8.9 also calls a *missing* chain "incompatible".
        # Confirm absence independently; never infer it from that error alone.
        if 'is incompatible' in result.stderr:
            native=run('/usr/sbin/nft','-j','list','ruleset',check=False)
            try:
                if native.returncode:raise ValueError()
                objects=json.loads(native.stdout)['nftables']
                if not isinstance(objects,list):raise ValueError()
                for item in objects:
                    if not isinstance(item,dict):raise ValueError()
                    if 'chain' not in item:continue
                    value=item['chain']
                    if not isinstance(value,dict) or not all(isinstance(value.get(key),str) for key in ('family','table','name')):raise ValueError()
                    if value['family']=='ip' and value['table']=='filter' and value['name']==chain:raise ValueError()
                return None
            except (ValueError,TypeError,KeyError):raise Error('PNA_FIREWALL') from None
        if any(text in result.stderr for text in ('No chain/target/match','does not exist','No such file or directory')):return None
        raise Error('PNA_FIREWALL')
    lines=[shlex.split(line) for line in result.stdout.splitlines() if line.strip()]
    if not lines or lines[0]!=['-N',chain] or any(line[:2]!=['-A',chain] for line in lines[1:]):raise Error('PNA_FIREWALL')
    return [normalized(line[2:]) for line in lines[1:]]


def firewall(*,remove=False):
    import pwd
    private_state();manifest=read(STATE/'manifest.json')
    with locked(STATE/'firewall.lock',blocking=True):
        rules=expected_rules(pwd.getpwnam('md-private-relay').pw_uid)
        marker=STATE/'firewall-owned.json'
        owned=marker.exists() and read(marker).get('id')==manifest['id']
        current={chain:chain_rules(chain) for chain in rules}
        if not owned:
            if remove:return
            if any(value is not None for value in current.values()):raise Error('PNA_FIREWALL')
            write(marker,{'id':manifest['id']})
        for chain,values in current.items():
            if values is not None and any(rule not in [normalized(r) for r in rules[chain]] for rule in values):raise Error('PNA_FIREWALL')
        for chain,parent in ((OUTPUT_CHAIN,'OUTPUT'),(INPUT_CHAIN,'INPUT')):
            if remove:
                while run('/usr/sbin/iptables','-w','5','-C',parent,'-j',chain,check=False).returncode==0:
                    run('/usr/sbin/iptables','-w','5','-D',parent,'-j',chain)
                if current[chain] is not None:
                    run('/usr/sbin/iptables','-w','5','-F',chain);run('/usr/sbin/iptables','-w','5','-X',chain)
            else:
                if current[chain] is None:run('/usr/sbin/iptables','-w','5','-N',chain)
                for rule in rules[chain]:
                    if run('/usr/sbin/iptables','-w','5','-C',chain,*rule,check=False).returncode:run('/usr/sbin/iptables','-w','5','-A',chain,*rule)
                if run('/usr/sbin/iptables','-w','5','-C',parent,'-j',chain,check=False).returncode:run('/usr/sbin/iptables','-w','5','-I',parent,'1','-j',chain)


def stop_owned(manifest,*,disable=False):
    for name in NAMES:
        path=UNITS/(name+'.service')
        if name not in manifest.get('units',{}) or not path.exists():continue
        if path.is_symlink() or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=manifest['units'][name]:raise Error('PNA_OCCUPIED')
        run('systemctl','disable','--now',name,check=False) if disable else run('systemctl','stop',name,check=False)


def prepare_services(manifest,folder,primary):
    if shutil.which('setfacl') is None:
        result=run('apt-get','-o','DPkg::Lock::Timeout=90','install','-y','--no-install-recommends','acl',check=False,timeout=180)
        if result.returncode or shutil.which('setfacl') is None:raise Error('PNA_PERMISSIONS')
    users,data_gid,server_gid,api_uid=accounts(manifest)
    os.chown(RELAY,0,server_gid);RELAY.chmod(0o750)
    os.chown(ACCESS,0,data_gid);ACCESS.chmod(0o3750)
    run('setfacl','-m','u:'+str(api_uid)+':rwx,g::rx,m::rwx',ACCESS)
    registry=ACCESS/'registry'
    if not registry.exists():registry.mkdir(mode=0o750)
    if registry.is_symlink():raise Error('PNA_OCCUPIED')
    os.chown(registry,users['md-private-control'],data_gid);registry.chmod(0o750)
    run('setfacl','-m','u:'+str(api_uid)+':rx,d:u:'+str(api_uid)+':rx',registry)
    for user in ('md-private-control','md-private-relay'):
        uid=users[user]
        run('setfacl','-m','u:'+str(uid)+':rx,d:u:'+str(uid)+':rx',DB.parent)
        for suffix in ('','-wal','-shm'):
            path=Path(str(DB)+suffix)
            if path.exists():run('setfacl','-m','u:'+str(uid)+':r',path)
    agent=contract.agent_bundle(folder)
    registry_db=registry/'agents.db'
    if not registry_db.exists():write(registry_db,(folder/'server/registry.db').read_bytes(),0o640,users['md-private-control'],data_gid)
    # Preserve enrolled identity, credentials and heartbeat state across retries.
    with closing(sqlite3.connect(registry_db.as_uri()+'?mode=ro',uri=True)) as db:
        row=db.execute('SELECT id FROM agents').fetchall()
        if row!=[(agent['config']['agent_id'],)]:raise Error('PNA_OCCUPIED')
    relay=read(folder/'server/frps.json')
    relay['allowPorts']=[{'single':port} for port in contract.RESOURCE_PORTS];relay['maxPortsPerClient']=len(contract.RESOURCE_PORTS)
    for key in ('certFile','keyFile','trustedCaFile'):
        relay['transport']['tls'][key]=str(RELAY/Path(relay['transport']['tls'][key]).name)
    control=read(folder/'server/control.json')
    control.update(registry=str(registry_db),certificate=str(RELAY/'server.pem'),private_key=str(RELAY/'server.key'),agent_ca=str(RELAY/'ca.pem'),resource_policy=str(ACCESS/'access.json'))
    for name in ('server.pem','server.key','ca.pem'):write(RELAY/name,(folder/'server'/name).read_bytes(),0o640,0,server_gid)
    write(RELAY/'frps.json',relay,0o640,0,server_gid);write(RELAY/'control.json',control,0o640,0,server_gid)
    policy=contract.policies(manifest['parameters'],agent,database=DB,registry=registry_db)
    if (ACCESS/'access.json').exists():
        previous=read(ACCESS/'access.json')
        if previous.get('agent_id')!=agent['config']['agent_id'] or previous.get('principals'):raise Error('PNA_OCCUPIED')
    write(ACCESS/'access.json',policy,0o640,api_uid,data_gid)
    for name,value in unit_files().items():
        path=UNITS/(name+'.service')
        if path.exists() and (name not in manifest['units'] or hashlib.sha256(path.read_bytes()).hexdigest()!=manifest['units'][name]):raise Error('PNA_OCCUPIED')
        manifest['units'][name]=hashlib.sha256(value.encode()).hexdigest();write(STATE/'manifest.json',manifest)
        write(path,value.encode(),0o644)
    return agent,api_uid,data_gid


def repair_permissions():
    """Reapply narrow ACLs after an update resets database modes; no service restart."""
    if not (STATE/'manifest.json').exists():return
    private_state();manifest=read(STATE/'manifest.json')
    if not manifest.get('ready'):return
    import pwd
    for name in ('md-private-control','md-private-relay'):
        uid=pwd.getpwnam(name).pw_uid
        run('setfacl','-m','u:'+str(uid)+':rx,d:u:'+str(uid)+':rx',DB.parent)
        for suffix in ('','-wal','-shm'):
            path=Path(str(DB)+suffix)
            if path.exists():run('setfacl','-m','u:'+str(uid)+':r',path)


def verify_services(folder,primary):
    # Check the live registry without faking a NAS heartbeat/online status.
    from urllib.parse import urlsplit
    context=ssl.create_default_context(cafile=str(folder/'agent/ca.pem'))
    context.load_cert_chain(folder/'agent/agent.pem',folder/'agent/agent.key')
    deadline=time.monotonic()+30
    while time.monotonic()<deadline:
        try:
            if any(run('systemctl','is-active','--quiet',name,check=False).returncode for name in NAMES):raise OSError()
            with socket.create_connection(('127.0.0.1',contract.CONTROL_PORT),timeout=4) as connection:
                with context.wrap_socket(connection,server_hostname=urlsplit(primary).hostname) as secured:
                    secured.sendall(b'GET /health HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n')
                    response=http.client.HTTPResponse(secured);response.begin()
                    if response.status==200 and json.loads(response.read(1024)).get('status')=='ready':return
        except (OSError,http.client.HTTPException,ValueError,AttributeError):pass
        time.sleep(0.5)
    raise Error('PNA_SERVICES')


def refresh_services():
    """Reload only active, root-enrolled Python consumers after code updates."""
    state=STATE;manifest_path=state/'manifest.json'
    if not manifest_path.exists():
        state=STATE.with_name('private-legacy');manifest_path=state/'manifest.json'
        if not manifest_path.exists():return []
    if state.is_symlink() or state.stat().st_uid!=0 or state.stat().st_mode&0o077:raise Error('PNA_OCCUPIED')
    manifest=read(manifest_path)
    if not manifest.get('ready') and manifest.get('legacy_version')!=1:return []
    if (ROOT/'backend/.env').is_file() and 'MDNEXT_MIGRATION_STAGING=1' in (ROOT/'backend/.env').read_text().splitlines():return []
    active=[]
    for name in ('md-next-private-control','md-next-private-gateway'):
        expected=manifest.get('units',{}).get(name)
        if not expected:continue
        path=UNITS/(name+'.service')
        if path.is_symlink() or not path.is_file() or path.stat().st_uid!=0 or path.stat().st_mode&0o022 or hashlib.sha256(path.read_bytes()).hexdigest()!=expected:raise Error('PNA_OCCUPIED')
        if run('systemctl','is-active','--quiet',name,check=False).returncode==0:active.append(name)
    if active and run('systemctl','try-restart',*active,check=False,timeout=45).returncode:raise Error('PNA_SERVICES')
    return active


def worker():
    private_state();manifest=read(STATE/'manifest.json')
    try:
        with locked(STATE.parent/'maintenance.lock'):
            try:
                stage('preflight')
                from dotenv import dotenv_values
                environment=dotenv_values(ROOT/'backend/.env',interpolate=False)
                if environment.get('MDNEXT_MIGRATION_STAGING')=='1' or not feature_enabled():raise Error('PNA_DISABLED')
                primary=contract.primary_url(environment.get('PANEL_PUBLIC_URL',''))
                secret=environment.get('JWT_SECRET_KEY')
                if not secret:raise Error('PNA_DOMAIN')
                binding=hashlib.sha256((primary+'\0'+secret).encode()).hexdigest()
                if manifest.get('binding') and manifest['binding']!=binding:raise Error('PNA_BINDING')
                manifest['binding']=binding;write(STATE/'manifest.json',manifest)
                if manifest.get('ready'):return
                stop_owned(manifest)
                for path in (ACCESS,RELAY,BINARY.parent):claim(path,manifest['id'])
                for name in NAMES:
                    if (UNITS/(name+'.service')).exists() and name not in manifest['units']:raise Error('PNA_OCCUPIED')
                available_ports()
                stage('download');install_frp(manifest)
                stage('credentials');folder=material(manifest,primary)
                stage('permissions');agent,api_uid,data_gid=prepare_services(manifest,folder,primary)
                stage('services')
                if not feature_enabled():raise Error('PNA_DISABLED')
                run('systemctl','daemon-reload')
                if run('systemctl','start','md-next-private-network',check=False).returncode:raise Error('PNA_FIREWALL')
                for name in reversed(NAMES[:-1]):run('systemctl','start',name)
                verify_services(folder,primary)
                from cryptography import x509
                from app.services.crypto import encrypt_secret
                certificate=x509.load_pem_x509_certificate((folder/'agent/agent.pem').read_bytes())
                metadata={'managed_setup':1,'device_management':1,'ui_url':'http://'+manifest['parameters']['agent_address']+':18080',
                    'renewal_enabled':bool((folder/'server/ca.key').exists()),
                    'expires_at':certificate.not_valid_after_utc.isoformat(),
                    'bundle_encrypted':encrypt_secret(json.dumps(agent),installation_secret=secret)}
                if not feature_enabled():raise Error('PNA_DISABLED')
                run('systemctl','enable',*NAMES)
                write(ACCESS/'management.json',metadata,0o640,api_uid,data_gid)
                manifest['ready']=True;write(STATE/'manifest.json',manifest)
                write(STATE/'job.json',{'phase':'ready','stage':'ready','message':contract.STAGES['ready'],'updated_at':time.time()})
            except Exception:
                if not manifest.get('ready'):
                    stop_owned(manifest,disable=True)
                raise
    except Exception as error:
        code=getattr(error,'code','PNA_INTERNAL')
        if code not in contract.MESSAGES:code='PNA_INTERNAL'
        previous=read(STATE/'job.json') if (STATE/'job.json').exists() else {}
        write(STATE/'job.json',{'phase':'error','stage':previous.get('stage','preflight'),'error_code':code,'message':contract.MESSAGES[code],'updated_at':time.time()})
        return 1
    return 0



def remove_agent():
    """Owner-requested reset; fixed private-network paths only, no NAS commands."""
    import pwd,grp
    parent=STATE.parent
    if parent.is_symlink() or parent.stat().st_uid!=0 or parent.stat().st_mode&0o022:raise Error('PNA_OCCUPIED')
    private_state()
    with locked(STATE/'control.lock'),locked(parent/'maintenance.lock'):
        legacy=STATE.with_name('private-legacy')
        if (STATE/'manifest.json').exists():
            private_state();manifest=read(STATE/'manifest.json');identity=manifest['id']
            if run('systemctl','is-active','--quiet',unit_name(manifest),check=False).returncode==0:raise Error('PNA_BUSY')
            for path in (ACCESS,RELAY,BINARY.parent):
                if path.exists() and not owns(path,identity):raise Error('PNA_OCCUPIED')
        elif (legacy/'manifest.json').exists():
            if legacy.is_symlink() or legacy.stat().st_uid!=0 or legacy.stat().st_mode&0o077:raise Error('PNA_OCCUPIED')
            manifest=read(legacy/'manifest.json')
            if manifest.get('legacy_version')!=1:raise Error('PNA_OCCUPIED')
        elif not ACCESS.exists():return {'ok':True}
        else:raise Error('PNA_OCCUPIED')
        # Refuse unknown replacements before stopping anything.
        units={}
        for name in NAMES:
            path=UNITS/(name+'.service')
            if not path.exists():continue
            if path.is_symlink() or path.stat().st_uid!=0 or path.stat().st_mode&0o022:raise Error('PNA_OCCUPIED')
            value=path.read_bytes();digest=hashlib.sha256(value).hexdigest()
            expected=manifest.get('units',{}).get(name)
            if digest!=expected:
                # The preview gateway predated root enrollment. Only its fixed
                # module invocation may be retired alongside an enrolled relay.
                if not (manifest.get('legacy_version')==1 and name=='md-next-private-gateway' and b'private_access.gateway' in value):raise Error('PNA_OCCUPIED')
            units[name]=path
        for name in USERS:
            try:account=pwd.getpwnam(name)
            except KeyError:continue
            if account.pw_uid==0 or account.pw_uid>=1000 or account.pw_shell not in ('/usr/sbin/nologin','/sbin/nologin'):raise Error('PNA_OCCUPIED')
        for name in (*GROUPS,*USERS):
            try:group=grp.getgrnam(name)
            except KeyError:continue
            if group.gr_gid==0 or any(member not in (*USERS,'md-next') for member in group.gr_mem):raise Error('PNA_OCCUPIED')
        paths=[ACCESS,RELAY,STATE,legacy,BINARY.parent]
        if manifest.get('legacy_version')==1:paths.append(Path('/opt/md-next-private-relay'))
        for path in paths:
            if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):raise Error('PNA_OCCUPIED')
        legacy_rules=None
        if manifest.get('legacy_version')==1:
            legacy_rules=chain_rules('MDNEXT_PRIV_ACCESS')
            if legacy_rules:
                try:uid=legacy_rules[0][10];assert uid.isdigit() and int(uid)>0
                except (IndexError,AssertionError):raise Error('PNA_FIREWALL') from None
                expected=[['-d','127.0.0.1/32','-p','tcp','--dport',str(port),'-m','owner','!','--uid-owner',uid,'-j','REJECT','--reject-with','icmp-port-unreachable'] for port in range(18000,18064)]
                if legacy_rules!=expected:raise Error('PNA_FIREWALL')
        if units:run('systemctl','disable','--now',*units)
        if (STATE/'firewall-owned.json').exists():firewall(remove=True)
        if legacy_rules is not None:
            for _ in range(64):
                if run('/usr/sbin/iptables','-w','5','-C','OUTPUT','-j','MDNEXT_PRIV_ACCESS',check=False).returncode:break
                run('/usr/sbin/iptables','-w','5','-D','OUTPUT','-j','MDNEXT_PRIV_ACCESS')
            run('/usr/sbin/iptables','-w','5','-F','MDNEXT_PRIV_ACCESS')
            run('/usr/sbin/iptables','-w','5','-X','MDNEXT_PRIV_ACCESS')
        for name in USERS:
            try:account=pwd.getpwnam(name)
            except KeyError:continue
            if run('pgrep','-u',str(account.pw_uid),check=False).returncode==0:raise Error('PNA_BUSY')
        # Retired credentials remain under a root-only directory for recovery;
        # they are unreachable by services and never reused by a new setup.
        retired=parent/('private-removed-'+uuid.uuid4().hex)
        retired.mkdir(mode=0o700);retired.chmod(0o700)
        for name,path in units.items():shutil.move(str(path),str(retired/(name+'.service')))
        for index,path in enumerate(paths):
            if path.exists():shutil.move(str(path),str(retired/(str(index)+'-'+path.name)))
        for name in USERS:
            try:pwd.getpwnam(name)
            except KeyError:continue
            run('userdel',name)
        for name in (*GROUPS,*USERS):
            try:grp.getgrnam(name)
            except KeyError:continue
            run('groupdel',name)
        run('systemctl','daemon-reload')
        return {'ok':True}


def uninstall():
    if not STATE.exists() or not (STATE/'manifest.json').exists():return
    private_state();manifest=read(STATE/'manifest.json')
    with locked(STATE.parent/'maintenance.lock'):
        stop_owned(manifest,disable=True)
        if (STATE/'firewall-owned.json').exists():firewall(remove=True)
        for name in manifest.get('units',{}):(UNITS/(name+'.service')).unlink(missing_ok=True)
        run('systemctl','daemon-reload')
        manifest['ready']=False;write(STATE/'manifest.json',manifest)
        write(STATE/'job.json',{'phase':'error','error_code':'PNA_OCCUPIED','message':contract.MESSAGES['PNA_OCCUPIED']})
        # Keys, encrypted recovery data and registry are deliberately retained.


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('action',choices=('worker','firewall','firewall-remove','uninstall','repair-permissions','refresh-services'))
    parser.add_argument('--maintenance-held',action='store_true',help='Root deployment already owns the maintenance lock')
    args=parser.parse_args()
    if fcntl is None or not hasattr(os,'geteuid') or os.geteuid()!=0:raise Error('PNA_PERMISSIONS')
    if args.action=='worker':
        sys.path.insert(0,str(ROOT/'backend'))
        return worker()
    if args.action=='refresh-services':
        if args.maintenance_held:refresh_services()
        else:
            with locked(STATE.parent/'maintenance.lock'):refresh_services()
    elif args.maintenance_held:raise Error('PNA_OCCUPIED')
    elif args.action=='repair-permissions':repair_permissions()
    elif args.action=='uninstall':uninstall()
    else:firewall(remove=args.action=='firewall-remove')
    return 0


if __name__=='__main__':
    try:raise SystemExit(main())
    except Exception as error:
        code=getattr(error,'code','PNA_INTERNAL')
        print(json.dumps({'code':code if code in contract.MESSAGES else 'PNA_INTERNAL','message':contract.MESSAGES.get(code,contract.MESSAGES['PNA_INTERNAL'])}))
        raise SystemExit(1)
