"""Loopback SOCKS5 шлюз: фиксированные назначения и отзыв активных потоков."""
import asyncio
from dataclasses import dataclass
import hashlib
import hmac
import ipaddress
import json
import logging
from pathlib import Path
from types import SimpleNamespace
from .identity import VLESS, fingerprint, source_ip
import socket
import sqlite3
import time

logger=logging.getLogger(__name__)


@dataclass(frozen=True)
class Destination:
    port: int
    stamp: tuple


class DatabasePolicy:
    def __init__(self,path):self.path=Path(path)

    async def __call__(self,user,password,host=None,port=None):
        try:return await asyncio.wait_for(asyncio.to_thread(self.resolve,user,password,host,port),2)
        except Exception:return None

    def resolve(self,user,password,host,port):
        from datetime import datetime
        from app.models.client import Client
        from app.services.client_limits import access_allowed
        config=json.loads(self.path.read_text())
        if config.get('enabled') is not True:return None
        entry=next((p for p in config['principals'] if p['username']==user),None)
        if not entry or not hmac.compare_digest(entry['password_hash'],hashlib.sha256(password.encode()).hexdigest()):return None
        db=sqlite3.connect('file:'+config['database']+'?mode=ro',uri=True,timeout=1);db.row_factory=sqlite3.Row
        try:
            feature=db.execute('SELECT value FROM settings WHERE key=?',('private_networks.enabled',)).fetchone()
            if not feature or feature[0]!='true':return None
            row=db.execute('SELECT * FROM clients WHERE id=?',(entry['client_id'],)).fetchone()
            profile=db.execute('SELECT * FROM client_profiles WHERE id=? AND client_id=?',(entry['profile_id'],entry['client_id'])).fetchone()
            if not row or not profile or not profile['is_enabled']:return None
            if profile['kind'] not in VLESS | {'awg'}:return None
            enabled=db.execute('SELECT value FROM settings WHERE key=?',('profiles.enabled.'+profile['kind'],)).fetchone()
            if enabled and enabled[0].lower() not in ('true','1','yes'):return None
            if not enabled and profile['kind'] not in {'vless_reality_tcp','awg'}:return None
            identity=SimpleNamespace(**dict(profile))
            if profile['kind']=='awg' and (not source_ip(identity) or entry.get('source_ip')!=source_ip(identity)):return None
            if not hmac.compare_digest(entry['profile_fingerprint'],fingerprint(identity)):return None
            values=dict(row)
            for name in ('created_at','expires_at','traffic_period_start','last_seen_at'):
                if values.get(name):values[name]=datetime.fromisoformat(values[name])
            if values.get('access_blocked') or not access_allowed(Client(**values)):return None
        finally:db.close()
        agent=sqlite3.connect('file:'+config['agent_registry']+'?mode=ro',uri=True,timeout=1)
        try:status=agent.execute('SELECT revoked,last_seen FROM agents WHERE id=?',(config['agent_id'],)).fetchone()
        finally:agent.close()
        if not status or status[0] or not status[1] or time.time()-status[1]>30:return None
        for resource in config['resources']:
            if not resource.get('enabled') or entry['client_id'] not in resource['client_ids']:continue
            allowed_host=(resource['domain'].lower(),resource['virtual_ip'])
            if host is not None and (host.rstrip('.').lower() not in allowed_host or port!=resource['public_port']):continue
            if ipaddress.ip_address(resource['virtual_ip']) not in ipaddress.ip_network('198.18.0.0/15'):return None
            if not 1024<=resource['relay_port']<=65535:return None
            return Destination(resource['relay_port'],(0,entry['client_id'],entry['profile_id'],resource.get('local_address'),resource.get('local_port'),resource['id']))
        return None


class Gateway:
    def __init__(self,authorize,limit=128,per_user=32,half_close_timeout=30):
        self.authorize=authorize;self.limit=limit;self.per_user=per_user
        self.half_close_timeout=half_close_timeout
        self.connections=0;self.users={}

    async def handle(self,reader,writer):
        upstream=None;tasks=[];user=None;counted=False;slot=None;opened=None;counters=[0,0]
        if self.connections>=self.limit:writer.close();return
        self.connections+=1
        try:
            async def read(n):return await asyncio.wait_for(reader.readexactly(n),3)
            greeting=await read(2)
            if greeting[0]!=5 or greeting[1]==0:return
            methods=await read(greeting[1])
            if 2 not in methods:writer.write(b'\x05\xff');await writer.drain();return
            writer.write(b'\x05\x02');await writer.drain()
            auth=await read(2)
            if auth[0]!=1 or auth[1]==0:return
            user=(await read(auth[1])).decode('ascii')
            plen=(await read(1))[0]
            if not plen:return
            password=(await read(plen)).decode('ascii')
            identity=await self.authorize(user,password)
            slot=identity.stamp[1] if identity else None
            if not identity or self.users.get(slot,0)>=self.per_user:
                writer.write(b'\x01\x01');await writer.drain();return
            writer.write(b'\x01\x00');await writer.drain()
            self.users[slot]=self.users.get(slot,0)+1;counted=True
            head=await read(4)
            if head[:3]!=b'\x05\x01\x00':return
            if head[3]==1:host=str(ipaddress.ip_address(await read(4)))
            elif head[3]==4:host=str(ipaddress.ip_address(await read(16)))
            elif head[3]==3:
                n=(await read(1))[0];host=(await read(n)).decode('ascii')
            else:return
            port=int.from_bytes(await read(2),'big')
            target=await self.authorize(user,password,host,port)
            if not target:
                writer.write(b'\x05\x02\x00\x01'+b'\x00'*6);await writer.drain();return
            # Never resolve or dial the client-supplied host. Only a fixed relay port.
            other,upstream=await asyncio.wait_for(asyncio.open_connection('127.0.0.1',target.port),3)
            if await self.authorize(user,password,host,port)!=target:return
            writer.write(b'\x05\x00\x00\x01'+b'\x00'*6);await writer.drain()
            opened=(target,time.monotonic())
            logger.info('private_open client_id=%s resource_id=%s',target.stamp[1],target.stamp[-1])
            async def pump(source,dest,direction):
                while True:
                    data=await source.read(65536)
                    if not data:
                        if dest.can_write_eof():dest.write_eof();await dest.drain()
                        return
                    dest.write(data);await dest.drain();counters[direction]+=len(data)
            async def watch():
                while True:
                    await asyncio.sleep(.5)
                    if await self.authorize(user,password,host,port)!=target:return
            up=asyncio.create_task(pump(reader,upstream,0));down=asyncio.create_task(pump(other,writer,1));guard=asyncio.create_task(watch())
            tasks=[up,down,guard]
            done,pending=await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
            for task in done:task.result()
            if guard not in done:
                # Bound draining after one side disconnects. Live bidirectional
                # WebSockets have no idle/session deadline here.
                done,_=await asyncio.wait(pending,timeout=self.half_close_timeout,return_when=asyncio.FIRST_COMPLETED)
                for task in done:task.result()
        except (OSError,ValueError,UnicodeError,asyncio.TimeoutError,asyncio.IncompleteReadError):pass
        finally:
            if opened:
                logger.info('private_close client_id=%s resource_id=%s up=%s down=%s duration=%.1f',
                    opened[0].stamp[1],opened[0].stamp[-1],*counters,time.monotonic()-opened[1])
            for task in tasks:task.cancel()
            if tasks:await asyncio.gather(*tasks,return_exceptions=True)
            if counted:
                self.users[slot]-=1
                if not self.users[slot]:self.users.pop(slot)
            self.connections-=1
            for stream in (upstream,writer):
                if stream:
                    stream.close()
                    try:await asyncio.wait_for(stream.wait_closed(),2)
                    except (OSError,asyncio.TimeoutError):pass


async def serve(path):
    config=json.loads(Path(path).read_text())
    gateway=Gateway(DatabasePolicy(path))
    server=await asyncio.start_server(gateway.handle,'127.0.0.1',config['gateway_port'],limit=65536)
    async with server:await server.serve_forever()


def main():
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--config',required=True)
    logging.basicConfig(level=logging.INFO,format='%(message)s')
    asyncio.run(serve(parser.parse_args().config))


if __name__=='__main__':main()
