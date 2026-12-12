"""Full first setup only in a disposable GitHub runner; never a production server."""
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import sys
import tarfile
import threading
import time
import uuid

import pytest

pytestmark=pytest.mark.skipif(os.getenv('MDNEXT_RUN_PRIVATE_SETUP_TEST')!='1',reason='disposable systemd runner only')


def test_real_private_setup_retry_permissions_and_agent():
    assert os.geteuid()==0 and os.getenv('GITHUB_ACTIONS')=='true'
    from app.services.crypto import decrypt_secret
    repo=Path(__file__).resolve().parents[2]
    identity=uuid.uuid4().hex
    lab=Path('/var/lib/md-next-private-lab-'+identity)
    host='setup-'+identity+'.example.com'
    lab.mkdir(mode=0o755)
    root=lab/'app';lib=lab/'lib';state=lab/'state/private-setup';access=lab/'access';relay=lab/'relay'
    lib.mkdir();state.mkdir(parents=True,mode=0o700)
    # Real installations create the common lock before this module is used.
    maintenance=state.parent/'maintenance.lock';maintenance.touch();maintenance.chmod(0o644)
    maintenance_inode=maintenance.stat().st_ino
    data=lab/'data';data.mkdir(mode=0o770)
    units=Path('/etc/systemd/system')
    unrelated_chain='MDPN_TEST_'+identity[:12]
    unrelated_created=False
    worker=None;agent=None;target=None;hosts_line='127.0.0.1 '+host+' # '+identity+'\n'

    def command(*args,check=True):return subprocess.run(list(map(str,args)),capture_output=True,text=True,timeout=90,check=check)
    def wait(predicate,seconds=75):
        end=time.monotonic()+seconds
        while time.monotonic()<end:
            value=predicate()
            if value:return value
            time.sleep(0.5)
        raise AssertionError('Private setup test timed out')
    def exact(stream,count):
        value=b''
        while len(value)<count:
            chunk=stream.recv(count-len(value))
            if not chunk:raise AssertionError('Unexpected EOF')
            value+=chunk
        return value
    def readable(user,path):
        return command('runuser','-u',user,'--',sys.executable,'-c',
            'import os,sys; print("identity",os.getuid(),os.getgid()); f=open(sys.argv[1],"rb"); f.read(1); f.close()',path,check=False)

    try:
        command('/usr/sbin/iptables','-w','5','-N',unrelated_chain);unrelated_created=True
        if command('id','md-next',check=False).returncode:command('useradd','--system','--user-group','--home-dir','/nonexistent','--shell','/usr/sbin/nologin','md-next')
        import pwd
        api=pwd.getpwnam('md-next')
        os.chown(data,0,api.pw_gid);data.chmod(0o3770)
        database=data/'panel.db'
        with sqlite3.connect(database) as db:
            db.executescript('''CREATE TABLE settings(key TEXT,value TEXT);
                INSERT INTO settings VALUES('private_networks.enabled','true');
                CREATE TABLE clients(id INTEGER,name TEXT,is_active INTEGER,access_blocked INTEGER,
                created_at TEXT,expires_at TEXT,monthly_traffic_limit INTEGER,monthly_traffic_up INTEGER,
                monthly_traffic_down INTEGER,traffic_period_start TEXT);
                INSERT INTO clients VALUES(1,'lab',1,0,NULL,NULL,0,0,0,NULL);
                CREATE TABLE client_profiles(id INTEGER,client_id INTEGER,kind TEXT,is_enabled INTEGER,uuid TEXT);
                INSERT INTO client_profiles VALUES(1,1,'vless_reality_tcp',1,'lab-profile');''')
        os.chown(database,0,api.pw_gid);database.chmod(0o660)
        (root/'backend').mkdir(parents=True)
        shutil.copytree(repo/'backend/app',root/'backend/app',ignore=shutil.ignore_patterns('__pycache__'))
        (root/'backend/venv/bin').mkdir(parents=True);(root/'backend/venv/bin/python').symlink_to(sys.executable)
        env=root/'backend/.env';env.write_text('PANEL_PUBLIC_URL=https://'+host+'\nJWT_SECRET_KEY=disposable-lab-encryption-key\n')
        os.chown(env,0,api.pw_gid);env.chmod(0o640)
        shutil.copy2(repo/'backend/app/services/private_access/setup.py',lib/'private-network-schema.py')
        source=(repo/'scripts/private-network-setup.py').read_text()
        replacements={"ROOT=Path('/opt/md-next')":'ROOT=Path('+repr(str(root))+')',
            "LIB=Path('/usr/local/lib/md-next')":'LIB=Path('+repr(str(lib))+')',
            "STATE=Path('/var/lib/md-next/private-setup')":'STATE=Path('+repr(str(state))+')',
            "ACCESS=Path('/var/lib/md-next-private-access')":'ACCESS=Path('+repr(str(access))+')',
            "RELAY=Path('/etc/md-next-private-relay')":'RELAY=Path('+repr(str(relay))+')',
            "DB=Path('/var/lib/md-next/data/md_next.db')":'DB=Path('+repr(str(database))+')'}
        for before,after in replacements.items():
            assert source.count(before)==1;source=source.replace(before,after)
        # Exercise Debian 12's misleading missing-chain response against a real
        # nftables table. Only this disposable helper's diagnostic is adapted.
        probe="result=run('/usr/sbin/iptables','-w','5','-S',chain,check=False)"
        assert source.count(probe)==1
        source=source.replace(probe,probe+"\n    if result.returncode:result.stderr='is incompatible'")
        # Deliberately interrupt after generating credentials, before publishing config.
        source=source.replace("stage('permissions');agent,api_uid,data_gid=prepare_services(manifest,folder,primary)",
            "stage('permissions')\n                while (STATE/'pause-test').exists():time.sleep(0.2)\n                agent,api_uid,data_gid=prepare_services(manifest,folder,primary)")
        script=lib/'private-network-setup.py';script.write_text(source)
        spec=importlib.util.spec_from_file_location('disposable_private_setup',script)
        worker=importlib.util.module_from_spec(spec);spec.loader.exec_module(worker)
        command('unshare','--net','--',sys.executable,'-I','-c',
            'import importlib.util;s=importlib.util.spec_from_file_location("empty_probe",'+repr(str(script))+');m=importlib.util.module_from_spec(s);s.loader.exec_module(m);assert m.chain_rules("MDNEXT_PNET_PROBE") is None')
        with open('/etc/hosts','a') as stream:stream.write(hosts_line)
        command('ip','address','add','10.250.0.1/32','dev','lo')
        target=socket.socket();target.bind(('10.250.0.1',0));target.listen();target.settimeout(1)
        def echo():
            while target.fileno()!=-1:
                try:connection,_=target.accept()
                except (socket.timeout,OSError):continue
                def copy(stream):
                    with stream:
                        while True:
                            block=stream.recv(4096)
                            if not block:break
                            stream.sendall(block)
                threading.Thread(target=copy,args=(connection,),daemon=True).start()
        threading.Thread(target=echo,daemon=True).start()
        parameters={'name':'Lab','agent_address':'192.168.1.102','resource_name':'Echo','local_address':'10.250.0.1','local_port':target.getsockname()[1],'scheme':'http'}
        (state/'pause-test').touch()
        worker.start(parameters)
        def credentials_ready():
            progress=worker.status()
            assert progress.get('phase')!='error',progress
            return progress.get('stage')=='permissions'
        # Two verified HTTPS downloads can each legitimately take up to 60s.
        # The test deadline must exceed the installer's own network deadlines.
        wait(credentials_ready,seconds=180)
        assert maintenance.stat().st_ino==maintenance_inode
        assert maintenance.stat().st_mode&0o777==0o600
        manifest=worker.read(state/'manifest.json')
        key_hash=hashlib.sha256((state/'bundle/agent/agent.key').read_bytes()).hexdigest()
        command('systemctl','stop',worker.unit_name(manifest))
        job=worker.read(state/'job.json');job['updated_at']=time.time()-120;worker.write(state/'job.json',job)
        assert worker.status()['error_code']=='PNA_INTERRUPTED'
        (state/'pause-test').unlink();worker.start(parameters)
        result=wait(lambda:(s if s['phase'] in ('ready','error') else None) if (s:=worker.status()) else None)
        assert result['phase']=='ready',result
        assert hashlib.sha256((state/'bundle/agent/agent.key').read_bytes()).hexdigest()==key_hash
        assert worker.start(parameters)['phase']=='ready'
        with pytest.raises(worker.Error):worker.start(parameters|{'name':'Changed'})
        policy=worker.read(access/'access.json');metadata=worker.read(access/'management.json')
        bundle=json.loads(decrypt_secret(metadata['bundle_encrypted'],installation_secret='disposable-lab-encryption-key'))
        assert bundle['format']==1 and not policy['principals'] and not policy['resources'][0]['client_ids']
        registry=access/'registry/agents.db'
        with sqlite3.connect(registry) as db:assert db.execute('SELECT last_seen FROM agents').fetchone()[0] is None
        for user in ('md-private-control','md-private-relay'):
            probe=readable(user,database)
            assert probe.returncode==0,probe.stdout+probe.stderr+command('getfacl','-p',lab,data,database).stdout+command('namei','-l',database).stdout
            probe=command('runuser','-u',user,'--',sys.executable,'-c',
                'import sys\ntry: f=open(sys.argv[1],"r+b")\nexcept PermissionError: print("denied"); sys.exit(0)\nf.close(); sys.exit(1)',database,check=False)
            assert probe.returncode==0 and probe.stdout.strip()=='denied'
            assert readable(user,env).returncode!=0
        assert readable('md-private-frp',access/'access.json').returncode!=0
        # Atomic API policy updates must retain the gateway-readable group.
        command('runuser','-u','md-next','--',sys.executable,'-c',
            'import os,pathlib;p=pathlib.Path('+repr(str(access))+');f=p/".api-test";f.write_text((p/"access.json").read_text());f.chmod(0o640);os.replace(f,p/"access.json")')
        assert readable('md-private-relay',access/'access.json').returncode==0
        # Use the same FRP archive verified by the setup worker.
        with tarfile.open(fileobj=io.BytesIO((state/'frp.tar.gz').read_bytes()),mode='r:gz') as archive:
            member=next(m for m in archive.getmembers() if m.name.endswith('/frpc'))
            frpc=lab/'frpc';frpc.write_bytes(archive.extractfile(member).read());frpc.chmod(0o755)
        config=bundle['config']
        for field,file in (('ca_file','ca.pem'),('cert_file','agent.pem'),('key_file','agent.key')):config[field]=str(state/'bundle/agent'/file)
        config['frpc']=str(frpc);config_file=lab/'agent.json';worker.write(config_file,config)
        agent=subprocess.Popen([os.environ['MDNEXT_TEST_PRIVATE_AGENT'],'-config',str(config_file)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        def connected():
            with sqlite3.connect(registry) as db:return db.execute('SELECT last_seen FROM agents').fetchone()[0]
        wait(connected)
        def listening():
            r=command('ss','-ltn','sport = :18000');return ':18000' in r.stdout
        wait(listening)
        # Root cannot bypass the ACL gateway via a raw relay port.
        with socket.socket() as blocked:
            blocked.settimeout(0.4)
            with pytest.raises(OSError):blocked.connect(('127.0.0.1',18000))
        policy['revision']+=1;policy['resources'][0]['client_ids']=[1]
        policy['principals']=[{'client_id':1,'profile_id':1,'username':'lab','password_hash':hashlib.sha256(b'lab-secret').hexdigest(),
            'profile_fingerprint':hashlib.sha256(b'lab-profile').hexdigest()}]
        worker.write(access/'access.json',policy,0o640,api.pw_uid,policy_gid:=(access/'access.json').stat().st_gid)
        with socket.create_connection(('127.0.0.1',17600),timeout=4) as connection:
            connection.sendall(b'\x05\x01\x02');assert exact(connection,2)==b'\x05\x02'
            connection.sendall(b'\x01\x03lab\x0alab-secret');assert exact(connection,2)==b'\x01\x00'
            connection.sendall(b'\x05\x01\x00\x01'+socket.inet_aton('198.18.255.1')+parameters['local_port'].to_bytes(2,'big'))
            assert exact(connection,10)[1]==0
            connection.sendall(b'roundtrip');assert exact(connection,9)==b'roundtrip'
            with sqlite3.connect(database) as db:db.execute("UPDATE settings SET value='false'");db.commit()
            assert connection.recv(1)==b''
        with sqlite3.connect(database) as db:db.execute("UPDATE settings SET value='true'");db.commit()
        command('systemctl','stop',*worker.NAMES)
        command('systemctl','start','md-next-private-network')
        command('systemctl','start',*reversed(worker.NAMES[:-1]))
        worker.verify_services(state/'bundle','https://'+host)
        assert hashlib.sha256((state/'bundle/agent/agent.key').read_bytes()).hexdigest()==key_hash
        for name in worker.NAMES:assert command('systemctl','is-enabled',name).stdout.strip()=='enabled'
    finally:
        if agent:agent.terminate();agent.wait(timeout=15)
        if target:target.close()
        if worker and (state/'manifest.json').exists():
            manifest=worker.read(state/'manifest.json')
            command('systemctl','stop',worker.unit_name(manifest),check=False)
            worker.uninstall()
            assert all(not (units/(name+'.service')).exists() for name in worker.NAMES)
            assert worker.chain_rules(worker.OUTPUT_CHAIN) is None
            assert worker.chain_rules(unrelated_chain)==[]
        if unrelated_created:command('/usr/sbin/iptables','-w','5','-X',unrelated_chain)
        command('ip','address','del','10.250.0.1/32','dev','lo',check=False)
        hosts=Path('/etc/hosts');hosts.write_text(hosts.read_text().replace(hosts_line,''))
        assert lab.parent==Path('/var/lib') and lab.name.startswith('md-next-private-lab-')
        shutil.rmtree(lab)
