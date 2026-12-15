"""Неактивно без отдельного файла политики. Включение только на основном сервере."""
import json
import ipaddress
import os
import sqlite3
from contextlib import closing
from pathlib import Path

DEFAULT_PATH='/var/lib/md-next-private-access/access.json'


def apply_private_access(config,path=None):
    location=Path(path or os.getenv('MDNEXT_PRIVATE_ACCESS_CONFIG',DEFAULT_PATH))
    if not location.exists():
        if location.with_name('enabled').exists():raise ValueError('Политика приватного доступа отсутствует; применение остановлено')
        return config
    policy=json.loads(location.read_text())
    if policy.get('database'):
        try:
            with closing(sqlite3.connect('file:'+policy['database']+'?mode=ro',uri=True,timeout=1)) as db:
                row=db.execute('SELECT value FROM settings WHERE key=?',('private_networks.enabled',)).fetchone()
                policy['enabled']=bool(policy.get('enabled') and row and row[0]=='true')
        except sqlite3.Error:policy['enabled']=False
    resources=policy['resources']
    # Block private destinations for every inbound, including anonymous SOCKS/probes.
    guards=[{'type':'field','ip':['198.18.255.0/24'],'outboundTag':'block'}]
    if resources:
        guards.append({'type':'field','domain':['full:'+r['domain'] for r in resources],'outboundTag':'block'})
        guards.append({'type':'field','ip':[r['virtual_ip'] for r in resources],'outboundTag':'block'})
    guards.append({'type':'field','ip':['10.0.0.0/8','172.16.0.0/12','192.168.0.0/16',
        '127.0.0.0/8','169.254.0.0/16','::1/128','fc00::/7','fe80::/10'],'outboundTag':'block'})
    rules=[]
    if policy.get('enabled'):
        for principal in policy['principals']:
            for inbound in config['inbounds']:
                awg=principal.get('kind')=='awg'
                if awg:
                    if inbound.get('protocol')!='tun' or inbound.get('tag')!='awg-in':continue
                    try:
                        source=ipaddress.ip_address(principal.get('source_ip',''))
                        if source.version!=4:continue
                    except ValueError:continue
                    if sum(p.get('kind')=='awg' and p.get('source_ip')==str(source) for p in policy['principals'])!=1:continue
                elif inbound['protocol']!='vless':continue
                emails={c.get('email') for c in inbound.get('settings',{}).get('clients',[])}
                if not awg and principal['email'] not in emails:continue
                tag=inbound.get('tag') or inbound.setdefault('tag','private-in-'+str(inbound['port']))
                outbound='private-access-'+principal['username']
                if not any(o['tag']==outbound for o in config['outbounds']):
                    config['outbounds'].append({'tag':outbound,'protocol':'socks','settings':{'servers':[{
                        'address':'127.0.0.1','port':policy['gateway_port'],'users':[{'user':principal['username'],'pass':principal['outbound_password']}]}]}})
                for resource in resources:
                    if not resource.get('enabled') or principal['client_id'] not in resource['client_ids']:continue
                    base={'type':'field','inboundTag':[tag],'user':[principal['email']],'port':str(resource['public_port']),
                          'network':'tcp','outboundTag':outbound}
                    if awg:
                        base.pop('user');base['source']=[str(source)+'/32']
                    rules.extend([{**base,'domain':['full:'+resource['domain']]},{**base,'ip':[resource['virtual_ip']]}])
    # Preserve the local API route, but precede node/WARP/pinned-client/probe routes.
    original=config['routing']['rules']
    api=[r for r in original if r.get('inboundTag')==['api-in'] and r.get('outboundTag')=='api']
    config['routing']['rules']=api+rules+guards+[r for r in original if r not in api]
    return config
