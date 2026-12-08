"""Real Xray 26.10.31 + loopback gateway, using mock resources only."""
import asyncio,json,os,socket,subprocess,sys,tempfile,uuid
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3];sys.path.insert(0,str(ROOT/'backend'))
from app.services.private_access.gateway import Gateway,Destination
from app.services.private_access.integration import apply_private_access
XRAY=Path(os.environ.get('MD_PNA_XRAY',str(ROOT/'.country-tools/private-tools/xray.exe')))
def free():
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));return sock.getsockname()[1]
async def connect(port,host,destport=5000):
    r,w=await asyncio.open_connection('127.0.0.1',port)
    w.write(b'\x05\x01\x00');await w.drain();assert await r.readexactly(2)==b'\x05\x00'
    encoded=host.encode();w.write(b'\x05\x01\x00\x03'+bytes([len(encoded)])+encoded+destport.to_bytes(2,'big'));await w.drain()
    head=await r.readexactly(4)
    assert head[1]==0
    await r.readexactly(4 if head[3]==1 else 16);await r.readexactly(2)
    return r,w
async def main():
    processes=[];logs=[];writers=[];enabled=True
    async def echo(r,w):
        try:
            while data:=await r.read(4096):w.write(data);await w.drain()
        finally:w.close()
    target=await asyncio.start_server(echo,'127.0.0.1',0);target_port=target.sockets[0].getsockname()[1]
    async def auth(user,password,host=None,port=None):
        if not enabled or user!='owner' or password!='opaque':return None
        if host is not None and (host not in ('198.18.255.1','nas.private.example') or port!=5000):return None
        return Destination(target_port,(1,1))
    gateway=await asyncio.start_server(Gateway(auth).handle,'127.0.0.1',0);gateway_port=gateway.sockets[0].getsockname()[1]
    server_port,anonymous_port=free(),free()
    identities=[str(uuid.uuid4()),str(uuid.uuid4())];emails=['owner@vpn','stranger@vpn']
    server={'log':{'loglevel':'error'},'inbounds':[{'tag':'vpn','listen':'127.0.0.1','port':server_port,'protocol':'vless',
        'settings':{'decryption':'none','clients':[{'id':i,'email':e} for i,e in zip(identities,emails)]},
        'sniffing':{'enabled':True,'destOverride':['http','tls'],'routeOnly':True}},
        {'tag':'anonymous','listen':'127.0.0.1','port':anonymous_port,'protocol':'socks','settings':{'auth':'noauth'}}],
        'outbounds':[{'tag':'direct','protocol':'freedom'},{'tag':'block','protocol':'blackhole'}], 'routing':{'rules':[]}}
    policy={'revision':1,'enabled':True,'gateway_port':gateway_port,'principals':[{'username':'owner','client_id':1,'email':'owner@vpn','outbound_password':'opaque'}],
        'resources':[{'id':1,'domain':'nas.private.example','virtual_ip':'198.18.255.1','public_port':5000,'enabled':True,'client_ids':[1]}]}
    with tempfile.TemporaryDirectory(prefix='pna-xray-',dir=ROOT/'.country-tools') as directory:
        directory=Path(directory);policy_path=directory/'policy.json';policy_path.write_text(json.dumps(policy))
        server=apply_private_access(server,policy_path)
        def start(name,config):
            file=directory/(name+'.json');file.write_text(json.dumps(config))
            result=subprocess.run([XRAY,'run','-test','-c',file],capture_output=True,timeout=10)
            assert result.returncode==0,result.stdout.decode(errors='replace')+result.stderr.decode(errors='replace')
            log=(directory/(name+'.log')).open('wb');logs.append(log)
            processes.append(subprocess.Popen([XRAY,'run','-c',file],stdout=log,stderr=log))
        try:
            start('server',server)
            client_ports=[]
            for n,identity in enumerate(identities):
                port=free();client_ports.append(port)
                start('client'+str(n),{'log':{'loglevel':'error'},'inbounds':[{'listen':'127.0.0.1','port':port,'protocol':'socks','settings':{'auth':'noauth'}}],
                    'outbounds':[{'protocol':'vless','settings':{'vnext':[{'address':'127.0.0.1','port':server_port,'users':[{'id':identity,'encryption':'none'}]}]}}]})
            await asyncio.sleep(.8)
            async def check(label,port,host,destport=5000,success=False,payload=b'acl-test'):
                received=False
                try:
                    r,w=await asyncio.wait_for(connect(port,host,destport),3);writers.append(w)
                    w.write(payload);await w.drain();received=await asyncio.wait_for(r.read(len(payload)),2)==payload
                except (OSError,asyncio.TimeoutError,asyncio.IncompleteReadError,AssertionError):pass
                assert received==success,label
                print('PASS',label,flush=True)
            await check('owner virtual IP',client_ports[0],'198.18.255.1',success=True)
            await check('owner domain',client_ports[0],'nas.private.example',success=True)
            await check('other user IP denied',client_ports[1],'198.18.255.1')
            await check('other user domain denied',client_ports[1],'nas.private.example')
            await check('anonymous inbound denied',anonymous_port,'198.18.255.1')
            await check('wrong port denied',client_ports[0],'198.18.255.1',5001)
            await check('direct relay IP denied',client_ports[1],'127.0.0.1',target_port)
            await check('IPv6 mapped relay denied',client_ports[1],'::ffff:127.0.0.1',target_port)
            await check('Host spoof denied',client_ports[1],'127.0.0.1',target_port,payload=b'GET / HTTP/1.1\r\nHost: nas.private.example\r\n\r\n')
            r,w=await connect(client_ports[0],'198.18.255.1');writers.append(w)
            w.write(b'live');await w.drain();assert await r.readexactly(4)==b'live'
            enabled=False
            assert await asyncio.wait_for(r.read(1),3)==b''
            print('PASS revocation closes real Xray stream',flush=True)
        finally:
            for w in writers:w.close()
            for p in processes:
                if p.poll() is None:p.kill()
                p.wait()
            for log in logs:log.close()
            gateway.close();target.close();await gateway.wait_closed();await target.wait_closed()
asyncio.run(main())
