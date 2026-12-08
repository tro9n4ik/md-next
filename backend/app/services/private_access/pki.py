"""Отдельная CA на агента для изолированного стенда FRP/mTLS."""
from datetime import datetime, timedelta, timezone
import ipaddress
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID


def key_bytes(key):
    return key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption())


def issue_pair(agent_id: str, server_names: tuple[str,...]) -> dict[str,bytes]:
    """Только offline bootstrap стенда; ключи возвращаются вызывающему, не логируются."""
    if len(agent_id)!=32 or any(c not in '0123456789abcdef' for c in agent_id):raise ValueError('Неверный ID агента')
    if not server_names:raise ValueError('Нужно имя сервера')
    now=datetime.now(timezone.utc)
    ca_key=ec.generate_private_key(ec.SECP256R1())
    ca_name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'MD-Next private '+agent_id)])
    ca=(x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name).public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=1))
        .not_valid_after(now+timedelta(days=30)).add_extension(x509.BasicConstraints(ca=True,path_length=0),True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()),False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),False)
        .add_extension(x509.KeyUsage(digital_signature=False,content_commitment=False,key_encipherment=False,
                                    data_encipherment=False,key_agreement=False,key_cert_sign=True,crl_sign=True,
                                    encipher_only=False,decipher_only=False),True)
        .sign(ca_key,hashes.SHA256()))
    result={'ca.pem':ca.public_bytes(serialization.Encoding.PEM)}
    for role,cn,usage in [('server',server_names[0],ExtendedKeyUsageOID.SERVER_AUTH),('agent',agent_id,ExtendedKeyUsageOID.CLIENT_AUTH)]:
        key=ec.generate_private_key(ec.SECP256R1())
        cert=(x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,cn)]))
              .issuer_name(ca_name).public_key(key.public_key()).serial_number(x509.random_serial_number())
              .not_valid_before(now-timedelta(minutes=1)).not_valid_after(now+timedelta(days=7))
              .add_extension(x509.BasicConstraints(ca=False,path_length=None),True)
              .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()),False)
              .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),False)
              .add_extension(x509.KeyUsage(digital_signature=True,content_commitment=False,key_encipherment=False,
                                          data_encipherment=False,key_agreement=False,key_cert_sign=False,crl_sign=False,
                                          encipher_only=False,decipher_only=False),True)
              .add_extension(x509.ExtendedKeyUsage([usage]),False))
        if role=='server':
            names=[]
            for name in server_names:
                try:names.append(x509.IPAddress(ipaddress.ip_address(name)))
                except ValueError:names.append(x509.DNSName(name))
            cert=cert.add_extension(x509.SubjectAlternativeName(names),False)
        result[role+'.pem']=cert.sign(ca_key,hashes.SHA256()).public_bytes(serialization.Encoding.PEM)
        result[role+'.key']=key_bytes(key)
    # CA key is deliberately not returned: stand credentials cannot mint more agents.
    return result
