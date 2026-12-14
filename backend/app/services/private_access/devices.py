"""One visible device can own multiple fixed TCP relay bindings."""
import copy

class DeviceConflict(ValueError):pass

def group_id(resource):return resource.get('device_id',resource['id'])

def members(policy,device_id):
    resource=next((r for r in policy['resources'] if r['id']==device_id),None)
    if resource is None:raise KeyError(device_id)
    return [r for r in policy['resources'] if group_id(r)==group_id(resource)]

def summaries(policy,approved):
    groups={}
    for r in policy['resources']:groups.setdefault(group_id(r),[]).append(r)
    result=[]
    for gid,rows in sorted(groups.items()):
        r=next((r for r in rows if r['id']==gid),rows[0])
        ports=[{'local_port':item.get('local_port',item['public_port']),'port':item['public_port'],'scheme':item.get('scheme','http'),
                'pending_approval':bool(item.get('local_address') and (item['local_address'],item['local_port']) not in approved)} for item in rows]
        result.append({'id':gid,'name':r.get('name') or 'Локальный ресурс','domain':r['domain'],'address':r['virtual_ip'],
            'port':r['public_port'],'scheme':r.get('scheme','http'),'local_address':r.get('local_address'),
            'local_port':r.get('local_port'),'ports':ports,'pending_approval':any(p['pending_approval'] for p in ports),
            'enabled':bool(r['enabled']),'client_ids':r['client_ids']})
    return result

def replace(policy,*,name,address,ports,client_ids,device_id=None):
    before=members(policy,device_id) if device_id is not None else []
    gid=group_id(before[0]) if before else None
    outside=[r for r in policy['resources'] if gid is None or group_id(r)!=gid]
    if len(outside)+len(ports)>64:raise ValueError('Можно использовать не более 64 TCP-портов во всей приватной сети')
    if len({p['public_port'] for p in ports})!=len(ports) or len({p['local_port'] for p in ports})!=len(ports):raise ValueError('Порты устройства не должны повторяться')
    if any(r.get('local_address')==address and r.get('local_port')==p['local_port'] for r in outside for p in ports):raise DeviceConflict('Устройство с таким адресом и портом уже добавлено')
    used={r['id'] for r in outside}
    if gid is None:gid=next(i for i in range(1,65) if i not in used)
    used.add(gid)
    previous=next((r for r in before if r['id']==gid),before[0] if before else None)
    virtual=previous['virtual_ip'] if previous else f'198.18.255.{gid}'
    domain=previous['domain'] if previous else f'device-{gid}.private.invalid'
    old={(r.get('local_port'),r['public_port']):r['id'] for r in before}
    rows=[]
    for index,p in enumerate(ports):
        rid=gid if index==0 else old.get((p['local_port'],p['public_port']))
        if index and (rid is None or rid in used):rid=next(i for i in range(1,65) if i not in used)
        used.add(rid)
        rows.append({'id':rid,'device_id':gid,'name':name,'local_address':address,'local_port':p['local_port'],
            'public_port':p['public_port'],'scheme':p['scheme'],'virtual_ip':virtual,'domain':domain,
            'relay_port':17999+rid,'enabled':previous['enabled'] if previous else True,'client_ids':sorted(set(client_ids))})
    proposed=copy.deepcopy(policy);proposed['resources']=copy.deepcopy(outside)+rows;proposed['revision']+=1
    return proposed,gid
