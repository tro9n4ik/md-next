"""Build a public source-based image and archive; never use installed NAS files."""
import argparse
import hashlib
import gzip
import io
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import tarfile

ROOT=Path(__file__).resolve().parents[1]
TAG='md-next-private-agent:synology-0.4.0'


def command(*args,**kwargs):
    return subprocess.run(list(map(str,args)),check=True,**kwargs)


def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


def compatible_archive(path):
    # Docker 24 on DSM needs ordinary uncompressed Docker-save layers. Verify
    # their diff IDs and preserve the original config bytes / image identity.
    with tarfile.open(path,'r') as archive:
        manifest=json.load(archive.extractfile('manifest.json'))
        if len(manifest)!=1 or manifest[0]['RepoTags']!=[TAG]:raise ValueError('Неожиданный образ')
        entry=manifest[0];config=archive.extractfile(entry['Config']).read()
        description=json.loads(config)
        if description['architecture']!='amd64' or description['os']!='linux':raise ValueError('Не та платформа')
        layers=[]
        if len(entry['Layers'])!=len(description['rootfs']['diff_ids']):raise ValueError('Неверные слои')
        for name,digest in zip(entry['Layers'],description['rootfs']['diff_ids']):
            data=archive.extractfile(name).read()
            if hashlib.sha256(data).hexdigest()!=digest.removeprefix('sha256:'):
                data=gzip.decompress(data)
            if hashlib.sha256(data).hexdigest()!=digest.removeprefix('sha256:'):raise ValueError('Повреждён слой')
            layers.append((digest.removeprefix('sha256:')+'/layer.tar',data))
    config_name=hashlib.sha256(config).hexdigest()+'.json'
    temporary=path.with_suffix('.next.tar')
    with tarfile.open(temporary,'w',format=tarfile.USTAR_FORMAT) as archive:
        entries=[(config_name,config),*layers,('manifest.json',json.dumps([{'Config':config_name,'RepoTags':[TAG],
            'Layers':[name for name,_ in layers]}]).encode())]
        for name,data in entries:
            info=tarfile.TarInfo(name);info.mode=0o644;info.size=len(data);info.mtime=0
            archive.addfile(info,io.BytesIO(data))
    temporary.replace(path)


def main(output):
    output=output.resolve();output.mkdir(exist_ok=False)
    build=load('private_build',ROOT/'scripts/build-private-agent.py')
    build.build(output/'linux','go')
    source=output/'linux/md-next-private-agent-linux-amd64'
    command('docker','build','--network=none','-t',TAG,source)
    assert subprocess.check_output(['docker','run','--rm','--network=none','--read-only',TAG,'-version'],text=True).strip()=='0.4.0'
    public=output/'public';public.mkdir()
    image=public/'md-next-private-agent-synology-amd64-image.tar'
    command('docker','save','-o',image,TAG)
    compatible_archive(image)
    command('docker','load','--input',image)
    sha=lambda path:hashlib.sha256(path.read_bytes()).hexdigest()
    details=json.loads((source/'BUILD.json').read_text())
    details.update(agent_version='0.4.0',source_commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
        source_modified=bool(subprocess.check_output(['git','status','--porcelain','--untracked-files=no'],cwd=ROOT,text=True).strip()),
        go_version=subprocess.check_output(['go','version'],text=True).strip(),image_archive_sha256=sha(image),
        image_id=subprocess.check_output(['docker','image','inspect','--format','{{.Id}}',TAG],text=True).strip(),
        agent_sha256=sha(source/'private-agent'),frpc_sha256=sha(source/'frpc'),
        public_trust_store_sha256=sha(source/'ca-certificates.crt'),
        includes_personal_configuration=False,includes_runtime_management_state=False)
    if details['source_modified']:
        changed=subprocess.check_output(['git','diff','--name-only'],cwd=ROOT,text=True).splitlines()
        raise RuntimeError('Сборка требует чистые отслеживаемые исходники: '+', '.join(changed))
    (public/'IMAGE-PROVENANCE.json').write_text(json.dumps(details,indent=2)+'\n')
    for name in ('LICENSE-MD-Next','LICENSE-FRP','LICENSE-Go','LICENSE-certifi'):shutil.copyfile(source/name,public/name)
    report={'version':'0.4.0','status':'pending','tests':[
        'go vet and race tests in CI','verified FRP archive SHA-256','source-built static Linux agent',
        'unpacked folder: fresh image, GUI-style pull and ordinary compose up without docker load',
        'offline build with File Station-style non-executable files',
        'single-container Docker named volume ownership and configurable port','first setup without login, chosen password and restart',
        'non-root readonly agent, no capabilities, no initialization container']}
    (public/'TEST-RESULTS.json').write_text(json.dumps(report,indent=2)+'\n')
    packager=load('synology_packager',ROOT/'scripts/package-synology-agent.py')
    packager.build(public,output/'probe',expected_image_sha256=details['image_archive_sha256'])
    command('sudo','--preserve-env=GITHUB_ACTIONS',shutil.which('python') or 'python3',ROOT/'scripts/test-synology-image.py',
        '--package',output/'probe'/packager.BUNDLE)
    report['status']='passed';(public/'TEST-RESULTS.json').write_text(json.dumps(report,indent=2)+'\n')
    packager.build(public,output/'release',expected_image_sha256=details['image_archive_sha256'])


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output',type=Path,required=True)
    main(parser.parse_args().output)
