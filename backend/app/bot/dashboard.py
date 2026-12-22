"""Главный экран владельца и быстрые переходы к штатным формам."""
from datetime import datetime, timedelta, timezone
from html import escape
from zoneinfo import ZoneInfo
import time

from sqlalchemy import select
from app.db.database import AsyncSessionLocal
from app.models.client import Client
from app.models.node import Node
from app.models.setting import Setting
from app.services.client_limits import limit_info, utc
from app.services.traffic_history import traffic_series
from .admin_catalog import OPERATIONS, SECTIONS
from .admin_compact import size

COMMANDS = {
    'menu': 'Сводка и быстрые действия', 'clients': 'Все клиенты',
    'new': 'Новая подписка', 'search': 'Найти клиента',
    'find': 'Найти действие · /find лимит', 'nodes': 'Узлы и переключение',
    'traffic': 'Трафик за день, неделю и месяц', 'warp': 'Управление WARP',
    'dns': 'Настройки DNS', 'routing': 'Правила маршрутизации',
    'events': 'Журнал событий', 'backups': 'Резервные копии',
    'diagnostics': 'Диагностика сервера', 'status': 'Состояние сервера',
    'admin': 'Все разделы панели', 'cancel': 'Отменить ввод',
}
ZONES = ('UTC', 'Europe/Kaliningrad', 'Europe/Moscow', 'Europe/Samara',
         'Asia/Yekaterinburg', 'Asia/Omsk', 'Asia/Krasnoyarsk', 'Asia/Irkutsk',
         'Asia/Yakutsk', 'Asia/Vladivostok', 'Asia/Magadan', 'Asia/Kamchatka')
ZONE_KEY = 'ops.runtime.bot.timezone'


async def zone(db):
    value = await db.get(Setting, ZONE_KEY)
    return value.value if value and value.value in ZONES else 'UTC'


def offset(name):
    return 'UTC' + datetime.now(ZoneInfo(name)).strftime('%z')[:3]


def recent(client, now):
    return bool(client.last_seen_at and now - timedelta(minutes=3) <= utc(client.last_seen_at) <= now)


async def overview():
    from app.services.node_monitor import read
    now = datetime.now(timezone.utc)
    async with AsyncSessionLocal() as db:
        tz = await zone(db)
        clients = (await db.scalars(select(Client))).all()
        nodes = (await db.scalars(select(Node).where(Node.is_enabled.is_(True)))).all()
        selected = await db.get(Setting, 'active_node_id')
        active = next((n for n in nodes if selected and str(n.id) == selected.value), None)
        warp = await read(db, f'runtime.recovery.{active.id}', {}) if active else {}
        today = (await traffic_series(db, tz, 'day', now))[-1]['total']
    enabled = sum(bool(limit_info(c, now)['access_allowed']) for c in clients)
    online = sum(recent(c, now) for c in clients)
    soon = sum(1 for c in clients if c.expires_at and now < utc(c.expires_at) <= now + timedelta(days=7))
    healthy = sum(n.status == 'healthy' for n in nodes)
    name = escape(active.name[:48]) if active else 'не выбран'
    if active and active.status != 'healthy':
        name += ' · нет связи'
    state = 'нет свежих данных'
    if 0 <= time.time() - warp.get('at', 0) <= 420:
        state = 'работает' if warp.get('ok') else 'проверка не прошла'
    return (
        f"<b>MD-Next</b>   ·   {now.astimezone(ZoneInfo(tz)):%H:%M} {offset(tz)}\n\n"
        f"👥 <b>Клиенты</b>   {enabled} из {len(clients)} с доступом\n"
        f"Активны за 3 мин · {online}   /   Срок до 7 дней · {soon}\n\n"
        f"🌐 <b>Узлы</b>   {healthy} из {len(nodes)} в сети\n"
        f"Выход · {name}\nWARP · {state}\n\n"
        f"📊 <b>Трафик сегодня</b>   {size(today) if today is not None else 'нет замеров'}"
    )


async def traffic(message, period):
    from .handlers import keyboard, show_screen
    periods = {'day': 'Дни', 'week': 'Недели', 'month': 'Месяцы'}
    if period not in periods:
        period = 'day'
    async with AsyncSessionLocal() as db:
        tz = await zone(db)
        points = (await traffic_series(db, tz, period))[-7:]
    peak = max(1, max(p['total'] or 0 for p in points))
    lines = []
    for p in reversed(points):
        v = p['total']
        date = datetime.fromisoformat(p['date']).strftime('%m.%Y' if period == 'month' else '%d.%m')
        width = max(1, round(9*v/peak)) if v else 0
        lines.append(f"{date}  {'█'*width}{'·'*(9-width)}  {size(v) if v is not None else '—'}")
    title = {'day':'Дни', 'week':'Недели с понедельника', 'month':'Месяцы'}[period]
    await show_screen(message, f'<b>📊 Трафик клиентов</b> · {offset(tz)}\n{title} · сначала новые\n\n<pre>' +
                      '\n'.join(lines) + '</pre>\n— нет замеров · текущий период ещё идёт',
                      keyboard([( ('✓ ' if k == period else '')+v, 'md:traffic:'+k) for k,v in periods.items()],
                               [('🕓 Часовой пояс','md:zones'),('Обновить','md:traffic:'+period)],
                               [('🏠 Главное меню','md:home')]), edit=True)

async def find(message, actor, query, page=0):
    from .admin_console import draw
    words = query.casefold().replace('ё','е').split()
    links = (
        ('Новая подписка', 'sub:new'), ('Поиск клиента', 'ops:search'),
        ('Срок истекает за неделю', 'ops:filter:soon'), ('Исчерпан лимит трафика', 'ops:filter:quota'),
        ('Активны за 3 минуты', 'ops:filter:recent'), ('Подписки на паузе', 'ops:filter:paused'),
        ('Трафик по дням', 'md:traffic:day'), ('Время и часовой пояс', 'md:zones'),
        ('Уведомления', 'md:inbox'), ('Открыть панель в браузере', 'md:go:panel'),
    )
    matches = [(title, 'direct', link) for title,link in links
               if all(word in title.casefold().replace('ё','е') for word in words)]
    for key, op in OPERATIONS.items():
        if key in {'node_control','node_command','restore'}:
            continue
        name = f'{SECTIONS[op.section]} {op.title} {key}'.casefold().replace('ё','е')
        if all(word in name for word in words):
            if key in {'node_toggle','active_node','node_delete'}:
                matches.append((op.title, 'section', ('nodes', 0)))
            else:
                matches.append((op.title, 'start', key))
    rows = [[item] for item in matches[page*7:page*7+7]]
    nav = []
    if page:
        nav.append(('← Назад', 'find', (query, page-1)))
    if len(matches) > (page+1)*7:
        nav.append(('Далее →', 'find', (query, page+1)))
    if nav:
        rows.append(nav)
    await draw(message, actor, '🔍 Поиск действий',
               f'Найдено · {len(matches)}\nВведите <code>/find DNS</code> или <code>/find узел</code>.', rows)


async def shortcut(message, actor, name, args=''):
    from . import admin_console, admin_tools, subscriptions
    from .handlers import show_screen, keyboard
    if name in SECTIONS:
        if name == 'clients':
            admin_tools.filters.pop(actor, None)
        await admin_console.section(message, actor, name)
    elif name == 'panel':
        await panel(message)
    elif name == 'admin':
        await admin_console.home(message, actor)
    elif name == 'events':
        from .admin_compact import open_view
        await open_view(admin_console, message, actor, 'events')
    elif name == 'new':
        await subscriptions.start(message, actor)
    elif name == 'search':
        if args:
            admin_tools.filters[actor] = dict(q=args[:100], filter='all', expires=time.monotonic()+1800)
            await admin_tools.client_list(message, actor)
        else:
            admin_tools.inputs[(actor,message.chat.id)] = dict(kind='search', expires=time.monotonic()+300)
            await show_screen(message,'Введите имя, номер клиента, телефон или почту.',
                              keyboard([('Отмена','md:home')]),edit=True)
    elif name == 'find':
        await find(message, actor, args[:60])
    elif name == 'zones':
        keys = [(offset(z),f'md:zone:{i}') for i,z in enumerate(ZONES)]
        await show_screen(message,'<b>Часовой пояс бота</b>\nВыберите смещение как в браузере. От него зависит начало суток.',
                          keyboard(*(keys[i:i+3] for i in range(0,len(keys),3)),[('← Трафик','md:traffic:day')]),edit=True)
    elif name == 'zone' and args in {str(i) for i in range(len(ZONES))}:
        async with AsyncSessionLocal() as db:
            await db.merge(Setting(key=ZONE_KEY, value=ZONES[int(args)]))
            await db.commit()
        await traffic(message, 'day')
    elif name == 'traffic':
        await traffic(message, args)
    else:
        await show_screen(message,'Кнопка устарела. Откройте /menu.',keyboard([('Меню','md:home')]),edit=True)


async def panel(message):
    import os
    from urllib.parse import urlsplit
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
    from .handlers import show_screen, back_menu
    root = os.getenv('PANEL_PUBLIC_URL', '').rstrip('/')
    parsed = urlsplit(root)
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password
            or parsed.path or parsed.query or parsed.fragment):
        return await show_screen(message, 'Укажите HTTPS-адрес панели в настройках.', back_menu(), edit=True)
    links = (('Обзор',''), ('Клиенты','clients'), ('Узлы','nodes'), ('Протоколы','protocols'),
             ('DNS','dns'), ('Маршруты','routing'), ('WARP','warp'), ('Обход БС','bypass'),
             ('Приватные сети','private-networks'), ('Справка','wiki'), ('Настройки','settings'),
             ('Администраторы','settings/users'), ('Уведомления','settings/telegram'),
             ('Заглушка','settings/placeholder'), ('Диагностика','settings/diagnostics'),
             ('История узлов','settings/history'), ('События','settings/events'),
             ('Копии','settings/backups'), ('Обновления','settings/update'),
             ('Переезд','settings/migration'), ('Учётная запись','settings/account'))
    buttons = [InlineKeyboardButton(text=name, url=root+'/#/'+path) for name,path in links]
    rows = [buttons[i:i+2] for i in range(0,len(buttons),2)]
    rows.append([InlineKeyboardButton(text='🏠 Главное меню',callback_data='md:home')])
    await show_screen(message, '<b>Открыть в браузере</b>\nДля доступа потребуется вход в панель.',
                      InlineKeyboardMarkup(inline_keyboard=rows), edit=True)


async def node_card(message, actor, node_id, page, check=False):
    from . import admin_console as console, admin_api as api
    node = await api.call(actor,message.chat.id,'node',{'node_id':node_id})
    base = f'/api/v1/node-insights/{int(node_id)}'
    data = await api.request(actor,message.chat.id,'GET',base+'/metrics?hours=24')
    samples = [p for p in data if p.get('up') is not None and p.get('down') is not None]
    total = sum(p['up']+p['down'] for p in samples)
    lines = ['Трафик за 24 ч · ' + (size(total) if samples else 'нет замеров')]
    if check:
        result = await api.request(actor,message.chat.id,'POST',base+'/check')
        egress = result.get('egress')
        warp = result.get('warp')
        lines.extend(['Порт · '+(str(result['latency'])+' мс' if result['connected'] else 'нет связи'),
                      'Выход VPN · '+('нет замера' if not egress else 'работает' if egress[0] else 'ошибка'),
                      'WARP · '+('нет замера' if not warp else 'работает' if warp.get('ok') else 'ошибка')])
    else:
        lines.append('Задержка · '+(str(node['ping_ms'])+' мс' if node.get('ping_ms') is not None else 'нет замера'))
    rows = [[('Проверить VPN и WARP','inspect_node',(node_id,page,True))],
            [('← Узлы','nodes_list',page),('Обновить','inspect_node',(node_id,page,False))]]
    await console.draw(message,actor,console.node_label(node),'\n'.join(lines),rows)
