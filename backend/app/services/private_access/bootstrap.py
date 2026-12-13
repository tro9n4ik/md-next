"""Offline комплект одного домашнего агента. Рабочую панель не изменяет."""
import json
from pathlib import Path, PurePosixPath
import secrets
import shutil
import time
from urllib.parse import urlsplit

from .pki import issue_pair
from .policy import Resource
from .registration import Registry
from .transport import Binding, fixed_outbounds, server_config


def prepare(output: Path, *, primary_url: str, targets: list[dict], control_port: int=17443,
            relay_control_port: int=17000, first_resource_port: int=18000,retain_issuer: bool=False) -> Path:
    """В этом MVP единственный endpoint — основной сервер, выбора выходной ноды нет."""
    u=urlsplit(primary_url)
    if (u.scheme!='https' or not u.hostname or u.username or u.password or u.query or u.fragment
            or u.path not in ('','/') or u.port not in (None,443)):
        raise ValueError('Нужен основной HTTPS-домен панели без пути, учётных данных и нестандартного порта')
    if not 1024<=control_port<=65535 or not 1<=len(targets)<=128:
        raise ValueError('Недопустимый порт управления или количество ресурсов')
    resources=tuple(Resource(i,1,domain=t['domain'],address=t['address'],port=t['port'],
                             protocol=t['protocol']) for i,t in enumerate(targets,1))
    if len({r.domain for r in resources})!=len(resources):raise ValueError('Домены должны быть уникальны')
    bindings=tuple(Binding(r,first_resource_port+i) for i,r in enumerate(resources))
    if control_port in {relay_control_port,*(b.relay_port for b in bindings)}:raise ValueError('Конфликт портов')
    hostname=u.hostname
    # Validate all relay limits before creating files or consuming a token.
    server_root=PurePosixPath('/etc/md-next-private-relay')
    tunnel_token=secrets.token_urlsafe(48)
    relay=server_config(control_port=relay_control_port,bindings=bindings,token=tunnel_token,
        certificate=str(server_root/'server.pem'),private_key=str(server_root/'server.key'),
        agent_ca=str(server_root/'ca.pem'),bind_address='0.0.0.0')
    output=Path(output).absolute()
    output.mkdir(mode=0o700,parents=False,exist_ok=False)
    try:
        agent_dir=output/'agent';server_dir=output/'server'
        agent_dir.mkdir(mode=0o700);server_dir.mkdir(mode=0o700)
        registry=Registry(server_dir/'registry.db')
        now=time.time()
        identity,credential=registry.enroll(registry.invite(now=now),'Домашняя сеть',now=now)
        pair=issue_pair(identity,(hostname,),retain_issuer=retain_issuer)
        def write(path,data):
            with path.open('xb') as f:f.write(data)
            path.chmod(0o600)
        def write_json(path,value):write(path,json.dumps(value,ensure_ascii=False,indent=2).encode())
        for name in ('agent.pem','agent.key','ca.pem'):write(agent_dir/name,pair[name])
        for name in ('server.pem','server.key','ca.pem'):write(server_dir/name,pair[name])
        if retain_issuer:write(server_dir/'ca.key',pair['ca.key'])
        (server_dir/'registry.db').chmod(0o600)
        authority=f'[{hostname}]' if ':' in hostname else hostname
        local={'control_url':f'https://{authority}:{control_port}/v1/config',
            'agent_id':identity,'credential':credential,'ca_file':'/etc/md-next-private/ca.pem',
            'cert_file':'/etc/md-next-private/agent.pem','key_file':'/etc/md-next-private/agent.key',
            'frpc':'/usr/local/lib/md-next-private/frpc','relay_host':hostname,'relay_port':relay_control_port,
            'relay_name':hostname,'tunnel_token':tunnel_token,
            'allowed':[{'address':r.address,'port':r.port} for r in resources]}
        write_json(agent_dir/'agent.json',local)
        write_json(server_dir/'frps.json',relay)
        write_json(server_dir/'control.json',{'agent_id':identity,'bind_address':'0.0.0.0','port':control_port,
            'registry':str(server_root/'registry.db'),'certificate':str(server_root/'server.pem'),
            'private_key':str(server_root/'server.key'),'agent_ca':str(server_root/'ca.pem'),
            'snapshot':{'revision':1,'lease_seconds':20,'resources':[
                {'id':b.resource.id,'address':b.resource.address,'port':b.resource.port,'relay_port':b.relay_port}
                for b in bindings]}})
        write_json(server_dir/'xray-outbounds.json',fixed_outbounds(bindings))
        write(output/'README.txt',('СЕКРЕТНЫЙ КОМПЛЕКТ. Не публиковать и не отправлять целиком домашнему агенту.\n'
             'На домашний сервер переносится только каталог agent. Серверные ключи остаются на основном сервере.\n'
             'Маршрут: VPN-клиент → основной сервер → домашний агент. Выходные ноды не участвуют.\n'
             'Это экспериментальный комплект. Серверный ACL-шлюз и настройка интеграции устанавливаются отдельно.\n'
             'Сертификат агента действует 90 дней; автоматическое продление требует новой панели и агента 0.4.\n').encode())
        return output
    except Exception:
        shutil.rmtree(output)
        raise


def main():
    import argparse
    parser=argparse.ArgumentParser(description='Создать отдельный экспериментальный комплект домашнего агента')
    parser.add_argument('--primary-url',required=True)
    parser.add_argument('--resources',type=Path,required=True,help='JSON-массив domain/address/port/protocol')
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    prepare(args.output,primary_url=args.primary_url,targets=json.loads(args.resources.read_text('utf-8')))
    print('Комплект создан; секреты не выводятся. Передайте домой только каталог agent.')


if __name__=='__main__':main()
