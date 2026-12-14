"""Package an explicitly verified public image; never read runtime data."""
import argparse
import hashlib
import io
import json
from pathlib import Path
from pathlib import PurePosixPath
import stat
import tarfile
import zipfile

ROOT=Path(__file__).resolve().parents[1]
SOURCE=ROOT/'experimental/private-network-agent'
IMAGE='md-next-private-agent-synology-amd64-image.tar'
BUNDLE='md-next-private-agent-synology-amd64.zip'
IMAGE_SHA256=None
VERSION='0.4.0'
PUBLIC=(IMAGE,'IMAGE-PROVENANCE.json','TEST-RESULTS.json','LICENSE-MD-Next','LICENSE-FRP','LICENSE-Go','LICENSE-certifi')
TEMPLATES={'docker-compose.yml':'docker-compose.yml','prepare-folders.sh':'prepare-folders.sh',
    'compose.bind.yaml':'compose.bind.yaml','.env.example':'.env.example','README.ru.md':'SYNOLOGY-QUICKSTART.ru.md',
    'image/Dockerfile':'Dockerfile.synology','image/.dockerignore':'.dockerignore.synology'}
RUNTIME={'private-agent':('private-agent','agent_sha256'),
    'usr/local/lib/md-next-private/frpc':('frpc','frpc_sha256'),
    'etc/ssl/certs/ca-certificates.crt':('ca-certificates.crt','public_trust_store_sha256')}


def sha(data):return hashlib.sha256(data).hexdigest()


def runtime_tar(files):
    if set(files)!=set(RUNTIME):raise ValueError('Неполный комплект runtime')
    buffer=io.BytesIO()
    with tarfile.open(fileobj=buffer,mode='w',format=tarfile.USTAR_FORMAT) as archive:
        folders={str(parent) for name in files for parent in PurePosixPath(name).parents if str(parent)!='.'}
        storage={'etc/md-next-private','var/lib/md-next-agent'}
        folders.update(storage)
        folders.update(str(parent) for name in storage for parent in PurePosixPath(name).parents if str(parent)!='.')
        for name in sorted(folders):
            item=tarfile.TarInfo(name);item.type=tarfile.DIRTYPE;item.mode=0o700 if name in storage else 0o755
            if name in storage:item.uid=item.gid=65532
            archive.addfile(item)
        for name,data in sorted(files.items()):
            item=tarfile.TarInfo(name);item.mode=0o644 if name.endswith('.crt') else 0o755;item.size=len(data)
            archive.addfile(item,io.BytesIO(data))
    return buffer.getvalue()


def runtime_files(data,provenance):
    """Copy only verified public runtime files; never extract archive paths."""
    result={}
    with tarfile.open(fileobj=io.BytesIO(data),mode='r:') as archive:
        def read(name,limit):
            path=PurePosixPath(name)
            if path.is_absolute() or '..' in path.parts:raise ValueError('Неверный путь в образе')
            item=archive.getmember(name)
            if not item.isfile() or item.size>limit:raise ValueError('Неверный файл образа')
            return archive.extractfile(item).read()
        manifest=json.loads(read('manifest.json',1024*1024))
        if not isinstance(manifest,list) or len(manifest)!=1:raise ValueError('Нужен один проверенный образ')
        entry=manifest[0];config=json.loads(read(entry['Config'],1024*1024))
        if config.get('architecture')!='amd64' or config.get('os')!='linux':raise ValueError('Нужен образ Linux AMD64')
        layers=entry['Layers'];digests=config['rootfs']['diff_ids']
        if len(layers)!=len(digests) or not 1<=len(layers)<=16:raise ValueError('Неверный список слоёв')
        for name,digest in zip(layers,digests):
            layer=read(name,64*1024*1024)
            if 'sha256:'+sha(layer)!=digest:raise ValueError('Повреждён слой образа')
            with tarfile.open(fileobj=io.BytesIO(layer),mode='r:') as contents:
                for item in contents:
                    path=PurePosixPath(item.name)
                    if path.is_absolute() or '..' in path.parts:raise ValueError('Неверный путь в слое')
                    if item.isdir():continue
                    normalized=str(path)
                    if normalized not in RUNTIME or not item.isfile() or item.size>64*1024*1024:
                        raise ValueError('Неожиданный файл в публичном образе')
                    filename,field=RUNTIME[normalized]
                    payload=contents.extractfile(item).read()
                    if sha(payload)!=provenance.get(field):raise ValueError('Контрольная сумма runtime не совпадает')
                    result[normalized]=payload
    if len(result)!=len(RUNTIME):raise ValueError('Неполный комплект runtime')
    return {'image/runtime.tar':runtime_tar(result)}


def build(source,output,*,expected_image_sha256=None):
    source=Path(source).resolve();output=Path(output).absolute()
    payload={}
    for name in PUBLIC:
        path=source/name
        if path.is_symlink() or not path.is_file():raise ValueError('Нужны исходные публичные файлы выпуска: '+name)
        payload[name]=path.read_bytes()
    provenance=json.loads(payload['IMAGE-PROVENANCE.json'])
    expected=expected_image_sha256 or IMAGE_SHA256
    if not expected or sha(payload[IMAGE])!=expected or provenance.get('image_archive_sha256')!=expected:
        raise ValueError('Образ отличается от проверенного выпуска; перепаковка остановлена')
    if provenance.get('agent_version')!=VERSION:raise ValueError('Версия образа не соответствует Compose-файлу')
    if provenance.get('includes_personal_configuration') is not False or provenance.get('includes_runtime_management_state') is not False:
        raise ValueError('Не подтверждено отсутствие персональных данных в образе')
    payload.update(runtime_files(payload[IMAGE],provenance))
    for name,template in TEMPLATES.items():
        payload[name]=(SOURCE/template).read_text('utf-8').replace('\r\n','\n').encode('utf-8')
    if b'192.168.1.102' in payload['docker-compose.yml']:raise ValueError('Compose содержит адрес конкретного NAS')
    payload['PACKAGING.json']=(json.dumps({'revision':'2026-12-14','image_unchanged':True,
        'version':VERSION,'image_sha256':expected,'directories':['config/','management/'],
        'installation':'offline Compose build from verified bundled runtime','build_context':'image/',
        'compose':'docker-compose.yml','bind_default':'0.0.0.0','bind_override':'AGENT_BIND_IP',
        'port_override':'AGENT_UI_PORT','permissions':'Single unprivileged container; named volumes initialized from image-owned directories'},indent=2)+'\n').encode()
    manifest=''.join(sha(data)+'  '+name+'\n' for name,data in sorted(payload.items()))
    payload['SHA256SUMS']=manifest.encode('ascii')
    output.mkdir(mode=0o700,parents=False,exist_ok=False)
    for folder in ('config','management'):(output/folder).mkdir(mode=0o700)
    (output/'image').mkdir(mode=0o755)
    for name,data in payload.items():(output/name).write_bytes(data)
    with zipfile.ZipFile(output/BUNDLE,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as archive:
        for folder,mode in (('config/',0o700),('management/',0o700),('image/',0o755)):
            info=zipfile.ZipInfo(folder,date_time=(2026,12,14,0,0,0));info.create_system=3
            info.external_attr=((stat.S_IFDIR|mode)<<16)|0x10
            archive.writestr(info,b'')
        for name,data in sorted(payload.items()):
            info=zipfile.ZipInfo(name,date_time=(2026,12,14,0,0,0));info.create_system=3
            info.external_attr=(stat.S_IFREG|(0o755 if name in ('prepare-folders.sh','image/private-agent','image/frpc') else 0o644))<<16
            info.compress_type=zipfile.ZIP_DEFLATED
            archive.writestr(info,data)
    # The inner manifest covers ZIP contents; the external one also covers ZIP.
    digest=sha((output/BUNDLE).read_bytes())
    (output/'SHA256SUMS').write_bytes((manifest+digest+'  '+BUNDLE+'\n').encode('ascii'))
    return {'zip_sha256':digest,'image_sha256':expected,'files':sorted(payload),'directories':['config/','management/']}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',type=Path,required=True,help='Публичные файлы уже проверенного выпуска')
    parser.add_argument('--output',type=Path,required=True,help='Новый каталог; существующий не перезаписывается')
    parser.add_argument('--expected-image-sha256',required=True,help='SHA-256 проверенного образа из сборки')
    args=parser.parse_args()
    print(json.dumps(build(args.input,args.output,expected_image_sha256=args.expected_image_sha256)))
