"""Build a public source-based image and archive; never use installed NAS files."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess

ROOT=Path(__file__).resolve().parents[1]
TAG='md-next-private-agent:synology-0.4.0'


def command(*args,**kwargs):
    return subprocess.run(list(map(str,args)),check=True,**kwargs)


def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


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
    sha=lambda path:hashlib.sha256(path.read_bytes()).hexdigest()
    details=json.loads((source/'BUILD.json').read_text())
    details.update(agent_version='0.4.0',source_commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
        source_modified=bool(subprocess.check_output(['git','status','--porcelain','--untracked-files=no'],cwd=ROOT,text=True).strip()),
        go_version=subprocess.check_output(['go','version'],text=True).strip(),image_archive_sha256=sha(image),
        image_id=subprocess.check_output(['docker','image','inspect','--format','{{.Id}}',TAG],text=True).strip(),
        agent_sha256=sha(source/'private-agent'),frpc_sha256=sha(source/'frpc'),
        public_trust_store_sha256=sha(source/'ca-certificates.crt'),
        includes_personal_configuration=False,includes_runtime_management_state=False)
    if details['source_modified']:raise RuntimeError('Сборка требует чистые отслеживаемые исходники')
    (public/'IMAGE-PROVENANCE.json').write_text(json.dumps(details,indent=2)+'\n')
    for name in ('LICENSE-MD-Next','LICENSE-FRP','LICENSE-Go'):shutil.copyfile(source/name,public/name)
    command('sudo','--preserve-env=GITHUB_ACTIONS',shutil.which('python') or 'python3',ROOT/'scripts/test-synology-image.py')
    (public/'TEST-RESULTS.json').write_text(json.dumps({'version':'0.4.0','tests':[
        'go vet and race tests in CI','verified FRP archive SHA-256','source-built static Linux agent',
        'Docker Compose init ownership and configurable port','first setup without login, chosen password and restart',
        'non-root readonly agent, bounded capabilities and isolated init']},indent=2)+'\n')
    packager=load('synology_packager',ROOT/'scripts/package-synology-agent.py')
    packager.build(public,output/'release',expected_image_sha256=details['image_archive_sha256'])


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output',type=Path,required=True)
    main(parser.parse_args().output)
