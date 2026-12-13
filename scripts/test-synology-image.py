"""Disposable Compose smoke test. Never discover or operate existing projects."""
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'))
from app.services.private_access.bootstrap import prepare
from app.services.private_access.setup import agent_bundle


def main():
    assert os.geteuid()==0 and os.getenv('GITHUB_ACTIONS')=='true'
    with tempfile.TemporaryDirectory(prefix='mdnext-compose-test-') as name:
        lab=Path(name);project='mdnext-test-'+uuid.uuid4().hex
        shutil.copyfile(ROOT/'experimental/private-network-agent/docker-compose.yml',lab/'docker-compose.yml')
        for folder in ('config','management'):(lab/folder).mkdir()
        with socket.socket() as reserve:reserve.bind(('127.0.0.1',0));port=reserve.getsockname()[1]
        env=dict(os.environ,AGENT_BIND_IP='127.0.0.1',AGENT_UI_PORT=str(port))
        compose=['docker','compose','-p',project,'--project-directory',str(lab)]
        def command(*args):return subprocess.check_output(compose+list(args),env=env,text=True,stderr=subprocess.PIPE)
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),urllib.request.HTTPCookieProcessor())
        origin='http://127.0.0.1:'+str(port)
        def request(path,payload=None,csrf=None):
            headers={'Origin':origin,'Content-Type':'application/json'}
            if csrf:headers['X-CSRF-Token']=csrf
            data=json.dumps(payload).encode() if payload is not None else None
            with opener.open(urllib.request.Request(origin+path,data=data,headers=headers),timeout=4) as response:return json.load(response)
        def wait(predicate):
            end=time.monotonic()+40
            while time.monotonic()<end:
                try:
                    result=predicate()
                    if result:return result
                except (OSError,ValueError):pass
                time.sleep(.25)
            raise AssertionError('Docker agent did not become ready')
        try:
            command('up','-d','--pull','never')
            status=wait(lambda:request('/api/status'))
            assert status['setup_required'] is True and not (lab/'management/ui-password').exists()
            for folder in ('config','management'):
                info=(lab/folder).stat();assert info.st_uid==info.st_gid==65532 and info.st_mode&0o777==0o700
            container=command('ps','-q','private-agent').strip()
            inspection=json.loads(subprocess.check_output(['docker','inspect',container],text=True))[0]
            assert inspection['Config']['User']=='65532:65532' and inspection['HostConfig']['ReadonlyRootfs']
            assert inspection['HostConfig']['CapDrop']==['ALL']
            init=command('ps','-aq','prepare-storage').strip()
            inspection=json.loads(subprocess.check_output(['docker','inspect',init],text=True))[0]
            assert inspection['State']['ExitCode']==0 and inspection['HostConfig']['NetworkMode']=='none'
            bundle=prepare(lab/'personal-test-only',primary_url='https://panel.example.com',targets=[
                {'domain':'nas.private.example','address':'192.168.10.2','port':5000,'protocol':'http'}])
            request('/api/setup',{'config':agent_bundle(bundle),'password':'test-only-agent-password','confirmation':'test-only-agent-password'},status['csrf'])
            assert (lab/'management/ui-password').read_text().strip()=='test-only-agent-password'
            command('restart','private-agent')
            def login():
                value=request('/api/login',{'password':'test-only-agent-password'})
                return value.get('csrf')
            wait(login)
            assert request('/api/status')['agent_id']
        finally:
            command('down','--volumes','--remove-orphans')


if __name__=='__main__':main()
