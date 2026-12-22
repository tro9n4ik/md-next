import { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { Activity, RefreshCw } from 'lucide-react';
import { request } from '../utils/operations';

const base = '/api/v1/node-insights';
const field = 'rounded-lg border border-neutral-200 bg-transparent px-3 py-2 text-sm';
type Slot = {node_id:number; start:string; end:string};
type Policy = {recover_warp:boolean; smart:boolean; preflight:boolean; warp_ids:number[]; capacity:Record<number,number>; schedule:Slot[]};
type Warp = {ok:boolean; ip?:string; country?:string; at:number};
type NodeInfo = {probe?:string; id:number; name:string; country?:string; geo:{country?:string;city?:string;asn?:number;provider?:string}; warp?:Warp};
type Change = {at:string; previous:number|null; target:number|null; reason:string};
type Plan = {enabled:boolean;hour:number;keep:number;last?:{at:number;ok:boolean}};
type Overview = {nodes:NodeInfo[]; policy:Policy; changes:Change[]; mode:string; backup:Plan};
type Metric = {at:number;up?:number;down?:number;load?:number;loss?:number;warp?:number};
type Result = {node_id:number;connected:boolean;latency:number;egress?:[boolean,number];warp?:Warp;loss?:number;at:number};
const reasons:Record<string,string> = {manual:'Вручную',schedule:'Расписание',quality:'Качество канала',failback:'Возврат на основную',node_unhealthy:'Сбой узла',all_nodes_unhealthy:'Нет доступных узлов',route_unset:'Запуск маршрута'};
const formatTime = (ts:number) => new Date(ts*1000).toLocaleString('ru-RU');
const status = (w?:Warp) => !w ? 'Нет проверки' : w.ok ? ['Работает',w.country,w.ip].filter(Boolean).join(' · ') : 'Не прошёл проверку';

function useOverview() {
  return useQuery({queryKey:['node-insights'],queryFn:()=>request<Overview>(base),refetchInterval:60000});
}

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
      <div><p>{[geo.country||node.country,geo.city,geo.provider,geo.asn && 'AS'+geo.asn].filter(Boolean).join(' · ')||'Нет данных GeoIP'} · <a href="https://db-ip.com/" rel="noreferrer" target="_blank">DB-IP</a></p>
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
      <Chart title="Загрузка канала" unit="%" color="#0284c7" points={data.map(p=>({at:p.at,value:p.load}))}/>
      <Chart title="Потери ICMP" unit="%" color="#d97706" points={data.map(p=>({at:p.at,value:p.loss}))}/>
      <Chart title="Успешные проверки WARP" unit="%" color="#0d9488" points={data.map(p=>({at:p.at,value:p.warp==null?null:p.warp*100}))}/>
    </div>}
    <p className="text-xs text-neutral-500">Для расчёта загрузки укажите скорость канала в настройках ниже. Потери измеряются при выборе по качеству. Пропуски означают отсутствие данных.</p>
  </div>;
}

function PolicyEditor({overview}:{overview:Overview}) {
  const [draft,setDraft]=useState<Policy|null>(null);
  const p=draft??overview.policy;
  const client=useQueryClient();
  const save=useMutation({mutationFn:()=>request<Policy>(base+'/policy',p,'PUT'),onSuccess:async()=>{
    await client.invalidateQueries({queryKey:['node-insights']});setDraft(null);
  }});
  const edit=(change:Partial<Policy>)=>{save.reset();setDraft({...p,...change});};
  const slot=(i:number,change:Partial<Slot>)=>edit({schedule:p.schedule.map((w,index)=>index===i?{...w,...change}:w)});
  return <details className="border-t border-neutral-200 pt-4"><summary className="cursor-pointer font-medium">Мониторинг и правила выбора узла</summary>
    <form className="mt-4 space-y-4" onSubmit={e=>{e.preventDefault();save.mutate();}}>
      <fieldset disabled={save.isPending} className="space-y-4">
        <label className="flex items-center gap-2"><input type="checkbox" checked={p.preflight} onChange={e=>edit({preflight:e.target.checked})}/>Проверять выход в интернет перед переключением</label>
        <label className="flex items-center gap-2"><input type="checkbox" checked={p.smart} onChange={e=>edit({smart:e.target.checked})}/>Выбирать узел по задержке, потерям и загрузке</label>
        <p className="text-xs text-neutral-500">Выбор по качеству и расписание требуют автоматического режима и включают проверку выхода. Ручной прямой выход сохраняется. Текущий режим — {overview.mode==='auto'?'автоматический':'ручной'}.</p>
        <h3 className="font-semibold">Каналы и WARP</h3>
        <label className="flex items-center gap-2"><input type="checkbox" checked={!!p.recover_warp} onChange={e=>edit({recover_warp:e.target.checked})}/>Восстанавливать WARP на активной ноде</label>
        <p>После трёх сбоев подряд при рабочем VPN. Не чаще раза в 30 минут и до трёх раз за 6 часов вместе с проверками Gemini.</p>
        <p>Проверять выбранные ноды каждые три минуты. После двух одинаковых результатов об изменении статуса сообщит Telegram, если включены уведомления о сбоях нод.</p>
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
  return <details className="ui-card ui-panel" onToggle={e=>setOpen(e.currentTarget.open)}>
    <summary className="cursor-pointer font-semibold"><Activity size={18} className="mr-2 inline"/>Диагностика, трафик и расписание</summary>
    {open&&<Dashboard/>}
  </details>;
}

export function BackupSchedule(){
  const query=useOverview();
  const [password,setPassword]=useState('');
  const [draft,setDraft]=useState<Plan|null>(null);
  const cfg=draft??query.data?.backup;
  const save=useMutation({mutationFn:()=>request(base+'/backup',{enabled:cfg?.enabled,hour:cfg?.hour,keep:cfg?.keep,password:password||undefined},'PUT'),
    onSuccess:async()=>{setPassword('');await query.refetch();setDraft(null);}});
  if (!cfg) return <p>{query.error?.message??'Загрузка расписания…'}</p>;
  return <form className="ui-card ui-panel space-y-3 text-sm" onSubmit={e=>{e.preventDefault();save.mutate();}}>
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
  </form>;
}
