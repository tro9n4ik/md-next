#!/usr/bin/env python3
"""Root-owned backstop: only the ACL gateway UID can reach FRP resource ports."""
import json
from pathlib import Path
import subprocess

CHAIN='MDNEXT_PRIV_ACCESS'
IPTABLES='/usr/sbin/iptables'


def commands(config,uid):
    if config.get('proxyBindAddr')!='127.0.0.1':raise ValueError('FRP resource ports must be loopback only')
    entries=config.get('allowPorts',[])
    if not 1<=len(entries)<=128:raise ValueError('Explicit resource port list required')
    ports=[]
    for item in entries:
        if set(item)!={'single'} or type(item['single']) is not int or not 1024<=item['single']<=65535:
            raise ValueError('Only explicit unprivileged ports are supported')
        ports.append(item['single'])
    return [['-d','127.0.0.1/32','-p','tcp','--dport',str(port),'-m','owner','!','--uid-owner',str(uid),'-j','REJECT'] for port in sorted(set(ports))]


def apply():
    import pwd
    config=json.loads(Path('/etc/md-next-private-relay/frps.json').read_text())
    rules=commands(config,pwd.getpwnam('md-private-relay').pw_uid)
    def run(*args):return subprocess.run([IPTABLES,'-w','5',*args],capture_output=True,timeout=10)
    if run('-N',CHAIN).returncode and run('-L',CHAIN).returncode:raise RuntimeError('Cannot create private access filter')
    for rule in rules:
        if run('-C',CHAIN,*rule).returncode:
            if run('-A',CHAIN,*rule).returncode:raise RuntimeError('Cannot install private access filter')
    if run('-C','OUTPUT','-j',CHAIN).returncode:
        if run('-I','OUTPUT','1','-j',CHAIN).returncode:raise RuntimeError('Cannot attach private access filter')


if __name__=='__main__':apply()
