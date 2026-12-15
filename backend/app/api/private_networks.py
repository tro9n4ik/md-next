"""Управление приватной сетью доступно только владельцу панели."""
import asyncio
from contextlib import closing
import json
import os
from pathlib import Path
import secrets
import hashlib
import sqlite3
import time
import ipaddress
import re
from typing import Literal

from fastapi import APIRouter,Depends,HTTPException,Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel,ConfigDict,Field,field_validator,model_validator
from sqlalchemy import select
from app.api.auth import require_admin
from app.db.database import get_db
from app.models.client import Client,ClientProfile
from app.models.setting import Setting
from app.services.client_limits import access_allowed
from app.services.client_service import ClientService
from app.services.crypto import decrypt_secret
from app.services.events import log_event
from app.services.profiles import enabled_profile_kinds
from app.services.subscription_routes import expand_profiles,profile_email
from app.services import privileges
from app.services.private_access import setup as setup_contract
from app.services.private_access import devices
from app.services.private_access.identity import supported, fingerprint as identity_fingerprint, annotate

STATE=Path('/var/lib/md-next-private-access')
lock=asyncio.Lock()
async def owner(user=Depends(require_admin)):
    if user.username!='admin':raise HTTPException(403,'Доступно только владельцу панели')
    return user
router=APIRouter(prefix='/api/v1/private-networks',tags=['Приватные сети'],dependencies=[Depends(owner)])

FEATURE_KEY='private_networks.enabled'

def local_password_agent(version):
    match=re.fullmatch(r'(\d+)\.(\d+)\.(\d+)(?:[-+][A-Za-z0-9.-]+)?',version or '')
    return bool(match and tuple(map(int,match.groups()))>=(0,4,0))

async def require_feature(db=Depends(get_db)):
    row=await db.get(Setting,FEATURE_KEY)
    if row is None or row.value!='true':raise HTTPException(409,'Приватные сети выключены. Включите модуль в настройках панели')

class FeatureUpdate(BaseModel):
    model_config=ConfigDict(extra='forbid')
    enabled:bool

@router.get('/feature')
async def feature_status(db=Depends(get_db)):
    row=await db.get(Setting,FEATURE_KEY)
    return {'enabled':bool(row and row.value=='true'),'configured':(STATE/'access.json').exists(),'compatibility':'Агент протестирован только на Synology/XPEnology (DSM 7.2.2, x86-64)'}

@router.put('/feature')
async def feature_update(body:FeatureUpdate,db=Depends(get_db)):
    async with lock:
        row=await db.get(Setting,FEATURE_KEY);old=row.value if row else None
        if row:row.value='true' if body.enabled else 'false'
        else:db.add(Setting(key=FEATURE_KEY,value='true' if body.enabled else 'false'))
        before=read_policy() if (STATE/'access.json').exists() else None
        if before:
            proposed=json.loads(json.dumps(before));proposed['enabled']=body.enabled;proposed['revision']+=1;write_policy(proposed)
        await db.commit()
        try:
            if before:
                ok,_=await ClientService.sync_xray_clients(db)
                if not ok:raise RuntimeError('sync failed')
        except Exception:
            row=await db.get(Setting,FEATURE_KEY);row.value=old or 'false';await db.commit()
            if before:before['revision']=proposed['revision']+1;write_policy(before)
            await ClientService.restore_committed_configs(db)
            raise HTTPException(503,'Не удалось переключить модуль. Предыдущее состояние восстановлено') from None
        log_event('info','settings','Приватные сети включены' if body.enabled else 'Приватные сети выключены',{})
        return await feature_status(db)
def read_policy():
    try:return json.loads((STATE/'access.json').read_text('utf-8'))
    except FileNotFoundError:raise HTTPException(409,'Приватная сеть ещё не настроена') from None
def read_management():
    try:return json.loads((STATE/'management.json').read_text('utf-8'))
    except FileNotFoundError:return {}


class SetupRequest(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    name:str=Field(min_length=1,max_length=80)
    agent_address:str=Field(max_length=45)
    resource_name:str=Field(min_length=1,max_length=80)
    local_address:str=Field(max_length=45)
    local_port:int=Field(ge=1,le=65535)
    scheme:Literal['http','https']='http'


async def setup_call(operation,**fields):
    try:
        if not privileges.enabled():raise RuntimeError()
        code,output,_=await privileges.call(operation,timeout=90 if operation=='private-setup-remove' else 25,**fields)
        result=json.loads(output)
        if code:
            key=result.get('code','PNA_INTERNAL')
            if key not in setup_contract.MESSAGES:key='PNA_INTERNAL'
            raise HTTPException(409,setup_contract.MESSAGES[key]+' ['+key+']')
        return result
    except HTTPException:raise
    except Exception:raise HTTPException(503,setup_contract.MESSAGES['PNA_INTERNAL']+' [PNA_INTERNAL]') from None


@router.get('/setup',dependencies=[Depends(require_feature)])
async def setup_status(response:Response):
    response.headers['Cache-Control']='no-store'
    return await setup_call('private-setup-status')


@router.post('/setup',dependencies=[Depends(require_feature)])
async def setup_start(body:SetupRequest,response:Response):
    response.headers['Cache-Control']='no-store'
    try:parameters=setup_contract.validate(body.model_dump())
    except setup_contract.SetupError as error:raise HTTPException(422,str(error)) from None
    async with lock:
        return await setup_call('private-setup-start',parameters=parameters)

class RemoveAgentRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    confirm:Literal['delete-agent']


@router.delete('/agent')
async def remove_agent(body:RemoveAgentRequest,response:Response,db=Depends(get_db)):
    response.headers['Cache-Control']='no-store'
    async with lock:
        result=await setup_call('private-setup-remove')
        try:
            ok,_=await ClientService.sync_xray_clients(db)
            if not ok:raise RuntimeError()
        except Exception:raise HTTPException(503,'Агент удалён. Не удалось обновить маршруты VPN; повторите синхронизацию') from None
        log_event('warning','settings','Владелец удалил домашнего агента',{})
        return result


def approved_targets(policy):
    try:
        with closing(sqlite3.connect('file:'+policy['agent_registry']+'?mode=ro',uri=True,timeout=1)) as db:
            row=db.execute('SELECT approved_targets FROM agents WHERE id=?',(policy['agent_id'],)).fetchone()
            return {(t['address'],t['port']) for t in json.loads(row[0])} if row else set()
    except (sqlite3.Error,ValueError,TypeError,KeyError):return set()
def write_policy(value):
    path=STATE/'access.json';temporary=STATE/('.access-'+secrets.token_hex(8))
    try:
        fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o640)
        if hasattr(os,'fchmod'):os.fchmod(fd,0o640)
        with os.fdopen(fd,'w',encoding='utf-8') as stream:json.dump(value,stream);stream.flush();os.fsync(stream.fileno())
        temporary.replace(path)
    finally:temporary.unlink(missing_ok=True)


@router.get('')
async def overview(response:Response,db=Depends(get_db)):
    response.headers['Cache-Control']='no-store'
    feature=await feature_status(db)
    if not feature['enabled']:return {'enabled':False,'available':False,'resources':[],'clients':[],'agent':None,'revision':0}
    if not (STATE/'access.json').exists():return {'available':False,'resources':[],'clients':[],'agent':None,'revision':0}
    policy=read_policy();metadata=read_management()
    if policy.get('managed_setup'):
        ready=bool(metadata.get('bundle_encrypted')) and (await setup_call('private-setup-status')).get('configured') is True
        if not ready:return {'enabled':True,'available':False,'resources':[],'clients':[],'agent':None,'revision':0}
    clients=list((await db.execute(select(Client).order_by(Client.name,Client.id))).scalars())
    profiles=list((await db.execute(select(ClientProfile))).scalars());kinds=await enabled_profile_kinds(db)
    eligible={p.client_id for p in profiles if p.kind in kinds and supported(p) and p.is_enabled}
    status=None
    try:
        with closing(sqlite3.connect('file:'+policy['agent_registry']+'?mode=ro',uri=True,timeout=1)) as registry:
            registry.row_factory=sqlite3.Row
            row=registry.execute('SELECT name,revoked,version,last_seen FROM agents WHERE id=?',(policy['agent_id'],)).fetchone()
            if row:status=dict(row)
    except sqlite3.Error:pass
    approved=approved_targets(policy)
    return {'enabled':True,'available':True,'revision':policy['revision'],
        'agent':{'name':status['name'] if status else 'Домашний агент','online':bool(status and not status['revoked'] and status['last_seen'] and time.time()-status['last_seen']<30),
                 'last_seen':status['last_seen'] if status else None,'version':status['version'] if status else None,
                 'ui_url':metadata.get('ui_url'),'expires_at':metadata.get('expires_at'),'recovery_available':bool(metadata.get('bundle_encrypted')),
                 'renewal_enabled':bool(metadata.get('renewal_enabled') and status and local_password_agent(status.get('version'))),
                 'ui_password_available':bool(metadata.get('ui_password_encrypted') and not (status and local_password_agent(status.get('version'))))},
        'resources':devices.summaries(policy,approved),
        'clients':[{'id':c.id,'name':c.name,'eligible':c.id in eligible and access_allowed(c)} for c in clients]}


class AccessUpdate(BaseModel):
    model_config=ConfigDict(extra='forbid')
    revision:int=Field(ge=1)
    enabled:bool
    client_ids:list[int]=Field(max_length=10000)


class DevicePort(BaseModel):
    model_config=ConfigDict(extra='forbid')
    local_port:int=Field(ge=1,le=65535)
    public_port:int|None=Field(default=None,ge=1,le=65535)
    scheme:Literal['http','https','rtsp','tcp']='tcp'

    def binding(self):return {'local_port':self.local_port,'public_port':self.public_port or self.local_port,'scheme':self.scheme}


class DeviceCreate(BaseModel):
    model_config=ConfigDict(extra='forbid')
    revision:int=Field(ge=1)
    name:str=Field(min_length=1,max_length=80)
    local_address:str=Field(max_length=45)
    local_port:int|None=Field(default=None,ge=1,le=65535)
    ports:list[DevicePort]|None=Field(default=None,min_length=1,max_length=16)
    scheme:Literal['http','https']='http'
    client_ids:list[int]=Field(max_length=10000)

    @model_validator(mode='after')
    def validate_ports(self):
        if self.ports is None and self.local_port is None:raise ValueError('Добавьте хотя бы один TCP-порт')
        if self.ports is not None and self.local_port is not None:raise ValueError('Укажите список портов или один старый порт')
        return self

    def bindings(self):return [p.binding() for p in self.ports] if self.ports is not None else [{'local_port':self.local_port,'public_port':self.local_port,'scheme':self.scheme}]

    @field_validator('name')
    @classmethod
    def valid_name(cls,value):
        value=value.strip()
        if not value or any(ord(c)<32 for c in value):raise ValueError('Укажите название устройства')
        return value

    @field_validator('local_address')
    @classmethod
    def local_ip(cls,value):
        ip=ipaddress.ip_address(value.strip())
        networks=('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16')
        if ip.version!=4 or not any(ip in ipaddress.ip_network(n) for n in networks) or int(ip.packed[-1]) in (0,255):
            raise ValueError('Нужен локальный IPv4-адрес устройства, например 192.168.1.50')
        return str(ip)


async def device_principals(db,proposed,before,requested):
    raw=list((await db.execute(select(ClientProfile,Client).join(Client,Client.id==ClientProfile.client_id))).all())
    kinds=await enabled_profile_kinds(db)
    eligible={c.id for p,c in raw if p.kind in kinds and supported(p) and p.is_enabled and access_allowed(c)}
    if not set(requested)<=eligible:raise HTTPException(422,'Выберите клиентов с активным профилем VLESS или AmneziaWG')
    settings={s.key:s.value for s in (await db.execute(select(Setting))).scalars()}
    selected={i for r in proposed['resources'] if r['enabled'] for i in r['client_ids']}
    old={(p['profile_id'],p['email']):p for p in before['principals']};base={p.id:p for p,c in raw};principals=[]
    for profile,client in expand_profiles(raw,settings):
        if client.id not in selected or client.id not in eligible or profile.kind not in kinds or not supported(profile) or not profile.is_enabled:continue
        email=profile_email(profile,client.id);entry=old.get((profile.id,email));fingerprint=identity_fingerprint(base[profile.id])
        if entry is None or entry['profile_fingerprint']!=fingerprint:
            password=secrets.token_urlsafe(32)
            entry={'client_id':client.id,'profile_id':profile.id,'email':email,'username':f'c{client.id}p{profile.id}-'+secrets.token_hex(5),
                   'profile_fingerprint':fingerprint,'outbound_password':password,'password_hash':hashlib.sha256(password.encode()).hexdigest()}
        principals.append(annotate(dict(entry),base[profile.id]))
    proposed['principals']=principals


async def save_device(body,db,resource_id=None):
    async with lock:
        before=read_policy()
        if before['revision']!=body.revision:raise HTTPException(409,'Список изменился. Обновите страницу')
        if read_management().get('device_management')!=1:raise HTTPException(409,'Сначала обновите сервер и домашний агент для управления устройствами')
        try:proposed,rid=devices.replace(before,name=body.name,address=body.local_address,ports=body.bindings(),client_ids=body.client_ids,device_id=resource_id)
        except KeyError:raise HTTPException(404,'Устройство не найдено') from None
        except devices.DeviceConflict as error:raise HTTPException(409,str(error)) from None
        except ValueError as error:raise HTTPException(422,str(error)) from None
        previous=set(devices.members(before,resource_id)[0]['client_ids']) if resource_id is not None else set()
        await device_principals(db,proposed,before,set(body.client_ids)-previous)
        write_policy(proposed)
        try:
            ok,_=await ClientService.sync_xray_clients(db)
            if not ok:raise RuntimeError('sync failed')
        except Exception:
            before['revision']=proposed['revision']+1;write_policy(before)
            await ClientService.restore_committed_configs(db)
            raise HTTPException(503,'Не удалось сохранить устройство. Предыдущие настройки восстановлены') from None
        log_event('info','settings','Сохранено локальное устройство',{'resource_id':rid,'name':body.name})
        approved=approved_targets(proposed)
        return {'ok':True,'id':rid,'revision':proposed['revision'],'pending_approval':any((body.local_address,p['local_port']) not in approved for p in body.bindings())}


@router.post('/resources',dependencies=[Depends(require_feature)])
async def create_device(body:DeviceCreate,db=Depends(get_db)):
    return await save_device(body,db)


@router.put('/resources/{resource_id}',dependencies=[Depends(require_feature)])
async def edit_device(resource_id:int,body:DeviceCreate,db=Depends(get_db)):
    return await save_device(body,db,resource_id)


@router.put('/resources/{resource_id}/access',dependencies=[Depends(require_feature)])
async def update_access(resource_id:int,body:AccessUpdate,db=Depends(get_db)):
    async with lock:
        before=read_policy()
        if before['revision']!=body.revision:raise HTTPException(409,'Права уже изменены. Обновите страницу')
        proposed=json.loads(json.dumps(before));resource=next((r for r in proposed['resources'] if r['id']==resource_id),None)
        if resource is None:raise HTTPException(404,'Ресурс не найден')
        requested=set(body.client_ids)
        if any(i<=0 for i in requested):raise HTTPException(422,'Недопустимый клиент')
        raw=list((await db.execute(select(ClientProfile,Client).join(Client,Client.id==ClientProfile.client_id))).all())
        kinds=await enabled_profile_kinds(db)
        eligible={c.id for p,c in raw if p.kind in kinds and supported(p) and p.is_enabled and access_allowed(c)}
        added=requested-set(resource['client_ids'])
        if not added<=eligible:raise HTTPException(422,'Нужен активный клиент с доступным профилем VLESS или AmneziaWG')
        known_awg={(p['profile_id'],p.get('profile_fingerprint')) for p in before['principals'] if p.get('kind')=='awg'}
        missing_awg=body.enabled and any(c.id in requested and p.kind=='awg' and p.kind in kinds and p.is_enabled and supported(p) and (p.id,identity_fingerprint(p)) not in known_awg for p,c in raw)
        needs_sync=bool(added or missing_awg or (body.enabled and not resource['enabled']))
        for member in devices.members(proposed,resource_id):
            member['client_ids']=sorted(requested);member['enabled']=body.enabled
        proposed['revision']+=1
        if needs_sync:
            settings={s.key:s.value for s in (await db.execute(select(Setting))).scalars()}
            expanded=expand_profiles(raw,settings);base={p.id:p for p,c in raw}
            selected={i for r in proposed['resources'] if r['enabled'] for i in r['client_ids']}
            existing={(p['profile_id'],p['email']):p for p in before['principals']};principals=[]
            for profile,client in expanded:
                if client.id not in selected or client.id not in eligible or profile.kind not in kinds or not supported(profile) or not profile.is_enabled:continue
                email=profile_email(profile,client.id);entry=existing.get((profile.id,email))
                fingerprint=identity_fingerprint(base[profile.id])
                if entry is None or entry['profile_fingerprint']!=fingerprint:
                    password=secrets.token_urlsafe(32)
                    entry={'client_id':client.id,'profile_id':profile.id,'email':email,'username':f'c{client.id}p{profile.id}-'+secrets.token_hex(5),
                           'profile_fingerprint':fingerprint,'outbound_password':password,'password_hash':hashlib.sha256(password.encode()).hexdigest()}
                principals.append(annotate(dict(entry),base[profile.id]))
            proposed['principals']=principals
        write_policy(proposed)
        if needs_sync:
            try:
                ok,_=await ClientService.sync_xray_clients(db)
                if not ok:raise RuntimeError('sync failed')
            except Exception:
                before['revision']=proposed['revision']+1;write_policy(before)
                await ClientService.restore_committed_configs(db)
                raise HTTPException(503,'Не удалось применить доступ. Предыдущие права восстановлены') from None
        log_event('info','settings','Изменён приватный доступ',{'resource_id':resource_id,'client_ids':sorted(requested),'enabled':body.enabled})
        return {'ok':True,'revision':proposed['revision']}


@router.get('/agent/recovery',dependencies=[Depends(require_feature)])
async def recovery():
    stored=read_management().get('bundle_encrypted')
    if not stored:raise HTTPException(409,'Комплект восстановления ещё не подготовлен')
    try:bundle=json.loads(decrypt_secret(stored))
    except (ValueError,TypeError):raise HTTPException(503,'Не удалось открыть комплект восстановления') from None
    if read_management().get('device_management')==1:
        policy=read_policy();approved=approved_targets(policy)
        allowed=bundle.get('config',{}).get('allowed',[])
        known={(t['address'],t['port']) for t in allowed}
        for r in policy['resources']:
            target=(r.get('local_address'),r.get('local_port'))
            if target in approved and target not in known:
                allowed.append({'address':target[0],'port':target[1]});known.add(target)
    log_event('info','settings','Владелец получил конфиг домашнего агента',{})
    return JSONResponse(bundle,headers={'Cache-Control':'no-store','Pragma':'no-cache','Content-Disposition':'attachment; filename="md-next-agent.json"'})


@router.get('/agent/ui-login',dependencies=[Depends(require_feature)])
async def ui_login():
    stored=read_management().get('ui_password_encrypted')
    if not stored:raise HTTPException(409,'Веб-интерфейс агента ещё не настроен')
    return JSONResponse({'password':decrypt_secret(stored)},headers={'Cache-Control':'no-store','Pragma':'no-cache'})
