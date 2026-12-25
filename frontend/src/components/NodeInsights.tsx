import { formatLoad, measuredLoad, channelMbps, formatChannelSpeed } from '../utils/channelSpeed';
import Switch from './ui/Switch';
import { Database } from 'lucide-react';
import { useConfirm } from '../contexts/ConfirmationContext';
import PanelCard from './ui/PanelCard';
import CountryFlag from './ui/CountryFlag';
import { cityName, countryName } from '../utils/location';
import Drawer from './ui/Drawer';
import { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { Activity, RefreshCw } from 'lucide-react';
import { request } from '../utils/operations';

import {base, useOverview, type NodeInfo, type Slot, type Policy, type Plan, type Warp, type Overview} from '../utils/nodeOverview';
const field = 'rounded-lg border border-neutral-200 bg-transparent px-3 py-2 text-sm';
type Metric = {at:number;up?:number|null;down?:number|null;seconds?:number|null;load?:number|null;loss?:number;warp?:number};
export type Result = {node_id:number;connected:boolean;latency:number;egress?:[boolean,number];warp?:Warp;loss?:number;at:number};
const reasons:Record<string,string> = {manual:'Вручную',schedule:'Расписание',quality:'Качество канала',failback:'Возврат на основную',node_unhealthy:'Сбой узла',all_nodes_unhealthy:'Нет доступных узлов',route_unset:'Запуск маршрута'};
const formatTime = (ts:number) => new Date(ts*1000).toLocaleString('ru-RU');
const status = (w?:Warp) => !w ? 'Нет проверки' : w.ok ? ['Работает',w.country,w.ip].filter(Boolean).join(' · ') : 'Не прошёл проверку';



function Chart({points,title,unit,color}:{points:{at:number;value?:number|null}[];title:string;unit:string;color:string}) {
  const values=points.flatMap(p=>p.value==null?[]:[p.value]);
  const top=Math.max(0,...values);
  return <figure className="min-w-0 space-y-2 rounded-xl border border-neutral-200 p-4">
    <figcaption className="flex flex-wrap justify-between gap-1"><strong>{title}</strong>
      {values.length>0 && <span>Макс. {top.toLocaleString('ru-RU',{maximumFractionDigits:2})} {unit}</span>}</figcaption>
    {values.length ? <><div className="flex h-24 items-end border-b border-neutral-200">
      {points.map(({at,value})=><span key={at} className="flex-1" title={formatTime(at)+' · '+(value==null?'нет данных':value.toFixed(2)+' '+unit)}
        style={{background:color,height:value==null?0:Math.max(1,value/(unit==='%'?100:top||1)*100)+'%'}} />)}
    </div><div className="flex justify-between text-xs text-neutral-500"><span>{formatTime(points[0].at)}</span><span>Сейчас</span></div></> :
    <p className="text-neutral-500">Пока нет измерений</p>}
  </figure>;
}

export function ChannelLoad({id,capacity,measured}:{id:number;capacity?:number;measured?:{to_node:number;to_panel:number}}){
  const metrics=useQuery({queryKey:['node-metrics',id,24],queryFn:()=>request<Metric[]>(base+'/'+id+'/metrics?hours=24'),refetchInterval:60000});
  const latest=metrics.data?.at(-1);
  const speed=channelMbps(latest);
  const relative=!capacity && !!measured;
  const reference=capacity ? {to_node:capacity,to_panel:capacity} : measured;
  const load=reference ? measuredLoad(latest,reference) : latest?.load;
  const message=metrics.isPending?'Загрузка…':metrics.isError?'Ошибка запроса':'Нет замеров';
  return <div className="channel-load">
    <span title="Средняя скорость Xray по более загруженному направлению">Канал за 15 мин</span>
    <strong>{speed==null?message:formatChannelSpeed(speed)}{load!=null && <em>{formatLoad(load)}</em>}</strong>
    {load!=null && <div title={relative?'По последнему успешному тесту за 7 дней':'По заданной скорости канала'}>
      <i style={{width:Math.max(0,Math.min(100,load))+'%',minWidth:load>0?3:0}}/>
    </div>}
  </div>;
}

function Details({node}:{node:NodeInfo}) {
  const [hours,setHours]=useState(24);
  const metrics=useQuery({queryKey:['node-metrics',node.id,hours],queryFn:()=>request<Metric[]>(base+'/'+node.id+'/metrics?hours='+hours),refetchInterval:60000});
  const check=useMutation({mutationFn:()=>request<Result>(base+'/'+node.id+'/check',{},'POST')});
  const data=metrics.data??[];
  const result=check.data;
  const geo=node.geo;
  const traffic=data.filter(x=>x.up!=null);
  return <div className="space-y-4">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div><p>{[countryName(geo.country||node.country),cityName({...geo,country:geo.country||node.country}),geo.provider,geo.asn && 'AS'+geo.asn].filter(Boolean).join(' · ')||'Нет данных GeoIP'} · <a href="https://db-ip.com/" rel="noreferrer" target="_blank">DB-IP</a></p>
        <p>{{vpn_ok:'VPN · выход в интернет подтверждён',port:'Порт недоступен',egress:'VPN · нет выхода в интернет',latency:'Высокая задержка',ok:'Проверен только порт'}[node.probe || ''] || 'Нет замеров VPN'}</p>
        <p className="text-xs text-neutral-500">WARP · {status(node.warp)} {node.warp && ' · '+formatTime(node.warp.at)}</p></div>
      <button type="button" className="ui-button ui-button-secondary" disabled={check.isPending} onClick={()=>check.mutate()}>
        <RefreshCw size={15}/>{check.isPending?'Проверяю…':'Диагностика узла'}</button>
    </div>
    {check.error && <p role="alert">{check.error.message}</p>}
    {result && <div role="status" className="grid gap-2 rounded-xl border border-neutral-200 p-4 sm:grid-cols-2">
      <p>Порт · {result.connected?result.latency+' мс':'нет связи'}</p>
      <p>Выход в интернет · {!result.egress?'нет проверки':result.egress[0]?result.egress[1]+' мс':'ошибка'}</p>
      <p>Потери ICMP · {result.loss==null?'нет данных':result.loss+'%'}</p><p>WARP · {status(result.warp)}</p>
      <span className="text-xs text-neutral-500">{formatTime(result.at)}</span>
    </div>}
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div className="flex gap-2">{[24,168,720].map((h,i)=><button type="button" key={h} aria-pressed={hours===h}
        className={'ui-button '+(hours===h?'ui-button-primary':'ui-button-secondary')} onClick={()=>setHours(h)}>{['Сутки','Неделя','30 дней'][i]}</button>)}</div>
      {traffic.length>0 && <span>Всего за период · {(traffic.reduce((s,p)=>s+(p.up??0)+(p.down??0),0)/1024**3).toFixed(2)} ГиБ</span>}
    </div>
    {metrics.isLoading?<p>Загружаю статистику…</p>:metrics.error?<p role="alert">{metrics.error.message}</p>:<div className="grid gap-3 sm:grid-cols-2">
      <Chart title="Трафик Xray" unit="МиБ" color="#059669" points={data.map(p=>({at:p.at,value:p.up==null?null:(p.up+(p.down??0))/1024**2}))}/>
      {data.some(p=>p.load!=null)
        ? <Chart title="Загрузка канала" unit="%" color="#0284c7" points={data.map(p=>({at:p.at,value:p.load}))}/>
        : <Chart title="Скорость Xray" unit="Мбит/с" color="#0284c7" points={data.map(p=>({at:p.at,value:channelMbps(p)}))}/>}
      <Chart title="Потери ICMP" unit="%" color="#d97706" points={data.map(p=>({at:p.at,value:p.loss}))}/>
      <Chart title="Успешные проверки WARP" unit="%" color="#0d9488" points={data.map(p=>({at:p.at,value:p.warp==null?null:p.warp*100}))}/>
    </div>}
    <p className="text-xs text-neutral-500">Для расчёта загрузки укажите скорость канала в настройках ниже. Потери измеряются при выборе по качеству. Пропуски означают отсутствие данных.</p>
  </div>;
}

function PolicyEditor({overview,expanded=false,onDraft}:{overview:Overview;expanded?:boolean;onDraft?:(dirty:boolean)=>void}) {
  const [draft,setDraft]=useState<Policy|null>(null);
  const p=draft??overview.policy;
  const client=useQueryClient();
  const save=useMutation({mutationFn:()=>request<Policy>(base+'/policy',p,'PUT'),onSuccess:async()=>{
    await client.invalidateQueries({queryKey:['node-insights']});setDraft(null);onDraft?.(false);
  }});
  const edit=(change:Partial<Policy>)=>{save.reset();onDraft?.(true);setDraft({...p,...change});};
  const slot=(i:number,change:Partial<Slot>)=>edit({schedule:p.schedule.map((w,index)=>index===i?{...w,...change}:w)});
  return <details open={expanded} className="border-t border-neutral-200 pt-4"><summary className="cursor-pointer font-medium">Мониторинг и правила выбора узла</summary>
    <form className="mt-4 space-y-4" onSubmit={e=>{e.preventDefault();save.mutate();}}>
      <fieldset disabled={save.isPending} className="space-y-4">
        <label className="flex items-center gap-2"><input type="checkbox" checked={p.preflight} onChange={e=>edit({preflight:e.target.checked})}/>Проверять выход в интернет перед переключением</label>
        <label className="flex items-center gap-2"><input type="checkbox" checked={p.smart} onChange={e=>edit({smart:e.target.checked})}/>Выбирать узел по задержке, потерям и загрузке</label>
        <p className="text-xs text-neutral-500">Выбор по качеству и расписание требуют автоматического режима и включают проверку выхода. Ручной прямой выход сохраняется. Текущий режим — {overview.mode==='auto'?'автоматический':'ручной'}.</p>
        <h3 className="font-semibold">Каналы и WARP</h3>
        <label className="flex items-center gap-2"><input type="checkbox" checked={!!p.recover_warp} onChange={e=>edit({recover_warp:e.target.checked})}/>Восстанавливать WARP на активной ноде</label>
        <p>После трёх сбоев подряд при рабочем VPN. Не чаще раза в 30 минут и до трёх раз за 6 часов вместе с проверками Gemini.</p>
        <p>Проверять выбранные ноды каждые три минуты. После двух одинаковых результатов об изменении статуса сообщит Telegram, если включены уведомления о сбоях нод.</p>
        <p>Для расчёта загрузки в процентах укажите скорость канала по тарифу хостера. Без неё панель использует последний успешный замер за 7 дней. Если замеров нет, видна только скорость трафика Xray.</p>
        {overview.nodes.map(n=><div key={n.id} className="flex flex-wrap items-center justify-between gap-2">
          <label><input type="checkbox" checked={p.warp_ids.includes(n.id)} onChange={e=>edit({warp_ids:e.target.checked?[...p.warp_ids,n.id]:p.warp_ids.filter(id=>id!==n.id)})}/> WARP · {n.name}</label>
          <label>Мбит/с <input type="number" min={1} max={1000000} className={field+' w-32'} placeholder="Скорость" value={p.capacity[n.id]??''}
            onChange={e=>{const capacity={...p.capacity};if(e.target.value)capacity[n.id]=Number(e.target.value);else delete capacity[n.id];edit({capacity});}}/></label>
        </div>)}
        <h3 className="font-semibold">Ежедневное расписание · UTC</h3>
        <p>Интервалы могут переходить через полночь. Вне интервалов действует обычный выбор узла. Интервалы не должны пересекаться.</p>
        {p.schedule.map((w,i)=><div key={i} className="flex flex-wrap items-center gap-2">
          <input required aria-label="Начало" type="time" className={field} value={w.start} onChange={e=>slot(i,{start:e.target.value})}/> —
          <input required aria-label="Конец" type="time" className={field} value={w.end} onChange={e=>slot(i,{end:e.target.value})}/>
          <select className={field} aria-label="Узел по расписанию" value={w.node_id} onChange={e=>slot(i,{node_id:Number(e.target.value)})}>
            {!overview.nodes.some(n=>n.id===w.node_id)&&<option value={w.node_id}>Узел удалён</option>}
            {overview.nodes.map(n=><option key={n.id} value={n.id}>{n.name}</option>)}</select>
          <button type="button" className="ui-button ui-button-secondary" onClick={()=>edit({schedule:p.schedule.filter((_,idx)=>idx!==i)})}>Удалить</button>
        </div>)}
        <div className="flex flex-wrap gap-2"><button type="button" className="ui-button ui-button-secondary" disabled={!overview.nodes.length||p.schedule.length>=24}
          onClick={()=>edit({schedule:[...p.schedule,{start:'08:00',end:'18:00',node_id:overview.nodes[0].id}]})}>Добавить интервал</button>
          <button className="ui-button ui-button-primary" disabled={!draft}>Сохранить настройки</button></div>
      </fieldset>
      {save.error&&<p role="alert">{save.error.message} Проверьте расписание и скорость каналов.</p>}
      {save.isSuccess&&<p role="status">Настройки сохранены</p>}
    </form>
  </details>;
}

function Dashboard() {
  const query=useOverview();
  const [selected,setSelected]=useState<number>();
  const data=query.data;
  if (!data) return <p>{query.error?.message??'Загружаю данные…'}</p>;
  const name=(id:number|null)=>id==null?'Прямой выход':data.nodes.find(n=>n.id===id)?.name??'Узел №'+id;
  const node=data.nodes.find(n=>n.id===selected)??data.nodes[0];
  return <div className="mt-5 space-y-5 text-sm">
    {node && <><select className={field} aria-label="Узел для диагностики" value={node.id} onChange={e=>setSelected(Number(e.target.value))}>
      {data.nodes.map(n=><option key={n.id} value={n.id}>{n.name}</option>)}</select><Details key={node.id} node={node}/></>}
    <PolicyEditor overview={data}/>
    <details className="border-t border-neutral-200 pt-4"><summary className="cursor-pointer font-medium">История переключений</summary>
      {!data.changes.length && <p className="mt-3">Переключений пока нет</p>}
      {data.changes.map((c,i)=><div key={i} className="flex flex-wrap justify-between gap-2 py-2">
        <time>{new Date(c.at+'Z').toLocaleString('ru-RU')}</time><b>{name(c.previous)} → {name(c.target)}</b><span>{reasons[c.reason]??c.reason}</span></div>)}
    </details>
  </div>;
}

export default function NodeInsights(){
  const [open,setOpen]=useState(false);
  return <details open={open} className="ui-card ui-panel"  onToggle={e=>setOpen(e.currentTarget.open)}>
    <summary className="cursor-pointer font-semibold"><Activity size={18} className="mr-2 inline"/>Диагностика, трафик и расписание</summary>
    {open&&<Dashboard/>}
  </details>;
}

export function BackupSchedule({children}:{children?:React.ReactNode}){
  const [open,setOpen]=useState(false);
  const query=useOverview();
  const [password,setPassword]=useState('');
  const [draft,setDraft]=useState<Plan|null>(null);
  const cfg=draft??query.data?.backup;
  const save=useMutation({mutationFn:()=>request(base+'/backup',{enabled:cfg?.enabled,hour:cfg?.hour,keep:cfg?.keep,password:password||undefined},'PUT'),
    onSuccess:async()=>{setPassword('');await query.refetch();setDraft(null);}});
  if (!cfg) return <><p>{query.error?.message??'Загрузка расписания…'}</p><div className="panel-grid">{children}</div></>;
  return <>
    <div className="ui-card panel-switch"><div><h2>По расписанию</h2><small>Время задаётся в настройках расписания</small></div>
      <Switch label="По расписанию" checked={!!query.data?.backup.enabled} disabled={save.isPending} onChange={enabled=>{setDraft({...cfg,enabled});setOpen(true)}}/>
    </div>
    <div className="panel-grid"><PanelCard icon={<Database/>} title="Расписание" subtitle="Резервные копии" onConfigure={()=>setOpen(true)}
    facts={[['Создание',cfg.enabled?'Каждый день':'Выключено'],['Время',String(cfg.hour).padStart(2,'0')+':00 UTC'],['Хранить',cfg.keep]]}/>
    {children}</div>
    <Drawer open={open} title="Расписание" busy={save.isPending} onClose={()=>{setOpen(false);setDraft(null);setPassword('')}}>
    <form className="ui-card ui-panel space-y-3 text-sm" onSubmit={e=>{e.preventDefault();save.mutate();}}>
    <h2 className="ui-card-title">Автоматические копии</h2>
    <label className="flex gap-2"><input type="checkbox" checked={cfg.enabled} onChange={e=>setDraft({...cfg,enabled:e.target.checked})}/>Ежедневно проверять восстановление в отдельной базе</label>
    {cfg.enabled&&<div className="flex flex-wrap gap-3">
      <label>Час UTC <input required className={field+' w-20'} type="number" min={0} max={23} value={cfg.hour} onChange={e=>setDraft({...cfg,hour:Number(e.target.value)})}/></label>
      <label>Хранить копий <input required className={field+' w-20'} type="number" min={1} max={90} value={cfg.keep} onChange={e=>setDraft({...cfg,keep:Number(e.target.value)})}/></label>
      <input type="password" autoComplete="new-password" aria-label="Пароль автоматических копий" placeholder="Пароль от 12 символов" className={field}
        required={!query.data?.backup.enabled} minLength={12} maxLength={256} value={password} onChange={e=>setPassword(e.target.value)}/>
      <p>Сохраните пароль отдельно. Панель хранит его в зашифрованном виде. При отключении расписания сохранённый пароль удаляется.</p>
    </div>}
    <button className="ui-button ui-button-primary" disabled={save.isPending}>Сохранить расписание</button>
    {cfg.last && <p>{formatTime(cfg.last.at)} · {cfg.last.ok?'Восстановление проверено':'Ошибка проверки копии'}</p>}
    {save.error && <p role="alert">{save.error.message}</p>}{save.isSuccess&&<p role="status">Настройки сохранены</p>}
  </form></Drawer></>;
}

function WarpNode({node,onRotate,disabled,batch,checking}: {node:NodeInfo; batch?:Result; checking:boolean;onRotate?:()=>void;disabled:boolean}) {
  const confirm = useConfirm();
  const check = useMutation({mutationFn:()=>request<Result>(base+'/'+node.id+'/check',{},'POST')});
  const latest = batch && batch.at > (check.data?.at ?? 0) ? batch : check.data;
  const warp = latest && latest.at >= (node.warp?.at ?? 0) ? latest.warp : node.warp;
  return <PanelCard icon={<CountryFlag code={node.country}/>} title={node.name}
    subtitle={check.error && !batch ? 'Ошибка проверки' : latest && !latest.connected ? 'Узел недоступен' :
      !warp ? 'Нет проверки' : warp.ok ? 'WARP работает' : 'Проверка WARP не прошла'}
    facts={[['Регион',countryName(warp?.country)],['IP выхода',warp?.ip],['Проверка',warp?.at ? formatTime(warp.at) : null]]}>
    {onRotate && <button className="panel-action" disabled={disabled || check.isPending} onClick={async()=>{
      if (await confirm({title:'Переподключить WARP?',description:'Соединения через WARP на активном узле могут прерваться. Смена IP не гарантируется.',confirmText:'Переподключить',tone:'warning'})) {
        check.reset();
        onRotate();
      }
    }}>Переподключить</button>}
    <button className="ui-button ui-button-secondary" disabled={checking || check.isPending || disabled && !!onRotate} onClick={()=>check.mutate()}>
      <RefreshCw size={16}/>{check.isPending?'Проверяем…':'Проверить'}
    </button>
  </PanelCard>;
}

export function WarpNodes({activeId,disabled,onRotate,batch,checking=false}:{batch?:Record<number,Result>;checking?:boolean;activeId?:number|null;disabled:boolean;onRotate:()=>void}) {
  const [editing,setEditing]=useState(false);
  const [dirty,setDirty]=useState(false);
  const confirm = useConfirm();
  const close = async () => {
    if (dirty && !await confirm({title:'Закрыть настройки?', description:'Несохранённые изменения будут потеряны.', confirmText:'Закрыть', tone:'warning'})) return;
    setDirty(false);
    setEditing(false);
  };
  const query = useOverview();
  const client=useQueryClient();
  const recovery=useMutation({mutationFn:(enabled:boolean)=>request<Policy>(base+'/policy',{...query.data!.policy,recover_warp:enabled},'PUT'),
    onSuccess:()=>client.invalidateQueries({queryKey:['node-insights']})});
  if (!query.data) return query.isError ? <p role="alert">Нет данных мониторинга узлов</p> : null;
  return <>
    <div className="ui-card panel-switch"><div><h2>Автовосстановление WARP</h2>
      <small>{query.data.policy.recover_warp ? 'Включено' : 'Выключено'} · Для активного узла</small></div>
      <div className="flex items-center gap-3"><button className="ui-button ui-button-secondary" onClick={()=>setEditing(true)}>Настроить</button>
      <Switch label="Автовосстановление WARP" checked={query.data.policy.recover_warp} disabled={recovery.isPending} onChange={value=>recovery.mutate(value)}/></div>
      {recovery.error && <p role="alert">{recovery.error.message}</p>}
      {editing && <Drawer title="Автовосстановление WARP" onClose={close} dirty={dirty}><PolicyEditor expanded onDraft={setDirty} overview={query.data}/></Drawer>}
    </div>
    <div className="panel-grid">{query.data.nodes.map(node=><WarpNode key={node.id} node={node} batch={batch?.[node.id]} checking={checking} disabled={disabled || checking} onRotate={activeId===node.id?onRotate:undefined}/>)}</div>
  </>;
}
