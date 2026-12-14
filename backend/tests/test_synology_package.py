import hashlib
import gzip
import io
import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tarfile
import zipfile

import pytest
import yaml

ROOT=Path(__file__).resolve().parents[2]


def packager():
    spec=importlib.util.spec_from_file_location('synology_package',ROOT/'scripts/package-synology-agent.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


def docker_image(files):
    buffer=io.BytesIO()
    with tarfile.open(fileobj=buffer,mode='w') as archive:
        for name,value in files.items():
            item=tarfile.TarInfo(name);item.size=len(value);archive.addfile(item,io.BytesIO(value))
    layer=buffer.getvalue();digest=hashlib.sha256(layer).hexdigest()
    config=json.dumps({'architecture':'amd64','os':'linux','rootfs':{'diff_ids':['sha256:'+digest]}}).encode()
    buffer=io.BytesIO()
    with tarfile.open(fileobj=buffer,mode='w') as archive:
        entries={'config.json':config,'layer.tar':layer,'manifest.json':json.dumps([
            {'Config':'config.json','RepoTags':['md-next-private-agent:synology-0.4.0'],'Layers':['layer.tar']}]).encode()}
        for name,value in entries.items():
            item=tarfile.TarInfo(name);item.size=len(value);archive.addfile(item,io.BytesIO(value))
    return buffer.getvalue()


@pytest.fixture
def public_input(tmp_path,monkeypatch):
    module=packager();source=tmp_path/'public';source.mkdir()
    runtime={name:('public '+filename).encode() for name,(filename,_) in module.RUNTIME.items()}
    image=docker_image(runtime);digest=hashlib.sha256(image).hexdigest()
    monkeypatch.setattr(module,'IMAGE_SHA256',digest)
    for name in module.PUBLIC:(source/name).write_bytes(b'public fixture')
    (source/module.IMAGE).write_bytes(image)
    hashes={field:hashlib.sha256(runtime[name]).hexdigest() for name,(_,field) in module.RUNTIME.items()}
    (source/'IMAGE-PROVENANCE.json').write_text(json.dumps(hashes|{'agent_version':'0.4.0','image_archive_sha256':digest,
        'includes_personal_configuration':False,'includes_runtime_management_state':False}))
    return module,source


def test_zip_has_standard_compose_empty_folders_and_unchanged_image(public_input,tmp_path):
    module,source=public_input
    (source/'private-key.pem').write_text('must not ship')
    (source/'management').mkdir();(source/'management/password').write_text('must not ship')
    output=tmp_path/'out';result=module.build(source,output)
    with zipfile.ZipFile(output/module.BUNDLE) as archive:
        assert archive.read(module.IMAGE)==(source/module.IMAGE).read_bytes()
        assert archive.namelist().count('docker-compose.yml')==1
        assert 'compose.synology.yaml' not in archive.namelist()
        assert not any('password' in name or '.pem' in name for name in archive.namelist())
        for name in ('config/','management/'):
            info=archive.getinfo(name)
            assert info.is_dir() and info.file_size==0 and stat.S_IMODE(info.external_attr>>16)==0o700
        sums=archive.read('SHA256SUMS').decode().splitlines()
        for line in sums:
            digest,name=line.split('  ',1)
            assert hashlib.sha256(archive.read(name)).hexdigest()==digest
        document=yaml.safe_load(archive.read('docker-compose.yml'))
        assert set(document['services'])=={'private-agent'}
        assert set(document['volumes'])=={'agent-config','agent-management'}
        compose=document['services']['private-agent']
        assert compose['volumes']==['agent-config:/etc/md-next-private:ro','agent-management:/var/lib/md-next-agent:rw']
        assert 'depends_on' not in compose
        assert compose['ports']==['${AGENT_BIND_IP:-0.0.0.0}:${AGENT_UI_PORT:-18080}:8080']
        assert compose['user']=='65532:65532' and compose['read_only'] and compose['cap_drop']==['ALL']
        assert compose['pull_policy']=='build' and compose['build']=={'context':'./image','network':'none'}
        assert 'FROM scratch' in archive.read('image/Dockerfile').decode()
        with tarfile.open(fileobj=io.BytesIO(archive.read('image/runtime.tar'))) as runtime:
            for directory in ('etc/md-next-private','var/lib/md-next-agent'):
                item=runtime.getmember(directory)
                assert item.isdir() and item.uid==item.gid==65532 and item.mode==0o700
            for name,(_,field) in module.RUNTIME.items():
                assert hashlib.sha256(runtime.extractfile(name).read()).hexdigest()==json.loads(archive.read('IMAGE-PROVENANCE.json'))[field]
                assert runtime.getmember(name).mode==(0o644 if name.endswith('.crt') else 0o755)
    assert result['zip_sha256'] in (output/'SHA256SUMS').read_text()
    assert b'\r' not in (output/'SHA256SUMS').read_bytes()
    other=tmp_path/'again';module.build(source,other)
    assert (other/module.BUNDLE).read_bytes()==(output/module.BUNDLE).read_bytes()


def test_repackaging_refuses_changed_image_and_existing_output(public_input,tmp_path):
    module,source=public_input;output=tmp_path/'out';output.mkdir();(output/'personal-data').write_text('preserve')
    with pytest.raises(FileExistsError):module.build(source,output)
    assert (output/'personal-data').read_text()=='preserve'
    (source/module.IMAGE).write_bytes(b'changed')
    with pytest.raises(ValueError):module.build(source,tmp_path/'new')
    assert not (tmp_path/'new').exists()


def test_offline_context_rejects_unexpected_files_and_bad_runtime_hash(public_input,tmp_path,monkeypatch):
    module,source=public_input
    files={name:('public '+filename).encode() for name,(filename,_) in module.RUNTIME.items()}
    files['personal.key']=b'must never ship'
    image=docker_image(files);digest=hashlib.sha256(image).hexdigest();monkeypatch.setattr(module,'IMAGE_SHA256',digest)
    (source/module.IMAGE).write_bytes(image)
    provenance=json.loads((source/'IMAGE-PROVENANCE.json').read_text());provenance['image_archive_sha256']=digest
    (source/'IMAGE-PROVENANCE.json').write_text(json.dumps(provenance))
    with pytest.raises(ValueError):module.build(source,tmp_path/'out')
    assert not (tmp_path/'out').exists()
    files.pop('personal.key');image=docker_image(files);digest=hashlib.sha256(image).hexdigest()
    monkeypatch.setattr(module,'IMAGE_SHA256',digest);(source/module.IMAGE).write_bytes(image)
    provenance.update(image_archive_sha256=digest,agent_sha256='0'*64)
    (source/'IMAGE-PROVENANCE.json').write_text(json.dumps(provenance))
    with pytest.raises(ValueError):module.build(source,tmp_path/'bad')


def test_legacy_compose_alias_matches_canonical_template():
    folder=ROOT/'experimental/private-network-agent'
    assert (folder/'docker-compose.yml').read_bytes()==(folder/'compose.synology.yaml').read_bytes()


def test_docker_archive_conversion_preserves_identity_and_refuses_corrupt_layer(tmp_path):
    spec=importlib.util.spec_from_file_location('synology_image_builder',ROOT/'scripts/build-synology-image.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    layer=b'public test layer';digest=hashlib.sha256(layer).hexdigest()
    config=json.dumps({'architecture':'amd64','os':'linux','rootfs':{'diff_ids':['sha256:'+digest]}}).encode()
    config_digest=hashlib.sha256(config).hexdigest()
    def create(path,data):
        entries={'config.json':config,'compressed-layer':data,'manifest.json':json.dumps([
            {'Config':'config.json','RepoTags':[module.TAG],'Layers':['compressed-layer']}]).encode()}
        with tarfile.open(path,'w') as archive:
            for name,value in entries.items():
                info=tarfile.TarInfo(name);info.size=len(value);archive.addfile(info,io.BytesIO(value))
    path=tmp_path/'image.tar';create(path,gzip.compress(layer));module.compatible_archive(path)
    with tarfile.open(path) as archive:
        manifest=json.load(archive.extractfile('manifest.json'))[0]
        assert manifest['Config']==config_digest+'.json'
        assert archive.extractfile(manifest['Config']).read()==config
        assert archive.extractfile(manifest['Layers'][0]).read()==layer
    create(path,gzip.compress(b'corrupted'))
    with pytest.raises(ValueError):module.compatible_archive(path)


@pytest.mark.skipif(os.getenv('MDNEXT_RUN_PRIVATE_SETUP_TEST')!='1',reason='Compose CLI on disposable Linux runner')
def test_real_compose_interpolates_default_and_custom_bind_address():
    source=ROOT/'experimental/private-network-agent'
    for address in (None,'192.0.2.7'):
        environment=dict(os.environ);environment.pop('AGENT_BIND_IP',None);environment.pop('AGENT_UI_PORT',None)
        if address:environment.update(AGENT_BIND_IP=address,AGENT_UI_PORT='18081')
        result=subprocess.run(['docker','compose','--project-directory',str(source),'-f',str(source/'docker-compose.yml'),
            'config','--format','json'],env=environment,capture_output=True,text=True,check=True,timeout=30)
        config=json.loads(result.stdout)['services']['private-agent']
        port=config['ports'][0]
        assert port['host_ip']==(address or '0.0.0.0') and str(port['published'])==('18081' if address else '18080') and port['target']==8080


@pytest.mark.skipif(os.name!='posix' or not hasattr(os,'geteuid') or os.geteuid()!=0,reason='root-only directory ownership check')
def test_prepare_folders_sets_only_directory_permissions_and_is_idempotent(tmp_path):
    script=tmp_path/'prepare-folders.sh';shutil.copyfile(ROOT/'experimental/private-network-agent/prepare-folders.sh',script)
    for _ in range(2):
        subprocess.run(['sh',str(script)],check=True,capture_output=True)
        for name in ('config','management'):
            info=(tmp_path/name).stat()
            assert info.st_uid==info.st_gid==65532 and stat.S_IMODE(info.st_mode)==0o700
        existing=tmp_path/'management/keep'
        if not existing.exists():existing.write_text('preserve')
        assert existing.read_text()=='preserve' and existing.stat().st_uid==0


@pytest.mark.skipif(os.name!='posix' or not hasattr(os,'geteuid') or os.geteuid()!=0,reason='root-only symlink safety check')
def test_prepare_folders_rejects_symlink_before_changing_other_directory(tmp_path):
    script=tmp_path/'prepare-folders.sh';shutil.copyfile(ROOT/'experimental/private-network-agent/prepare-folders.sh',script)
    outside=tmp_path/'outside';outside.mkdir();outside.chmod(0o755)
    (tmp_path/'config').mkdir();(tmp_path/'config').chmod(0o755)
    (tmp_path/'management').symlink_to(outside,target_is_directory=True)
    result=subprocess.run(['sh',str(script)],capture_output=True)
    assert result.returncode!=0
    assert stat.S_IMODE((tmp_path/'config').stat().st_mode)==0o755
    assert stat.S_IMODE(outside.stat().st_mode)==0o755
