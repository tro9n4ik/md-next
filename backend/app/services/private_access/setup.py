"""Shared, secret-free contract for the first Synology agent setup."""
import ipaddress
import json
from urllib.parse import urlsplit

DOWNLOAD_URL='https://github.com/tro9n4ik/md-next/releases/download/private-agent-synology-0.3.0-dev/md-next-private-agent-synology-amd64.zip'
CONTROL_PORT=17443
RELAY_PORT=17000
GATEWAY_PORT=17600
RESOURCE_PORTS=tuple(range(18000,18064))
FIELDS={'name','agent_address','resource_name','local_address','local_port','scheme'}
LAN=tuple(map(ipaddress.ip_network,('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16')))
MESSAGES={
    'PNA_INPUT':'Проверьте название, локальные IP-адреса, порт и протокол первого устройства.',
    'PNA_BUSY':'Другая операция обслуживания уже выполняется. Дождитесь её завершения.',
    'PNA_OCCUPIED':'На сервере уже есть другая настройка приватной сети. Автоматическая перезапись запрещена.',
    'PNA_BINDING':'Параметры отличаются от начатой настройки. Продолжите с сохранёнными параметрами.',
    'PNA_INTERRUPTED':'Подготовка прервана. Можно продолжить её с теми же параметрами; ключи сохраняются.',
    'PNA_DOMAIN':'В настройках сервера нужен основной HTTPS-домен панели без пути или нестандартного порта.',
    'PNA_DISABLED':'Приватные сети выключены либо панель изолирована для переезда.',
    'PNA_PORTS':'Порты 17000, 17443, 17600 или диапазон 18000–18063 заняты. Чужие службы не изменены.',
    'PNA_DOWNLOAD':'Не удалось получить или проверить официальный FRP 0.72.0. Повторите подготовку.',
    'PNA_PERMISSIONS':'Не удалось подготовить безопасные права доступа служб. Не выдавайте им права root вручную.',
    'PNA_FIREWALL':'Не удалось безопасно подготовить изоляцию портов. Чужие правила firewall не изменяются.',
    'PNA_SERVICES':'Службы приватной сети не прошли проверку. Рабочие VPN-службы не перезапускались.',
    'PNA_INTERNAL':'Подготовка не завершена. Проверьте указанный этап и повторите попытку.',
}
STAGES={'preflight':'Проверяем сервер и свободные порты.','download':'Проверяем и устанавливаем FRP.',
    'credentials':'Создаём персональные сертификаты и конфиг агента.','permissions':'Настраиваем отдельные службы и права.',
    'services':'Запускаем и проверяем серверную часть.','ready':'Сервер готов. Импортируйте персональный конфиг в агент на NAS.'}


class SetupError(RuntimeError):
    def __init__(self,code):
        self.code=code if code in MESSAGES else 'PNA_INTERNAL'
        super().__init__(MESSAGES[self.code])


def local_ip(value):
    try:
        ip=ipaddress.ip_address(value.strip())
        if ip.version!=4 or not any(ip in network for network in LAN) or ip.packed[-1] in (0,255):raise ValueError()
        return str(ip)
    except (AttributeError,ValueError):raise SetupError('PNA_INPUT') from None


def validate(value):
    if not isinstance(value,dict) or set(value)!=FIELDS:raise SetupError('PNA_INPUT')
    result=dict(value)
    for key in ('name','resource_name'):
        if not isinstance(result[key],str):raise SetupError('PNA_INPUT')
        result[key]=result[key].strip()
        if not 1<=len(result[key])<=80 or any(ord(c)<32 for c in result[key]):raise SetupError('PNA_INPUT')
    for key in ('agent_address','local_address'):result[key]=local_ip(result[key])
    if type(result['local_port']) is not int or not 1<=result['local_port']<=65535 or result['scheme'] not in ('http','https'):
        raise SetupError('PNA_INPUT')
    return result


def primary_url(value):
    try:
        u=urlsplit(value)
        if u.scheme!='https' or not u.hostname or u.username or u.password or u.query or u.fragment or u.path not in ('','/') or u.port not in (None,443):raise ValueError()
        hostname=u.hostname.encode('idna').decode('ascii').lower()
        import re
        if not re.fullmatch(r'(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?',hostname) or hostname.endswith(('.localhost','.local','.invalid')):raise ValueError()
        try:ipaddress.ip_address(hostname)
        except ValueError:pass
        else:raise ValueError()
        return 'https://'+hostname
    except (ValueError,UnicodeError,TypeError):raise SetupError('PNA_DOMAIN') from None


def agent_bundle(material):
    agent=material/'agent'
    return {'format':1,'config':json.loads((agent/'agent.json').read_text('utf-8')),
        'certificates':{'ca_pem':(agent/'ca.pem').read_text('ascii'),
            'certificate_pem':(agent/'agent.pem').read_text('ascii'),'private_key_pem':(agent/'agent.key').read_text('ascii')}}


def policies(parameters,bundle,*,database,registry):
    """The first device has no client grants; dynamic resources use fixed loopback ports."""
    parameters=validate(parameters)
    return {'revision':1,'enabled':True,'managed_setup':1,'database':str(database),'agent_registry':str(registry),
        'agent_id':bundle['config']['agent_id'],'gateway_port':GATEWAY_PORT,'principals':[],
        'resources':[{'id':1,'name':parameters['resource_name'],'domain':'device-1.private.invalid',
            'local_address':parameters['local_address'],'local_port':parameters['local_port'],'scheme':parameters['scheme'],
            'virtual_ip':'198.18.255.1','public_port':parameters['local_port'],'relay_port':RESOURCE_PORTS[0],
            'enabled':True,'client_ids':[]}]}
