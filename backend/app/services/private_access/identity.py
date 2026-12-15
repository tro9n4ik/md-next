"""Private access identities shared by enrollment and live authorization."""
import hashlib
import ipaddress

VLESS = {'vless_reality_tcp', 'vless_xhttp_reality', 'vless_xhttp_tls'}


def source_ip(profile):
    try:
        value = ipaddress.ip_interface(profile.ip_address)
        if value.version == 4 and value.network.prefixlen == 32:
            return str(value.ip)
    except (ValueError, AttributeError, TypeError):
        pass
    return None


def supported(profile):
    return bool((profile.kind in VLESS and profile.uuid) or
                (profile.kind == 'awg' and profile.public_key and source_ip(profile)))


def fingerprint(profile):
    credential = (profile.public_key + '|' + (source_ip(profile) or '')) if profile.kind == 'awg' else (profile.uuid or '')
    return hashlib.sha256(credential.encode()).hexdigest()


def annotate(entry, profile):
    if profile.kind == 'awg':
        entry.update(kind='awg', source_ip=source_ip(profile))
    return entry
