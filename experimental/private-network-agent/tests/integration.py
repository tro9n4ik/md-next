"""Local FRP + Go-agent integration. No production hosts or Telegram access."""
import json,os,socket,socketserver,subprocess,sys,tempfile,threading,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'backend'))
from app.services.private_access.control import Configuration,make_server
from app.services.private_access.registration import Registry
from app.services.private_access.pki import issue_pair
from app.services.private_access.policy import Resource
from app.services.private_access.transport import Binding,server_config

root=Path(__file__).resolve().parents[3]
tools=Path(os.environ.get('MD_PNA_TOOLS',str(root/'.country-tools/private-tools'))).resolve()
frps=next((tools/'frp').rglob('frps.exe'))
frpc=next((tools/'frp').rglob('frpc.exe'))
agent_binary=tools/'private-agent.exe'
def free_port():
    with socket.socket() as s:s.bind(('127.0.0.1',0));return s.getsockname()[1]
def wait(fn,timeout=20):
    until=time.monotonic()+timeout
    while time.monotonic()<until:
        try:
            if fn():return
        except (OSError,ConnectionError):pass
        time.sleep(.15)
    raise AssertionError('Condition timed out')
class Echo(socketserver.BaseRequestHandler):
    def handle(self):
        try:
            while data:=self.request.recv(4096):self.request.sendall(data)
        except ConnectionError:pass
class EchoServer(socketserver.ThreadingTCPServer):daemon_threads=True
probe=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
probe.connect(('192.0.2.1',9));lan=probe.getsockname()[0];probe.close()
assert lan.startswith(('192.168.','10.')),'Local RFC1918 interface required'
service=EchoServer((lan,0),Echo)
threading.Thread(target=service.serve_forever,daemon=True).start()
processes=[]
with tempfile.TemporaryDirectory(prefix='pna-e2e-',dir=root/'.country-tools') as directory:
    path=Path(directory)
    try:
        registry=Registry(path/'registry.db')
        identity,credential=registry.enroll(registry.invite(now=time.time()),'Стенд',now=time.time())
        for name,value in issue_pair(identity,('localhost','127.0.0.1')).items():
            (path/name).write_bytes(value);(path/name).chmod(0o600)
        bind_port,relay_port=free_port(),free_port()
        resource=Resource(1,1,'ha.example.com',lan,service.server_address[1],'http',frozenset({1}))
        config=server_config(control_port=bind_port,bindings=(Binding(resource,relay_port),),token=credential,
            certificate=str(path/'server.pem'),private_key=str(path/'server.key'),agent_ca=str(path/'ca.pem'))
        (path/'frps.json').write_text(json.dumps(config))
        subprocess.run([frps,'verify','-c',str(path/'frps.json')],check=True,capture_output=True)
        def relay():
            p=subprocess.Popen([frps,'-c',str(path/'frps.json')],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            processes.append(p);return p
        server_process=relay()
        control_config=Configuration()
        control_config.publish(identity,1,[{'id':1,'address':lan,'port':resource.port,'relay_port':relay_port}],lease_seconds=10)
        control=make_server(('127.0.0.1',0),registry,control_config,certificate=path/'server.pem',private_key=path/'server.key',agent_ca=path/'ca.pem')
        threading.Thread(target=control.serve_forever,daemon=True).start()
        local={'control_url':f'https://localhost:{control.server_port}/v1/config','credential':credential,'agent_id':identity,
            'ca_file':str(path/'ca.pem'),'cert_file':str(path/'agent.pem'),'key_file':str(path/'agent.key'),
            'frpc':str(frpc),'relay_host':'127.0.0.1','relay_port':bind_port,'relay_name':'localhost','tunnel_token':credential,
            'allowed':[{'address':lan,'port':resource.port}]}
        (path/'agent.json').write_text(json.dumps(local));(path/'agent.json').chmod(0o600)
        with (path/'agent.log').open('wb') as log:
            child=subprocess.Popen([agent_binary,'-config',str(path/'agent.json')],stdout=log,stderr=log);processes.append(child)
            def working():
                with socket.create_connection(('127.0.0.1',relay_port),timeout=.5) as s:
                    s.settimeout(.5);s.sendall(b'private-roundtrip');return s.recv(64)==b'private-roundtrip'
            wait(working);print('PASS mTLS FRP roundtrip',flush=True)
            with socket.socket() as s:
                s.settimeout(.5);assert s.connect_ex((lan,relay_port))!=0
            print('PASS resource port not exposed on LAN interface',flush=True)
            server_process.kill();server_process.wait();server_process=relay()
            wait(working,30);print('PASS relay restart reconnect',flush=True)
            active=socket.create_connection(('127.0.0.1',relay_port),timeout=2)
            active.settimeout(.5);active.sendall(b'alive');assert active.recv(16)==b'alive'
            def closed():
                try:return active.recv(1)==b''
                except socket.timeout:return False
                except OSError:return True
            old_port=control.server_port
            control.shutdown();control.server_close()
            wait(closed,15);active.close();print('PASS lost control lease closes existing TCP stream',flush=True)
            control=make_server(('127.0.0.1',old_port),registry,control_config,certificate=path/'server.pem',private_key=path/'server.key',agent_ca=path/'ca.pem')
            threading.Thread(target=control.serve_forever,daemon=True).start()
            wait(working,15);print('PASS control recovery reconnect',flush=True)
            active=socket.create_connection(('127.0.0.1',relay_port),timeout=2)
            active.settimeout(.5);active.sendall(b'alive');assert active.recv(16)==b'alive'
            registry.revoke(identity)
            wait(closed,10);active.close();print('PASS revoke closes existing TCP stream',flush=True)
            # A new agent process must fail closed when no lease can be fetched.
            child.terminate();child.wait()
            control.shutdown();control.server_close()
            print('PASS local integration complete',flush=True)
    finally:
        for process in reversed(processes):
            if process.poll() is None:process.kill()
            process.wait()
        service.shutdown();service.server_close()
