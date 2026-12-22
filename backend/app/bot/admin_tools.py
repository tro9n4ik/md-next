"""Admin search, confirmed subscription actions, templates and diagnostics."""
import json
import secrets
import time
from datetime import datetime,timedelta,timezone
from html import escape
from aiogram import F
from aiogram.filters import Command
from aiogram.types import BufferedInputFile
from aiogram.types import Message
from sqlalchemy import select
from app.db.database import AsyncSessionLocal
from app.models.client import Client
from app.services.client_limits import limit_info,utc

pending={}
inputs={}
filters={}
diagnostic_reports={}
diagnostic_running=set()


def fingerprint(client):
    return (bool(client.is_active),str(client.expires_at),int(client.monthly_traffic_limit or 0),int(client.cdn_monthly_traffic_limit or 0),client.name,client.phone,client.email)


def clean():
    for mapping in (pending,inputs,filters,diagnostic_reports):
        for key,value in list(mapping.items()):
            if value['expires']<time.monotonic(): mapping.pop(key,None)


async def client_list(message,actor,page=0):
    from .handlers import keyboard,show_screen
    clean();state=filters.get(actor,{'q':'','filter':'all'})
    async with AsyncSessionLocal() as db:
        clients=(await db.execute(select(Client).order_by(Client.id.desc()))).scalars().all()
    now=datetime.now(timezone.utc);q=state.get('q','').casefold();kind=state.get('filter','all')
    clients=[c for c in clients if q.lstrip('#№') == str(c.id) or q in ' '.join([c.name,c.phone or '',c.email or '']).casefold()]
    if kind=='recent':
        from .dashboard import recent
        clients=[c for c in clients if recent(c,now)]
    elif kind=='soon': clients=[c for c in clients if c.expires_at and now<utc(c.expires_at)<=now+timedelta(days=7)]
    elif kind=='quota': clients=[c for c in clients if (info:=limit_info(c))['blocked_reason']=='monthly_quota' or info['cdn_quota_exhausted']]
    elif kind=='paused': clients=[c for c in clients if not c.is_active]
    from . import admin_compact,admin_console
    await admin_compact.client_list(admin_console,message,actor,clients,page,q)


async def detail(message,client_id):
    from .subscriptions import detail as card
    return await card(message,client_id)


async def prepare(message,actor,client_id,payload,label):
    from .handlers import keyboard,show_screen
    clean()
    async with AsyncSessionLocal() as db:
        client=await db.get(Client,client_id)
        if not client: raise ValueError('Клиент не найден')
        profile_state=await current_profile_state(db,client_id,payload.get('profiles',{}))
    for token,v in list(pending.items()):
        if (v['chat'],v['message'])==(message.chat.id,message.message_id): pending.pop(token,None)
    token=secrets.token_hex(8)
    pending[token]={'actor':actor,'chat':message.chat.id,'message':message.message_id,'id':client_id,'payload':payload,'state':fingerprint(client),'profile_state':profile_state,'expires':time.monotonic()+120}
    screen=await show_screen(message,f'<b>{escape(client.name)}</b>\n\n{escape(label)}\nПодтвердите изменение.',keyboard([('✅ Применить','ops:confirm:'+token)],[('Отмена',f'ops:detail:{client_id}')]),edit=True)
    if isinstance(getattr(screen,'message_id',None),int):
        pending[token]['message']=screen.message_id
        for old,value in list(pending.items()):
            if old!=token and (value['chat'],value['message'])==(message.chat.id,screen.message_id):pending.pop(old,None)


async def current_profile_state(db,client_id,kinds):
    if not kinds:return {}
    from app.api.clients import get_client_profiles
    data=await get_client_profiles(client_id,db)
    selected={p['kind']:(p['is_enabled'],p['available']) for p in data['access'] if p['kind'] in kinds}
    if len(selected)!=len(kinds):raise ValueError('Неизвестный профиль')
    return selected


async def profile_menu(message,client_id):
    from app.api.clients import get_client_profiles
    from .handlers import keyboard,show_screen
    async with AsyncSessionLocal() as db:data=await get_client_profiles(client_id,db)
    rows=[]
    for p in data['access']:
        if not p['available']:
            continue
        else:
            rows.append([(('✅ ' if p['is_enabled'] else '⛔ ')+p['label'],f"ops:profile:{client_id}:{p['kind']}:{int(not p['is_enabled'])}")])
    rows.append([('⏸ Приостановить подписку' if data['client']['is_active'] else '▶️ Включить подписку',f'ops:toggle:{client_id}')])
    rows.append([('← Карточка',f'ops:detail:{client_id}')])
    status={None:'Подписка доступна','disabled':'Подписка приостановлена','expired':'Срок подписки истёк','monthly_quota':'Лимит подписки исчерпан'}.get(data['client']['blocked_reason'],'Подписка недоступна')
    await show_screen(message,f"<b>{escape(data['client']['name'])} · профили</b>\n{status}",keyboard(*rows),edit=True)


async def diagnosis(message,actor=None,*,edit=False):
    from app.services.diagnostics import run_diagnostics
    from .handlers import keyboard,show_screen
    actor=actor if actor is not None else message.from_user.id
    clean();key=(actor,message.chat.id)
    if key in diagnostic_running:return
    diagnostic_running.add(key)
    try:
        screen=await show_screen(message,'<b>🩺 Диагностика</b>\n\nПроверяю сервер. Это может занять около минуты.',None,edit=edit)
        if isinstance(screen,Message):message=screen
        async with AsyncSessionLocal() as db:report=await run_diagnostics(db)
        for token,value in list(diagnostic_reports.items()):
            if (value['actor'],value['chat'])==key:diagnostic_reports.pop(token,None)
        token=secrets.token_hex(8)
        diagnostic_reports[token]={'actor':actor,'chat':message.chat.id,'report':report,'expires':time.monotonic()+600}
        lines=[('✅' if c['ok'] else '⚪' if c['ok'] is None else '❌')+' <b>'+escape(c['name'][:80])+'</b>\n'+escape(c['detail'][:180]) for c in report['checks'][:12]]
        await show_screen(message,'<b>🩺 Диагностика завершена</b>\n\n'+'\n\n'.join(lines)+'\n\n'+escape(report['notice'][:400]),keyboard(
            [('🔄 Проверить снова','ops:diagnostics')],[('📄 Скачать отчёт','ops:diag_file:'+token)],[('🏠 Главное меню','md:home')]),edit=True)
    except Exception:
        await show_screen(message,'<b>🩺 Диагностика</b>\n\nПроверка не завершилась. Попробуйте снова или откройте журнал панели.',keyboard(
            [('🔄 Повторить','ops:diagnostics')],[('🏠 Главное меню','md:home')]),edit=True)
    finally:diagnostic_running.discard(key)


async def callback(callback):
    from .handlers import keyboard,show_screen
    from . import subscriptions
    clean();action=callback.data.removeprefix('ops:');actor=callback.from_user.id
    await callback.answer()
    if not action.startswith('confirm:'):
        for token,v in list(pending.items()):
            if (v['chat'],v['message'])==(callback.message.chat.id,callback.message.message_id): pending.pop(token,None)
    inputs.pop((actor,callback.message.chat.id),None)
    subscriptions.drafts.pop((actor,callback.message.chat.id),None)
    try:
        if action=='diagnostics': await diagnosis(callback.message,actor,edit=True);return
        if action.startswith('diag_file:'):
            saved=diagnostic_reports.get(action.split(':',1)[1])
            if not saved or (saved['actor'],saved['chat'])!=(actor,callback.message.chat.id):
                raise ValueError('Отчёт устарел. Запустите диагностику снова.')
            sent=await callback.message.answer_document(BufferedInputFile(json.dumps(saved['report'],ensure_ascii=False,indent=2).encode(),filename='diagnostics.json'),reply_markup=keyboard([('← Меню','md:home')]))
            from .chat_screen import remember_attachment
            await remember_attachment(callback.message,sent)
            return
        if action=='templates':
            from app.services.templates import get_templates
            async with AsyncSessionLocal() as db: templates=await get_templates(db)
            rows=[[(t.name,'ops:template:'+t.id)] for t in templates]
            await show_screen(callback.message,'<b>Создать по шаблону</b>\nШаблоны настраиваются в панели.',keyboard(*rows,[('🏠 Меню','md:home')]),edit=True);return
        if action.startswith('template:'):
            from app.services.templates import get_templates
            async with AsyncSessionLocal() as db: templates=await get_templates(db)
            chosen=next((t for t in templates if t.id==action.split(':')[1]),None)
            if not chosen: raise ValueError('Шаблон больше не существует')
            await subscriptions.start(callback.message,actor,edit=True,values={'subscription_period':chosen.period,'monthly_traffic_limit':chosen.monthly_traffic_limit,'_template':True})
            return
        if action=='search':
            inputs[(actor,callback.message.chat.id)]={'kind':'search','expires':time.monotonic()+300}
            await show_screen(callback.message,'Отправьте имя, номер клиента, телефон или почту. /cancel отменяет ввод.',keyboard([('Отмена','ops:list:0')]),edit=True);return
        if action=='filters':
            await show_screen(callback.message,'<b>Фильтр</b>',keyboard(
                [('Все','ops:filter:all'),('Активны за 3 мин','ops:filter:recent')],
                [('Истекают за неделю','ops:filter:soon')],
                [('Лимит','ops:filter:quota'),('Пауза','ops:filter:paused')],
                [('← Подписки','ops:list:0')]),edit=True);return
        if action.startswith('filter:'):
            filters[actor]={'filter':action.split(':')[1],'q':'','expires':time.monotonic()+1800}
            await client_list(callback.message,actor);return
        if action.startswith('list:'): await client_list(callback.message,actor,int(action.split(':')[1]));return
        if action.startswith('confirm:'):
            token=action.split(':')[1];v=pending.get(token)
            if not v or (v['actor'],v['chat'],v['message'])!=(actor,callback.message.chat.id,callback.message.message_id): raise ValueError('Подтверждение устарело')
            v=pending.pop(token)
            async with AsyncSessionLocal() as db:
                client=await db.get(Client,v['id'])
                if not client or fingerprint(client)!=v['state']: raise ValueError('Условия уже изменились. Откройте карточку снова')
                payload=v['payload'];from app.api import operations,clients
                if await current_profile_state(db,client.id,payload.get('profiles',{}))!=v.get('profile_state',{}):raise ValueError('Доступ к профилю уже изменился. Откройте профили снова')
                if payload.get('operation')=='reset': await operations.reset(client.id,db)
                elif payload.get('operation')=='extend': await operations.extend(client.id,db)
                elif payload.get('operation')=='unlink': await operations.unlink(client.id,db)
                elif 'profiles' in payload: await clients.update_client_access(client.id,clients.ClientAccessUpdate(**payload),db)
                else: await clients.update_client(client.id,clients.ClientUpdate(**payload),db)
            if 'profiles' in payload:await profile_menu(callback.message,v['id'])
            else:await detail(callback.message,v['id'])
            return
        command,value=action.split(':',1);parts=value.split(':');client_id=int(parts[0])
        if command in ('exit','group','routes'):
            from . import admin_compact,admin_console
            key={'exit':'client_exit','group':'client_group','routes':'client_routes'}[command]
            async with AsyncSessionLocal() as db:
                client=await db.get(Client,client_id)
                if not client: raise ValueError('Клиент не найден')
                context=client.name[:60]
            await admin_compact.bound_action(admin_console,callback.message,actor,
                dict(key=key,params={'client_id':client_id},context=context))
            return
        if command=='detail': await detail(callback.message,client_id);return
        if command in ('conditions','more'):
            async with AsyncSessionLocal() as db: client=await db.get(Client,client_id)
            if not client: raise ValueError('Подписка не найдена')
            if command=='conditions':
                rows=[[('📅 Дата окончания',f'ops:date:{client_id}')],
                      [('📦 Общий трафик',f'ops:quota:{client_id}'),('🛡 Трафик обхода БС',f'ops:cdnquota:{client_id}')],
                      [('👤 Имя',f'ops:name:{client_id}'),('📞 Телефон',f'ops:phone:{client_id}'),('✉️ Почта',f'ops:email:{client_id}')]]
                title='Срок и месячные лимиты'
                hint='Выберите, что изменить. 0 отключает лимит трафика. Общий расход включает обход БС. Любое изменение сначала показывается для подтверждения.'
            else:
                rows=[[('🛡 Скачать AmneziaWG',f'sub:awg:{client_id}')],
                      [('👤 Привязать Telegram',f'ops:bind:{client_id}')],
                      [('Отозвать привязку',f'ops:unlink:{client_id}')],
                      [('🔄 Сбросить расход месяца',f'ops:reset:{client_id}')]]
                title='Дополнительные действия'
                hint='Сброс расхода и отзыв привязки применяются только после подтверждения.'
            rows.append([('← Карточка',f'ops:detail:{client_id}')])
            await show_screen(callback.message,f'<b>{escape(client.name)} · {title}</b>\n\n{hint}',keyboard(*rows),edit=True);return
        if command in ('quota','cdnquota','date','name','phone','email'):
            inputs[(actor,callback.message.chat.id)]={'kind':command,'id':client_id,'expires':time.monotonic()+300}
            prompt=('Отправьте месячный лимит '+('только обхода БС' if command=='cdnquota' else 'общего трафика')+' в ГБ. 0 — без ограничений. Например: 100 или 25,5.') if command in ('quota','cdnquota') else 'Отправьте будущую дату ДД.ММ.ГГГГ, до конца дня UTC.'
            if command in ('name','phone','email'):
                prompt={'name':'Отправьте новое имя владельца (до 64 символов).','phone':'Отправьте номер телефона, например +7 999 123-45-67. Чтобы удалить номер, отправьте «-».','email':'Отправьте почту, например name@example.com. Чтобы удалить почту, отправьте «-».'}[command]
            await show_screen(callback.message,prompt,keyboard([('Отмена',f'ops:detail:{client_id}')]),edit=True);return
        if command=='profiles':
            await profile_menu(callback.message,client_id);return
        if command=='unavailable':
            await show_screen(callback.message,'Этот профиль выключен для всей панели. Сначала включите его в «Протоколах» или «Обход БС».',keyboard([('← Профили',f'ops:profiles:{client_id}')]),edit=True);return
        if command=='profile':
            from app.api.clients import get_client_profiles
            async with AsyncSessionLocal() as db:data=await get_client_profiles(client_id,db)
            profile=next((p for p in data['access'] if p['kind']==parts[1]),None)
            if not profile or parts[2] not in ('0','1'):raise ValueError('Неизвестный профиль')
            enabled=parts[2]=='1'
            if enabled and not profile['available']:raise ValueError('Профиль выключен в панели')
            if profile['is_enabled']==enabled:
                await profile_menu(callback.message,client_id);return
            from app.api.clients import update_client_access, ClientAccessUpdate
            async with AsyncSessionLocal() as db:
                await update_client_access(client_id, ClientAccessUpdate(profiles={profile['kind']: enabled}), db)
            await profile_menu(callback.message,client_id);return
        if command=='bind':
            from app.api.operations import telegram_code
            async with AsyncSessionLocal() as db: data=await telegram_code(client_id,db)
            await show_screen(callback.message,'<b>Привязка Telegram</b>\n\nКод действует 15 минут. Передайте владельцу подписки:\n<code>'+escape(data['instruction'])+'</code>',keyboard([('← Карточка',f'ops:detail:{client_id}')]),edit=True);return
        if command=='toggle':
            async with AsyncSessionLocal() as db: c=await db.get(Client,client_id)
            if not c: raise ValueError('Клиент не найден')
            await prepare(callback.message,actor,client_id,{'is_active':not c.is_active},'Включить подписку. Срок, лимит и настройки профилей сохраняются; истёкшая подписка требует продления.' if not c.is_active else 'Приостановить подписку: отключить все её подключения. Срок, лимит и настройки профилей сохраняются.');return
        if command in ('extend','reset','unlink'):
            label={'extend':'Продлить на 30 дней. Для бессрочной подписки будет установлен срок от сегодняшней даты.','reset':'Обнулить расход месяца. Дата обновления периода сохраняется.','unlink':'Отозвать привязку Telegram и одноразовый код.'}[command]
            await prepare(callback.message,actor,client_id,{'operation':command},label)
    except Exception as exc:
        from fastapi import HTTPException
        text=exc.detail if isinstance(exc,HTTPException) and isinstance(exc.detail,str) else str(exc) if isinstance(exc,ValueError) else 'Не удалось выполнить действие. Откройте карточку и повторите.'
        await show_screen(callback.message,escape(text),keyboard([('🏠 Главное меню','md:home')]),edit=True)


async def text_input(message):
    clean();v=inputs.pop((message.from_user.id,message.chat.id),None)
    if not v:
        from .handlers import show_screen,back_menu
        await show_screen(message,'Время ввода истекло. Откройте карточку подписки и повторите действие.',back_menu());return
    if v['kind']=='search':
        filters[message.from_user.id]={'q':message.text[:100],'filter':'all','expires':time.monotonic()+1800}
        await client_list(message,message.from_user.id);return
    try:
        if v['kind'] in ('quota','cdnquota'):
            from decimal import Decimal
            number=Decimal(message.text.replace(',','.'))
            if not number.is_finite() or number<0 or number>8388607: raise ValueError('Неверный лимит')
            key='cdn_monthly_traffic_limit' if v['kind']=='cdnquota' else 'monthly_traffic_limit'
            amount=int(number*1024**3)
            if number>0 and amount<1:raise ValueError('Слишком маленький объём')
            payload={key:amount};label=f'Установить месячный лимит'+(' обхода БС' if v['kind']=='cdnquota' else ' общего трафика')+f': {number} ГБ (0 = без лимита)'
        elif v['kind'] in ('name','phone','email'):
            from .subscriptions import validate_text
            value='' if v['kind']!='name' and message.text.strip()=='-' else validate_text(v['kind'],message.text)
            payload={v['kind']:value}
            label={'name':'Имя','phone':'Телефон','email':'Почта'}[v['kind']]+': '+(value or 'не указан')
        else:
            date=datetime.strptime(message.text.strip(),'%d.%m.%Y').replace(hour=23,minute=59,second=59,tzinfo=timezone.utc)
            if date<=datetime.now(timezone.utc):raise ValueError('Дата должна быть в будущем')
            payload={'expires_at':date.isoformat()};label='Окончание: '+date.strftime('%d.%m.%Y %H:%M UTC')
        screen=message
        await prepare(screen,message.from_user.id,v['id'],payload,label)
    except Exception:
        from .handlers import show_screen,keyboard
        v['expires']=time.monotonic()+300
        inputs[(message.from_user.id,message.chat.id)]=v
        hint={'name':'имя от 1 до 64 символов.','phone':'корректный номер телефона или «-» для удаления.','email':'корректную почту или «-» для удаления.','date':'будущую дату в формате ДД.ММ.ГГГГ.'}.get(v['kind'],'лимит в ГБ, например 100 или 25,5. 0 — без ограничений.')
        await show_screen(message,'Не удалось принять значение. Отправьте '+hint+'\nИли отмените ввод кнопкой ниже.',keyboard([('Отмена',f"ops:detail:{v['id']}")]))


async def cancel(message):
    inputs.pop((message.from_user.id,message.chat.id),None)
    from .handlers import back_menu,show_screen
    await show_screen(message,'Ввод отменён.',back_menu())


def register(router):
    router.callback_query.register(callback,F.data.startswith('ops:'))
    router.message.register(cancel,Command('cancel'))
    router.message.register(diagnosis,Command('diagnostics'))
    router.message.register(text_input,F.text & ~F.text.startswith('/') & F.func(lambda m:(m.from_user.id,m.chat.id) in inputs))
