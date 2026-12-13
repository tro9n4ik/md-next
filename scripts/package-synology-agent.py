"""Package an explicitly verified public image; never read runtime data."""
import argparse
import hashlib
import json
from pathlib import Path
import stat
import zipfile

ROOT=Path(__file__).resolve().parents[1]
SOURCE=ROOT/'experimental/private-network-agent'
IMAGE='md-next-private-agent-synology-amd64-image.tar'
BUNDLE='md-next-private-agent-synology-amd64.zip'
IMAGE_SHA256=None
VERSION='0.4.0'
PUBLIC=(IMAGE,'IMAGE-PROVENANCE.json','TEST-RESULTS.json','LICENSE-MD-Next','LICENSE-FRP','LICENSE-Go','LICENSE-certifi')
TEMPLATES={'docker-compose.yml':'docker-compose.yml','prepare-folders.sh':'prepare-folders.sh',
    '.env.example':'.env.example','README.ru.md':'SYNOLOGY-QUICKSTART.ru.md'}


def sha(data):return hashlib.sha256(data).hexdigest()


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
    for name,template in TEMPLATES.items():
        payload[name]=(SOURCE/template).read_text('utf-8').replace('\r\n','\n').encode('utf-8')
    if b'192.168.1.102' in payload['docker-compose.yml']:raise ValueError('Compose содержит адрес конкретного NAS')
    payload['PACKAGING.json']=(json.dumps({'revision':'2026-12-13','image_unchanged':True,
        'version':VERSION,'image_sha256':expected,'directories':['config/','management/'],
        'compose':'docker-compose.yml','bind_default':'0.0.0.0','bind_override':'AGENT_BIND_IP',
        'port_override':'AGENT_UI_PORT','permissions':'One-shot network-isolated prepare-storage service; only directory ownership/mode'},indent=2)+'\n').encode()
    manifest=''.join(sha(data)+'  '+name+'\n' for name,data in sorted(payload.items()))
    payload['SHA256SUMS']=manifest.encode('ascii')
    output.mkdir(mode=0o700,parents=False,exist_ok=False)
    for folder in ('config','management'):(output/folder).mkdir(mode=0o700)
    for name,data in payload.items():(output/name).write_bytes(data)
    with zipfile.ZipFile(output/BUNDLE,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as archive:
        for folder in ('config/','management/'):
            info=zipfile.ZipInfo(folder,date_time=(2026,12,13,0,0,0));info.create_system=3
            info.external_attr=((stat.S_IFDIR|0o700)<<16)|0x10
            archive.writestr(info,b'')
        for name,data in sorted(payload.items()):
            info=zipfile.ZipInfo(name,date_time=(2026,12,13,0,0,0));info.create_system=3
            info.external_attr=(stat.S_IFREG|(0o755 if name=='prepare-folders.sh' else 0o644))<<16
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
