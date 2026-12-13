"""Сборка offline-дистрибутива агента. FRP только из официального релиза с SHA-256."""
import argparse
import hashlib
import io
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


def download(url):
    with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'md-next-private-build'}),timeout=90) as response:
        return response.read()


def build(output,go):
    output=output.resolve()
    output.mkdir(mode=0o700,parents=False,exist_ok=False)
    release=json.loads(download(f'https://api.github.com/repos/fatedier/frp/releases/tags/v{VERSION}'))
    assets={a['name']:a for a in release['assets']}
    checksums={}
    for arch in ('amd64','arm64'):
        name=f'frp_{VERSION}_linux_{arch}.tar.gz'
        asset=assets[name]
        digest=asset.get('digest','')
        if digest.startswith('sha256:'):expected=digest.removeprefix('sha256:')
        else:
            sums=download(next(a['browser_download_url'] for n,a in assets.items() if 'checksums' in n.lower())).decode()
            expected=next(line.split()[0] for line in sums.splitlines() if line.split()[-1].lstrip('*')==name)
        blob=download(asset['browser_download_url'])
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
        for file in ('install.sh','md-next-private-agent.service','README.md','Dockerfile','.dockerignore','compose.yaml','compose.synology.yaml','docker-compose.yml','XPENOLOGY.md','SYNOLOGY-QUICKSTART.ru.md','.env.example','prepare-folders.sh'):
            shutil.copyfile(source/file,package/file)
        shutil.copyfile(ROOT/'LICENSE',package/'LICENSE-MD-Next')
        goroot=subprocess.check_output([go,'env','GOROOT'],text=True).strip()
        shutil.copyfile(Path(goroot)/'LICENSE',package/'LICENSE-Go')
        # FRP's upstream Apache license is shipped in its source repository.
        (package/'LICENSE-FRP').write_bytes(download(f'https://raw.githubusercontent.com/fatedier/frp/v{VERSION}/LICENSE'))
        (package/'frpc').chmod(0o755);(package/'private-agent').chmod(0o755);(package/'install.sh').chmod(0o755)
        provenance={'frp_version':VERSION,'frp_archive_sha256':expected,
            'frp_source':asset['browser_download_url'],'architecture':arch}
        (package/'BUILD.json').write_text(json.dumps(provenance,indent=2),encoding='utf-8')
        manifest={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(package.iterdir())}
        (package/'SHA256SUMS').write_text(''.join(f'{h}  {n}\n' for n,h in manifest.items()),encoding='ascii')
        target=output/(package.name+'.tar.gz')
        with tarfile.open(target,'w:gz') as archive:
            def permissions(info):
                info.mode=0o755 if Path(info.name).name in {'private-agent','frpc','install.sh'} else 0o644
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
