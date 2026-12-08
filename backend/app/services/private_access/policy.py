"""Проверка разрешений без зависимости от транспорта и базы данных."""
from dataclasses import dataclass
from ipaddress import ip_address, ip_network
import re

LAN = tuple(map(ip_network, ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16','fc00::/7')))
PROTOCOLS = frozenset({'http','https','tcp','websocket'})


def domain_name(value: str) -> str:
    value = value.rstrip('.').lower().encode('idna').decode('ascii')
    if len(value)>253 or '.' not in value or any(not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?',part) for part in value.split('.')):
        raise ValueError('Нужен точный домен без маски, схемы и порта')
    return value


@dataclass(frozen=True)
class Resource:
    id: int
    agent_id: int
    domain: str
    address: str
    port: int
    protocol: str
    node_ids: frozenset[int] = frozenset()
    enabled: bool = True

    def __post_init__(self):
        address = ip_address(self.address)
        if not any(address in net for net in LAN if address.version == net.version):
            raise ValueError('Разрешён только явный локальный IP, без DNS и loopback')
        if address.version == 4 and str(address).split('.')[-1] in {'0','255'}:
            raise ValueError('Сетевые и широковещательные адреса не разрешены в MVP')
        if not 1<=self.port<=65535 or self.protocol not in PROTOCOLS:
            raise ValueError('Недопустимый порт или протокол; UDP пока запрещён')
        if self.id<=0 or self.agent_id<=0:raise ValueError('Недопустимый идентификатор')
        object.__setattr__(self,'domain',domain_name(self.domain))
        object.__setattr__(self,'address',str(address))


@dataclass(frozen=True)
class Principal:
    client_id: int
    group_id: int | None
    profile_kind: str
    email: str
    inbound_tag: str
    active: bool = True


@dataclass(frozen=True)
class Grant:
    resource_id: int
    client_id: int | None = None
    group_id: int | None = None

    def __post_init__(self):
        if (self.client_id is None)==(self.group_id is None):
            raise ValueError('Разрешение назначается клиенту либо группе')


def identifiable(principal: Principal) -> bool:
    # Начальный стенд допускает только собственные VLESS-профили на входе,
    # где сервер сохранил аутентифицированный email. Межнодовый uplink не подходит.
    return bool(principal.active and principal.client_id>0 and principal.email
                and principal.profile_kind.startswith('vless_') and principal.inbound_tag)


def allowed(principal: Principal, resource: Resource, grants: tuple[Grant,...], *,
            node_id: int, revision: int, applied_revision: int, lease_deadline: float,
            now: float, agent_connected: bool) -> bool:
    if not (identifiable(principal) and resource.enabled and agent_connected
            and revision>0 and applied_revision==revision and lease_deadline>now
            and node_id in resource.node_ids):return False
    return any(g.resource_id==resource.id and
               ((g.client_id is not None and g.client_id==principal.client_id) or
                (g.group_id is not None and g.group_id==principal.group_id)) for g in grants)


def compile_rules(resources: tuple[Resource,...], principals: tuple[Principal,...],
                  grants: tuple[Grant,...], *, node_id: int, revision: int,
                  applied_revision: int, lease_deadline: float, now: float,
                  connected_agents: frozenset[int]) -> list[dict]:
    """Фрагмент для установки ПЕРЕД общими правилами. Сам по себе не активирует доступ.

    На входе должны быть реальные записи профилей из БД, а не поля клиента HTTP.
    Выход private-resource-N обязан вести на фиксированный loopback-порт FRP.
    Истечение lease должно отдельно снимать конфигурацию и закрывать соединения.
    """
    if len({r.domain for r in resources})!=len(resources) or len({r.id for r in resources})!=len(resources):
        raise ValueError('Ресурсы и домены должны быть уникальны')
    identities=[(p.inbound_tag,p.email) for p in principals if identifiable(p)]
    if len(set(identities))!=len(identities):raise ValueError('Неоднозначная VPN-идентичность')
    rules=[]
    for r in resources:
        for p in principals:
            if allowed(p,r,grants,node_id=node_id,revision=revision,applied_revision=applied_revision,
                       lease_deadline=lease_deadline,now=now,agent_connected=r.agent_id in connected_agents):
                rules.append({'type':'field','inboundTag':[p.inbound_tag],'user':[p.email],
                              'domain':['full:'+r.domain],'port':str(r.port),'network':'tcp',
                              'outboundTag':f'private-resource-{r.id}'})
    # Домены блокируются для остальных пользователей, портов и протоколов.
    if resources:
        rules.append({'type':'field','domain':['full:'+r.domain for r in resources],'outboundTag':'block'})
    # Прямые обращения к LAN не должны попадать в обычный direct/WARP/uplink.
    rules.append({'type':'field','ip':[str(net) for net in LAN]+['127.0.0.0/8','::1/128','169.254.0.0/16','fe80::/10'],
                  'outboundTag':'block'})
    return rules
