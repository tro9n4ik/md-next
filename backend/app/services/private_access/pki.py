"""Per-agent PKI. Issuer keys are returned only for root-managed enrollment."""
from datetime import datetime,timedelta,timezone
import ipaddress
from cryptography import x509
from cryptography.hazmat.primitives import hashes,serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID,ExtendedKeyUsageOID

CLIENT_DAYS=90
SERVER_DAYS=365
CA_DAYS=3650
RENEW_BEFORE_DAYS=30


def key_bytes(key):
    return key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption())


def public_bytes(key):
    return key.public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)


def create_authority(agent_id,*,now=None):
    if len(agent_id)!=32 or any(c not in '0123456789abcdef' for c in agent_id):raise ValueError('Неверный ID агента')
    now=now or datetime.now(timezone.utc)
    key=ec.generate_private_key(ec.SECP256R1())
    name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'MD-Next private '+agent_id)])
    cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=5)).not_valid_after(now+timedelta(days=CA_DAYS))
        .add_extension(x509.BasicConstraints(ca=True,path_length=0),True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()),False)
        .add_extension(x509.KeyUsage(digital_signature=False,content_commitment=False,key_encipherment=False,data_encipherment=False,
            key_agreement=False,key_cert_sign=True,crl_sign=True,encipher_only=False,decipher_only=False),True)
        .sign(key,hashes.SHA256()))
    return cert,key


def issue_certificate(authority,key,public_key,common_name,*,server_names=(),now=None):
    now=now or datetime.now(timezone.utc)
    if public_bytes(authority.public_key())!=public_bytes(key.public_key()):raise ValueError('Ключ центра не соответствует сертификату')
    days=SERVER_DAYS if server_names else CLIENT_DAYS
    deadline=min(now+timedelta(days=days),authority.not_valid_after_utc)
    if deadline<now+timedelta(days=RENEW_BEFORE_DAYS):raise ValueError('Нужно заменить центр сертификации')
    builder=(x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,common_name)]))
        .issuer_name(authority.subject).public_key(public_key).serial_number(x509.random_serial_number())
        .not_valid_before(now-timedelta(minutes=5)).not_valid_after(deadline)
        .add_extension(x509.BasicConstraints(ca=False,path_length=None),True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(public_key),False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(key.public_key()),False)
        .add_extension(x509.KeyUsage(digital_signature=True,content_commitment=False,key_encipherment=False,data_encipherment=False,
            key_agreement=False,key_cert_sign=False,crl_sign=False,encipher_only=False,decipher_only=False),True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH if server_names else ExtendedKeyUsageOID.CLIENT_AUTH]),False))
    if server_names:
        names=[]
        for value in server_names:
            try:names.append(x509.IPAddress(ipaddress.ip_address(value)))
            except ValueError:names.append(x509.DNSName(value))
        builder=builder.add_extension(x509.SubjectAlternativeName(names),False)
    return builder.sign(key,hashes.SHA256())


def issue_pair(agent_id: str,server_names: tuple[str,...],*,retain_issuer=False,now=None) -> dict[str,bytes]:
    if not server_names:raise ValueError('Нужно имя сервера')
    now=now or datetime.now(timezone.utc)
    ca,ca_key=create_authority(agent_id,now=now)
    result={'ca.pem':ca.public_bytes(serialization.Encoding.PEM)}
    for role,cn,names in (('server',server_names[0],server_names),('agent',agent_id,())):
        key=ec.generate_private_key(ec.SECP256R1())
        cert=issue_certificate(ca,ca_key,key.public_key(),cn,server_names=names,now=now)
        result[role+'.pem']=cert.public_bytes(serialization.Encoding.PEM);result[role+'.key']=key_bytes(key)
    if retain_issuer:result['ca.key']=key_bytes(ca_key)
    return result
