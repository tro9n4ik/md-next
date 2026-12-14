"""Сборка offline-дистрибутива агента. FRP только из официального релиза с SHA-256."""
import argparse
import hashlib
import io
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import urllib.request
import certifi

ROOT=Path(__file__).resolve().parents[1]
VERSION='0.72.0'
# Digests verified against the official GitHub Release asset metadata.
# Pinned together with VERSION; builds do not depend on anonymous API quotas.
FRP_SHA256={
    'amd64':'daf719b32ca2778770bb92955e231a07414d754378b9af328aa2642862479804',
    'arm64':'02180b857480302fd934e9ddbd50fe2f73229f99062f88756abc6de9df5e95cf',
}


def download(url):
    with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'md-next-private-build'}),timeout=90) as response:
        return response.read()


def build(output,go):
    output=output.resolve()
    output.mkdir(mode=0o700,parents=False,exist_ok=False)
    checksums={}
    for arch in ('amd64','arm64'):
        name=f'frp_{VERSION}_linux_{arch}.tar.gz'
        url=f'https://github.com/fatedier/frp/releases/download/v{VERSION}/{name}'
        expected=FRP_SHA256[arch]
        blob=download(url)
        if hashlib.sha256(blob).hexdigest()!=expected:raise ValueError('SHA-256 FRP не совпадает')
        package=output/f'md-next-private-agent-linux-{arch}'
        package.mkdir()
        with tarfile.open(fileobj=io.BytesIO(blob),mode='r:gz') as archive:
            member=archive.getmember(f'frp_{VERSION}_linux_{arch}/frpc')
            if not member.isfile():raise ValueError('Неверный архив FRP')
            with archive.extractfile(member) as f:(package/'frpc').write_bytes(f.read())
        source=ROOT/'experimental/private-network-agent'
        env=dict(os.environ,GOOS='linux',GOARCH=arch,CGO_ENABLED='0',GOTOOLCHAIN='local')
        subprocess.run([go,'build','-trimpath','-ldflags=-s -w','-o',str(package/'private-agent'),'.'],
                       cwd=source,env=env,check=True)
        shutil.copyfile(certifi.where(),package/'ca-certificates.crt')
        distribution=importlib.metadata.distribution('certifi')
        license_file=next(file for file in distribution.files if str(file).endswith('/licenses/LICENSE'))
        shutil.copyfile(distribution.locate_file(license_file),package/'LICENSE-certifi')
        for file in ('install.sh','md-next-private-agent.service','README.md','Dockerfile','.dockerignore','compose.yaml','compose.synology.yaml','docker-compose.yml','XPENOLOGY.md','SYNOLOGY-QUICKSTART.ru.md','.env.example','prepare-folders.sh'):
            shutil.copyfile(source/file,package/file)
        shutil.copyfile(ROOT/'LICENSE',package/'LICENSE-MD-Next')
        goroot=subprocess.check_output([go,'env','GOROOT'],text=True).strip()
        shutil.copyfile(Path(goroot)/'LICENSE',package/'LICENSE-Go')
        # FRP's upstream Apache license is shipped in its source repository.
        (package/'LICENSE-FRP').write_bytes(download(f'https://raw.githubusercontent.com/fatedier/frp/v{VERSION}/LICENSE'))
        (package/'frpc').chmod(0o755);(package/'private-agent').chmod(0o755);(package/'install.sh').chmod(0o755)
        spec=importlib.util.spec_from_file_location('synology_context',ROOT/'scripts/package-synology-agent.py')
        context=importlib.util.module_from_spec(spec);spec.loader.exec_module(context)
        image=package/'image';image.mkdir()
        runtime={name:(package/filename).read_bytes() for name,(filename,_) in context.RUNTIME.items()}
        (image/'runtime.tar').write_bytes(context.runtime_tar(runtime))
        shutil.copyfile(source/'Dockerfile.synology',image/'Dockerfile')
        shutil.copyfile(source/'.dockerignore.synology',image/'.dockerignore')
        provenance={'frp_version':VERSION,'frp_archive_sha256':expected,
            'frp_source':url,'architecture':arch}
        (package/'BUILD.json').write_text(json.dumps(provenance,indent=2),encoding='utf-8')
        manifest={p.relative_to(package).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(package.rglob('*')) if p.is_file()}
        (package/'SHA256SUMS').write_text(''.join(f'{h}  {n}\n' for n,h in manifest.items()),encoding='ascii')
        target=output/(package.name+'.tar.gz')
        with tarfile.open(target,'w:gz') as archive:
            def permissions(info):
                info.mode=0o755 if info.isdir() or Path(info.name).name in {'private-agent','frpc','install.sh'} else 0o644
                info.uid=info.gid=0;info.uname=info.gname=''
                return info
            for file in sorted(package.iterdir()):archive.add(file,arcname=package.name+'/'+file.name,filter=permissions)
        checksums[target.name]=hashlib.sha256(target.read_bytes()).hexdigest()
        print('Собран',target.name,flush=True)
    (output/'SHA256SUMS').write_text(''.join(f'{h}  {n}\n' for n,h in checksums.items()),encoding='ascii')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True,help='Новый каталог, не содержащий секретов')
    parser.add_argument('--go',default='go')
    args=parser.parse_args()
    build(args.output,args.go)
