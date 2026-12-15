import asyncio,json,sqlite3,time,subprocess,tempfile,sys,os
from pathlib import Path
from types import SimpleNamespace
if __name__=='__main__' and '--isolated' not in sys.argv:
    raise SystemExit(subprocess.call(['unshare','--net','--',sys.executable,__file__,'--isolated']))
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from app.services.private_access.gateway import DatabasePolicy,Gateway
from app.services.private_access.identity import fingerprint
from app.services.private_access.integration import apply_private_access
import hashlib

async def main():
    with tempfile.TemporaryDirectory(prefix='private-awg-test-') as tmp:
        root=Path(tmp)
        db=sqlite3.connect(root/'panel.db')
        db.executescript("""CREATE TABLE clients(id INTEGER,name TEXT,is_active INTEGER,access_blocked INTEGER,created_at TEXT,expires_at TEXT,monthly_traffic_limit INTEGER,monthly_traffic_up INTEGER,monthly_traffic_down INTEGER,traffic_period_start TEXT);
        INSERT INTO clients VALUES(1,'test',1,0,NULL,NULL,0,0,0,NULL);
        CREATE TABLE client_profiles(id INTEGER,client_id INTEGER,kind TEXT,is_enabled INTEGER,uuid TEXT,public_key TEXT,ip_address TEXT);
        INSERT INTO client_profiles VALUES(1,1,'awg',1,NULL,'test-key','10.8.0.2/32');
        CREATE TABLE settings(key TEXT,value TEXT); INSERT INTO settings VALUES('private_networks.enabled','true');""");db.commit()
        agents=sqlite3.connect(root/'agents.db');agents.execute('CREATE TABLE agents(id TEXT,revoked INTEGER,last_seen REAL)');agents.execute('INSERT INTO agents VALUES(?,?,?)',('test',0,time.time()));agents.commit();agents.close()
        async def echo(r,w):
            try:
                while data:=await r.read(4096):w.write(data);await w.drain()
            finally:w.close()
        target=await asyncio.start_server(echo,'127.0.0.1',25123)
        policy={'enabled':True,'database':str(root/'panel.db'),'agent_registry':str(root/'agents.db'),'agent_id':'test','gateway_port':25124,
            'principals':[{'kind':'awg','source_ip':'10.8.0.2','username':'test','email':'test','client_id':1,'profile_id':1,'outbound_password':'opaque','password_hash':hashlib.sha256(b'opaque').hexdigest(),'profile_fingerprint':fingerprint(SimpleNamespace(kind='awg',public_key='test-key',ip_address='10.8.0.2/32'))}],
            'resources':[{'id':1,'domain':'nas.private.example','virtual_ip':'198.18.255.1','public_port':5000,'relay_port':25123,'enabled':True,'client_ids':[1]}]}
        path=root/'policy.json';path.write_text(json.dumps(policy))
        gateway=Gateway(DatabasePolicy(path));listener=await asyncio.start_server(gateway.handle,'127.0.0.1',25124)
        cfg={'log':{'loglevel':'warning'},'inbounds':[{'tag':'awg-in','protocol':'tun','settings':{'name':'mdpnatest','mtu':1400}}],
            'outbounds':[{'tag':'block','protocol':'blackhole'}],'routing':{'rules':[]}}
        (root/'xray.json').write_text(json.dumps(apply_private_access(cfg,path)))
        proc=subprocess.Popen(['/usr/local/bin/xray','run','-c',str(root/'xray.json')],stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
        try:
            for _ in range(50):
                result=subprocess.run(['ip','link','show','mdpnatest'],capture_output=True)
                if result.returncode==0:break
                if proc.poll() is not None:raise RuntimeError(proc.stdout.read().decode())
                await asyncio.sleep(.1)
            for args in [('link','set','mdpnatest','up'),('addr','add','10.8.0.2/32','dev','lo'),('addr','add','10.8.0.3/32','dev','lo'),('route','add','198.18.255.0/24','dev','mdpnatest')]:subprocess.run(['ip',*args],check=True,capture_output=True)
            r,w=await asyncio.wait_for(asyncio.open_connection('198.18.255.1',5000,local_addr=('10.8.0.2',0)),4)
            w.write(b'private-awg-roundtrip');await w.drain()
            assert await asyncio.wait_for(r.readexactly(21),4)==b'private-awg-roundtrip'
            print('PASS: allowed AWG source -> Xray TUN -> authenticated gateway -> TCP target')
            denied=False
            try:
                r2,w2=await asyncio.wait_for(asyncio.open_connection('198.18.255.1',5000,local_addr=('10.8.0.3',0)),2)
                w2.write(b'denied');await w2.drain();denied=await asyncio.wait_for(r2.read(1),2)==b'';w2.close()
            except (OSError,asyncio.TimeoutError):denied=True
            assert denied;print('PASS: different AWG source denied')
            policy['resources'][0]['client_ids']=[];path.write_text(json.dumps(policy))
            assert await asyncio.wait_for(r.read(1),3)==b'';w.close()
            print('PASS: active connection closed after ACL revocation')
        finally:
            proc.terminate();proc.wait(timeout=5)
            listener.close();target.close();await listener.wait_closed();await target.wait_closed();db.close()
if __name__=='__main__':
    subprocess.run(['ip','link','set','lo','up'],check=True)
    asyncio.run(main())
