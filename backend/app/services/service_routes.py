"""Назначения сервисов не зависят от переключения активной ноды."""
import json

from app.services.client_exit import selectable
from app.services.warp_presets import list_presets

KEY = "routing.services.v1"
YOUTUBE_KEY = "routing.youtube.prefer_ru"


def youtube_rules(active_tag, regional):
    domains = SERVICES["youtube"][1]
    return [
        {"type": "field", "domain": ["domain:googlevideo.com"], "outboundTag": active_tag},
        {"type": "field", "domain": ["domain:" + d for d in domains if d != "googlevideo.com"],
         "outboundTag": "youtube-ru" if regional else active_tag},
    ]

# Сначала узкие исключения YouTube, затем общие домены Google.
SERVICES = {
    "youtube": ("YouTube", [
        "youtube.com", "youtu.be", "youtube-nocookie.com", "googlevideo.com",
        "ytimg.com", "youtubei.googleapis.com", "youtube.googleapis.com",
        "youtubeembeddedplayer.googleapis.com", "yt3.ggpht.com",
        "yt3.googleusercontent.com",
    ]),
    **{p.key: (p.title, p.domains) for p in list_presets()},
}


def decode_routes(value):
    routes = json.loads(value)
    if not isinstance(routes, dict) or not routes.keys() <= SERVICES.keys():
        raise ValueError("Некорректный список сервисов")
    return routes


def service_rules(routes, nodes, warp_enabled):
    rules = []
    for key, (_, domains) in SERVICES.items():
        target = routes.get(key)
        if target is None:
            continue
        if target == "warp":
            tag = "warp" if warp_enabled else "block"
        elif target == "direct":
            tag = "direct"
        elif isinstance(target, str) and target.startswith("node-") and target[5:].isdigit():
            node = nodes.get(int(target[5:]))
            tag = target if node and selectable(node) and target == f"node-{node.id}" else "block"
        else:
            raise ValueError("Некорректный выход сервиса")
        rules.append({"type": "field", "domain": ["domain:" + d for d in domains], "outboundTag": tag})
    return rules
