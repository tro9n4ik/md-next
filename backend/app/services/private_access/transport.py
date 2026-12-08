"""Конфигурация отдельного FRP relay. Никаких публичных портов ресурсов."""
from dataclasses import dataclass
import ipaddress
import re

from .policy import Resource

FRP_VERSION = '0.72.0'


@dataclass(frozen=True)
class Binding:
    resource: Resource
    relay_port: int


def server_config(*, control_port: int, bindings: tuple[Binding,...], token: str,
                  certificate: str, private_key: str, agent_ca: str,
                  bind_address: str='127.0.0.1') -> dict:
    """Один relay на агента, отдельные CA и token. Доступ извне включается явно."""
    ipaddress.ip_address(bind_address)
    if not 1024<=control_port<=65535 or not re.fullmatch(r'[A-Za-z0-9_-]{43,128}',token):
        raise ValueError('Недопустимый порт или токен relay')
    ports=[b.relay_port for b in bindings]
    if not ports or len(ports)!=len(set(ports)) or control_port in ports:
        raise ValueError('Нужны уникальные порты ресурсов')
    if len({b.resource.agent_id for b in bindings})!=1:
        raise ValueError('Разные агенты требуют отдельных relay')
    if any(not 1024<=port<=65535 for port in ports):raise ValueError('Недопустимый порт ресурса')
    if not all((certificate,private_key,agent_ca)):raise ValueError('Взаимный TLS обязателен')
    return {'bindAddr':bind_address,'bindPort':control_port,'proxyBindAddr':'127.0.0.1',
            'auth':{'method':'token','token':token,'additionalScopes':['HeartBeats','NewWorkConns']},
            'transport':{'tls':{'force':True,'certFile':certificate,'keyFile':private_key,'trustedCaFile':agent_ca},
                         'maxPoolCount':1},
            'allowPorts':[{'single':p} for p in ports],'maxPortsPerClient':len(ports),
            'detailedErrorsToClient':False,'log':{'to':'console','level':'error'}}


def fixed_outbounds(bindings: tuple[Binding,...]) -> list[dict]:
    """Freedom redirect игнорирует запрошенный адрес и фиксирует назначение."""
    return [{'tag':f'private-resource-{b.resource.id}','protocol':'freedom',
             'settings':{'redirect':f'127.0.0.1:{b.relay_port}'}} for b in bindings]
