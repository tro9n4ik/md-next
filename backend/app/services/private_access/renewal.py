"""Bounded proof-of-possession for certificate renewal, including offline recovery."""
import base64
import hashlib
import hmac
import re
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from .pki import public_bytes

FIELDS={'agent_id','timestamp','nonce','certificate','signature','credential'}
ERRORS={
    'PNA_RENEW_AUTH':(403,'Продление не разрешено. Проверьте регистрацию агента.'),
    'PNA_RENEW_TIME':(400,'Проверьте время на NAS и сервере панели.'),
    'PNA_RENEW_REPLAY':(409,'Повтор запроса отклонён. Агент выполнит новый запрос.'),
    'PNA_RENEW_BUSY':(429,'Операция обслуживания уже выполняется. Агент повторит запрос.'),
    'PNA_RENEW_STATE':(503,'Автопродление не готово. Нужна управляемая серверная установка.'),
    'PNA_RENEW_SERVICES':(503,'Не удалось обновить частные службы. Предыдущее состояние сохранено.'),
}


class RenewalError(Exception):
    def __init__(self,code='PNA_RENEW_AUTH'):
        self.code=code;super().__init__(code)


def message(agent_id,timestamp,nonce):
    return ('MDNEXT-CERT-RENEW/1\n'+agent_id+'\n'+str(timestamp)+'\n'+nonce).encode('ascii')


def validate(value):
    if not isinstance(value,dict) or set(value)!=FIELDS:raise RenewalError()
    if not isinstance(value['agent_id'],str) or not re.fullmatch('[a-f0-9]{32}',value['agent_id']):raise RenewalError()
    if type(value['timestamp']) is not int or not 0<=value['timestamp']<=2**53:raise RenewalError()
    if not isinstance(value['nonce'],str) or not re.fullmatch('[a-f0-9]{48}',value['nonce']):raise RenewalError()
    if not isinstance(value['credential'],str) or not re.fullmatch('[A-Za-z0-9_-]{43,128}',value['credential']):raise RenewalError()
    if not isinstance(value['certificate'],str) or not 1<=len(value['certificate'])<=8192:raise RenewalError()
    if not isinstance(value['signature'],str) or not re.fullmatch('[A-Za-z0-9_-]{80,160}',value['signature']):raise RenewalError()
    return value


def verify(value,trusted_certificate,*,now):
    validate(value)
    if abs(now-value['timestamp'])>300:raise RenewalError('PNA_RENEW_TIME')
    try:
        supplied=x509.load_pem_x509_certificate(value['certificate'].encode('ascii'))
        trusted=x509.load_pem_x509_certificate(trusted_certificate)
        key=supplied.public_key()
        if not isinstance(key,ec.EllipticCurvePublicKey) or not isinstance(key.curve,ec.SECP256R1):raise ValueError()
        if not hmac.compare_digest(hashlib.sha256(public_bytes(key)).digest(),hashlib.sha256(public_bytes(trusted.public_key())).digest()):raise ValueError()
        names=supplied.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
        if len(names)!=1 or names[0].value!=value['agent_id']:raise ValueError()
        signature=base64.urlsafe_b64decode(value['signature']+'='*((-len(value['signature']))%4))
        key.verify(signature,message(value['agent_id'],value['timestamp'],value['nonce']),ec.ECDSA(hashes.SHA256()))
        return key
    except Exception:raise RenewalError() from None
