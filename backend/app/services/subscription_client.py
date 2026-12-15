"""Client hints affect representation only, never subscription permissions."""
from dataclasses import dataclass
import re
from urllib.parse import parse_qs, urlsplit


@dataclass(frozen=True)
class SubscriptionClient:
    family: str = 'unknown'
    version: str | None = None


def detect_client(user_agent: str) -> SubscriptionClient:
    # Karing advertises multiple compatible applications in the same header.
    # Match the actual leading product before compatibility tokens or browsers.
    product = user_agent.strip()[:4096]
    match = re.match(r'(?i)^(karing|happ|hiddifynext|hiddify|v2rayng|streisand|shadowrocket|sing-box|clashmeta|clash)(?:/([^\s;()]+))?(?:$|[\s;(/])', product)
    if not match:
        return SubscriptionClient()
    family = match[1].lower()
    if family == 'hiddifynext':
        family = 'hiddify'
    return SubscriptionClient(family, match[2])


def adapt_links(links: list[str], client: SubscriptionClient) -> list[str]:
    if client.family != 'karing':
        return list(links)
    def security(link):
        try:
            parsed = urlsplit(link)
            return parse_qs(parsed.query).get('security', [''])[0] if parsed.scheme == 'vless' else ''
        except ValueError:
            return ''
    # Some Karing cores strip the hybrid Reality key share. Prefer already
    # authorized TLS profiles; never synthesize or enable a disabled profile.
    tls = [link for link in links if security(link) == 'tls']
    if not tls:
        return list(links)
    return tls + [link for link in links if security(link) not in {'tls', 'reality'}]
