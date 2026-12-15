"""Стендовый mTLS control server. Не регистрируется в публичном API панели."""
from __future__ import annotations
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import ssl
import threading
import time
import ipaddress
import hashlib
import logging
import sqlite3
from contextlib import closing
from pathlib import Path

from .registration import Registry
logger=logging.getLogger(__name__)


class Configuration:
    def __init__(self,policy_path=None):
        self.lock=threading.Lock()
        self.values={}
        self.policy_path=policy_path

    def publish(self,agent_id: str,revision: int,resources: list[dict],lease_seconds: int=20):
        if not 2<=lease_seconds<=30 or revision<1 or len(resources)>128:raise ValueError('Неверная конфигурация')
        snapshot=json.loads(json.dumps({'revision':revision,'lease_seconds':lease_seconds,'resources':resources}))
        with self.lock:
            if agent_id in self.values and revision<=self.values[agent_id]['revision']:
                raise ValueError('Версия должна увеличиваться')
            self.values[agent_id]=snapshot

    def snapshot(self,agent_id):
        if self.policy_path:
            try:
                policy=json.loads(Path(self.policy_path).read_text('utf-8'))
                if policy['agent_id']!=agent_id:return None
                if policy.get('database'):
                    with closing(sqlite3.connect('file:'+policy['database']+'?mode=ro',uri=True,timeout=1)) as db:
                        row=db.execute('SELECT value FROM settings WHERE key=?',('private_networks.enabled',)).fetchone()
                    if not row or row[0]!='true':policy['enabled']=False
                resources=[]
                for r in policy['resources']:
                    if not r['enabled']:continue
                    address=ipaddress.ip_address(r['local_address'])
                    if not address.is_private or address.is_loopback or address.is_link_local:raise ValueError('Invalid target')
                    if not 18000<=r['relay_port']<=18063 or not 1<=r['local_port']<=65535:raise ValueError('Invalid port')
                    resources.append({'id':r['id'],'address':str(address),'port':r['local_port'],'relay_port':r['relay_port']})
                return {'revision':policy['revision'],'lease_seconds':20,'resources':resources if policy['enabled'] else []}
            except (OSError,ValueError,KeyError,TypeError,sqlite3.Error):return None
        with self.lock:
            return self.values.get(agent_id)


def make_server(address,registry: Registry,configuration: Configuration,*,certificate,private_key,agent_ca):
    class Handler(BaseHTTPRequestHandler):
        protocol_version='HTTP/1.1'
        def log_message(self,*args):pass
        def respond(self,status,value):
            data=json.dumps(value).encode()
            self.send_response(status)
            self.send_header('Content-Type','application/json')
            self.send_header('Cache-Control','no-store')
            self.send_header('Content-Length',str(len(data)))
            self.send_header('Connection','close')
            if status==503:self.send_header('Retry-After','5')
            self.end_headers();self.wfile.write(data);self.close_connection=True
        def do_GET(self):
            # The certificate CN, HTTP identity and bearer credential must all agree.
            peer=self.connection.getpeercert()
            names=[value for group in peer.get('subject',()) for key,value in group if key=='commonName']
            if self.path=='/health':
                try:
                    if len(names)!=1 or not re.fullmatch(r'[a-f0-9]{32}',names[0]) or not registry.ready(names[0]):
                        self.respond(403,{'error':'access_denied'});return
                    value=configuration.snapshot(names[0])
                    self.respond(200,{'status':'ready'}) if value else self.respond(503,{'error':'PNA_CONTROL_POLICY'})
                except (sqlite3.Error,OSError):
                    self.respond(503,{'error':'PNA_CONTROL_REGISTRY'})
                return
            agent=self.headers.get('X-MD-Agent','')
            auth=self.headers.get('Authorization','')
            version=self.headers.get('X-MD-Version','')
            try:permitted=(self.path=='/v1/config' and len(names)==1 and re.fullmatch(r'[a-f0-9]{32}',agent)
                       and hmac.compare_digest(names[0],agent) and auth.startswith('Bearer ')
                       and re.fullmatch(r'[A-Za-z0-9_-]{43,128}',auth[7:])
                       and registry.heartbeat(agent,auth[7:],version,now=time.time()))
            except (sqlite3.Error,OSError) as error:
                logger.warning('PNA_CONTROL_REGISTRY: %s',type(error).__name__)
                self.respond(503,{'error':'PNA_CONTROL_REGISTRY'});return
            value=configuration.snapshot(agent) if permitted else None
            if value and self.headers.get('X-MD-Targets'):
                try:
                    targets=json.loads(self.headers['X-MD-Targets'])
                    if not isinstance(targets,list) or len(targets)>128:raise ValueError()
                    for target in targets:
                        ip=ipaddress.ip_address(target['address'])
                        if set(target)!={'address','port'} or type(target['port']) is not int or not 1<=target['port']<=65535:raise ValueError()
                        if not ip.is_private or ip.is_loopback or ip.is_link_local:raise ValueError()
                    registry.advertise_targets(agent,auth[7:],targets)
                except (ValueError,TypeError,KeyError):pass
                except (sqlite3.Error,OSError) as error:
                    logger.warning('PNA_CONTROL_REGISTRY: %s',type(error).__name__)
                    self.respond(503,{'error':'PNA_CONTROL_REGISTRY'});return
            self.respond(200 if value else 403,value if value else {'error':'access_denied'})
    class Server(ThreadingHTTPServer):
        daemon_threads=True
        def __init__(self,*args,**kwargs):
            self.slots=threading.BoundedSemaphore(16)
            super().__init__(*args,**kwargs)
        def get_request(self):
            connection,address=super().get_request()
            connection.settimeout(4)
            return connection,address
        def process_request(self,request,address):
            if not self.slots.acquire(blocking=False):
                request.close();return
            try:super().process_request(request,address)
            except Exception:self.slots.release();request.close();raise
        def process_request_thread(self,request,address):
            try:
                try:secured=context.wrap_socket(request,server_side=True)
                except (ssl.SSLError,OSError):request.close();return
                super().process_request_thread(secured,address)
            finally:self.slots.release()
    context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version=ssl.TLSVersion.TLSv1_3
    context.load_cert_chain(certificate,private_key)
    context.load_verify_locations(agent_ca)
    context.verify_mode=ssl.CERT_REQUIRED
    return Server(address,Handler)


def watch_configuration(path,initial,server,stopped,changed,*,interval=1):
    # Files are published atomically by root. Hash contents rather than mtime:
    # backup restoration may preserve the original timestamp.
    while not stopped.wait(interval):
        try:current=hashlib.sha256(path.read_bytes()).digest()
        except OSError:current=None
        if current!=initial:
            changed.set();server.shutdown();return


def main():
    import argparse
    from pathlib import Path
    parser=argparse.ArgumentParser(description='Изолированный control API домашнего агента')
    parser.add_argument('--config',type=Path,required=True)
    args=parser.parse_args()
    raw=args.config.read_bytes();config=json.loads(raw)
    snapshots=Configuration(config.get('resource_policy'))
    snapshot=config['snapshot']
    snapshots.publish(config['agent_id'],snapshot['revision'],snapshot['resources'],snapshot['lease_seconds'])
    server=make_server((config['bind_address'],config['port']),Registry(config['registry'],create=False),snapshots,
        certificate=config['certificate'],private_key=config['private_key'],agent_ca=config['agent_ca'])
    stopped=threading.Event();changed=threading.Event()
    watcher=threading.Thread(target=watch_configuration,args=(args.config,hashlib.sha256(raw).digest(),server,stopped,changed),daemon=True)
    watcher.start()
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:stopped.set();server.server_close();watcher.join(timeout=2)
    if changed.is_set():
        logger.warning('PNA_CONTROL_CONFIG_CHANGED: reloading via systemd')
        raise SystemExit(75)


if __name__=='__main__':main()
