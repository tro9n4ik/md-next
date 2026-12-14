"""Agent proof-of-possession endpoint; independent of the administrator session."""
import asyncio
from collections import deque
from contextlib import closing
import hashlib
import hmac
import json
import re
import sqlite3
import time

from fastapi import APIRouter,Depends,HTTPException,Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel,ConfigDict,Field
from app.db.database import get_db
from app.models.setting import Setting
from app.services import privileges
from app.api.private_networks import STATE
from app.services.private_access.renewal import ERRORS

router=APIRouter(prefix='/api/v1/private-networks/agent',tags=['Домашний агент'])
_requests=deque(maxlen=64)
_slots=asyncio.Semaphore(2)


class CertificateRequest(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    agent_id:str=Field(pattern='^[a-f0-9]{32}$')
    timestamp:int=Field(ge=0,le=2**53)
    nonce:str=Field(pattern='^[a-f0-9]{48}$')
    certificate:str=Field(min_length=1,max_length=8192)
    signature:str=Field(pattern='^[A-Za-z0-9_-]{80,160}$')


def fail(code):
    status,message=ERRORS.get(code,ERRORS['PNA_RENEW_STATE'])
    raise HTTPException(status,detail={'code':code if code in ERRORS else 'PNA_RENEW_STATE','message':message},headers={'Cache-Control':'no-store'})


def credential_allowed(agent_id,credential):
    try:
        policy=json.loads((STATE/'access.json').read_text('utf-8'))
        if policy.get('agent_id')!=agent_id:return False
        # Root signer independently requires managed or explicitly enrolled legacy trust.
        with closing(sqlite3.connect('file:'+policy['agent_registry']+'?mode=ro',uri=True,timeout=1)) as registry:
            row=registry.execute('SELECT credential_hash,revoked FROM agents WHERE id=?',(agent_id,)).fetchone()
        return bool(row and not row[1] and hmac.compare_digest(row[0],hashlib.sha256(credential.encode()).hexdigest()))
    except (OSError,ValueError,TypeError,KeyError,sqlite3.Error):return False


async def agent_credential(request:Request):
    # Resolve agent authentication before body validation. Administrator JWTs
    # are not agent credentials, including when the supplied JSON is invalid.
    authorization=request.headers.get('authorization','')
    if not re.fullmatch('Bearer [A-Za-z0-9_-]{43,128}',authorization):fail('PNA_RENEW_AUTH')
    now=time.monotonic()
    while _requests and now-_requests[0]>60:_requests.popleft()
    if len(_requests)>=30:fail('PNA_RENEW_BUSY')
    _requests.append(now)
    return authorization[7:]


@router.post('/renew')
async def renew_certificate(body:CertificateRequest,credential:str=Depends(agent_credential),db=Depends(get_db)):
    row=await db.get(Setting,'private_networks.enabled')
    if not row or row.value!='true':fail('PNA_RENEW_AUTH')
    if not credential_allowed(body.agent_id,credential):fail('PNA_RENEW_AUTH')
    try:await asyncio.wait_for(_slots.acquire(),0.1)
    except asyncio.TimeoutError:fail('PNA_RENEW_BUSY')
    try:
        if not privileges.enabled():fail('PNA_RENEW_STATE')
        result,output,_=await privileges.call('private-certificate-renew',request=body.model_dump()|{'credential':credential},timeout=65)
        data=json.loads(output)
        if result:fail(data.get('code','PNA_RENEW_STATE'))
        if set(data)!={'ca_pem','certificate_pem','expires_at','check_after_seconds'}:fail('PNA_RENEW_STATE')
        return JSONResponse(data,headers={'Cache-Control':'no-store','Pragma':'no-cache'})
    except HTTPException:raise
    except Exception:fail('PNA_RENEW_STATE')
    finally:_slots.release()
