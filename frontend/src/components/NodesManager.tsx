import { Settings2 as NodeSettings, ArrowRight as SelectNode } from 'lucide-react';
import { SpeedCard, SpeedControls } from './NodeSpeed';
import { useNodeSpeed, recentSpeed } from '../utils/useNodeSpeed';
import { ChannelLoad } from './NodeInsights';
import {cityName} from '../utils/location';
import {useOverview} from '../utils/nodeOverview';
import NodeInsights from './NodeInsights';
import { useConfirm } from '../contexts/ConfirmationContext';
import Switch from './ui/Switch';
import React, { useEffect, useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { Activity, RotateCcw, ChevronDown, Copy, Check, Plus, Trash2, AlertTriangle, ArrowRight, ArrowUp, ArrowDown, RefreshCw, Server, ShieldCheck, Users, Globe, KeyRound, ExternalLink, Pencil } from 'lucide-react';
import CountryFlag from './ui/CountryFlag';
import Drawer from './ui/Drawer';
import { apiFetch } from '../utils/api';
import { panelPolling, panelPollNotice } from '../utils/panelPolling';
import { useCurrentUser } from '../contexts/AuthContext';

interface NodeData {
  hosting_url?: string | null;
  id: number;
  name: string;
  host?: string | null;
  port?: number | null;
  protocol?: string | null;
  transport?: string;
  is_active: boolean;
  is_enabled: boolean;
  status: string;
  priority: number;
  ping_ms: number;
  last_seen?: string;
  country_code?: string | null;
}

interface FailoverSettings {
  mode: 'manual' | 'auto';
  ping_threshold_ms: number;
  failure_count: number;
  interval_s: number;
  failback: boolean;
  failback_stable_checks: number;
  cooldown_s: number;
  fallback_action: 'direct' | 'keep';
}

interface RouteData {
  server: { hostname: string; public_ip: string };
  vpn: { xray: boolean; awg: boolean };
  active_node: { id: number; name: string; ip: string; ping_ms: number; status: string } | null;
  manual_direct: boolean;
  next_candidate: { id: number; name: string; ip: string; ping_ms: number; status: string } | null;
  failover_mode: string;
  fallback_action: string;
}

interface RouteCheckResult {
  active_node: { id: number; name: string; host: string } | null;
  manual_direct: boolean;
  exit_ip: string;
  country?: string | null;
  warp?: string | null;
  checked_at: string;
}

interface NodeInviteItem {
  id: number;
  name: string;
  created_at: string;
  expires_at: string;
  used_at?: string;
  revoked: boolean;
}

interface GeneratedInvite {
  id: number;
  name: string;
  token: string;
  expires_at: string;
}

function safeHostingLink(value?: string | null): string | null {
  const text = value?.trim();
  if (!text || /[\\\s]/.test(text)) return null;
  try {
    const url = new URL(/^[\w-]+(?:\.[\w-]+)+(?::\d+)?(?:[/?#]|$)/.test(text) ? 'https://'+text : text);
    return ['http:', 'https:'].includes(url.protocol) && !url.username && !url.password ? url.href : null;
  } catch { return null; }
}

const NumberField: React.FC<{ label: string; value: number; onChange: (value: number) => void; unit?: string; min?: number; max: number; disabled?: boolean }> = ({ label, value, onChange, unit, min = 0, max, disabled }) => (
  <label className="reserve-row">
    {label}
    <span className="reserve-number">
      <input required disabled={disabled} aria-label={unit ? `${label}, ${unit}` : label} type="number" min={min} max={max} value={value}
        onChange={event => onChange(Number(event.target.value))} />
      {unit && <span>{unit}</span>}
    </span>
  </label>
);

export const NodesManager: React.FC = () => {
  const user = useCurrentUser();
  return user.role === 'admin' ? <AdminNodesManager /> : <PublicNodes />;
};

interface PublicNode {
  id: number;
  name: string;
  country?: string | null;
  status: string;
  is_online: boolean;
  last_seen?: string | null;
}

function PublicNodes() {
  const query = useQuery({ queryKey: ['publicNodes'], ...panelPolling<PublicNode[]>('/api/v1/nodes') });
  const notice = panelPollNotice(query);
  return <div className="nodes-workspace">
    <header className="dashboard-heading"><div><h1>Узлы</h1><p>Доступность серверов</p></div>
      <button className="ui-button ui-button-secondary" onClick={() => { void query.refetch(); }} disabled={query.isFetching}><RefreshCw size={16} />Обновить</button>
    </header>
    {notice && <p role="status" className="text-sm text-amber-700">{notice}</p>}
    {query.isPending && !notice && <p>Загрузка нод…</p>}
    {query.data?.length === 0 && !notice && <p>Узлы ещё не подключены.</p>}
    <ul aria-label="Список нод" className="node-list">{query.data?.map(node => <li key={node.id} className="node-list-row">
      <div><CountryFlag code={node.country} /><p>{node.name}</p></div>
      <p className="text-sm text-neutral-500">Скрыт политикой доступа</p>
      <p>{node.is_online ? 'В сети' : 'Не в сети'}</p>
    </li>)}</ul>
  </div>;
}

const componentLabels:Record<string,string> = {xray:'Xray',warp:'Cloudflare WARP',control:'Управление WARP',speed:'Замер скорости · iperf3'};
const updateStates:Record<string,string> = {
  checking:'Проверка версии',applying:'Установка',verifying:'Проверка службы',restoring:'Восстановление',
  pending:'Ожидание', current:'Актуально', updated:'Обновлено', available:'Есть обновление',
  absent:'Не установлен', blocked:'Нет безопасного пути обновления или пакет удерживается',
  download:'Ошибка загрузки или проверки выпуска', incompatible:'Конфигурация несовместима',
  error:'Ошибка проверки или обновления', index:'Недоступен каталог пакетов',
  rollback:'Прежняя версия восстановлена', critical:'Проверьте восстановление на VPS',
};
type SshJob = {log?:{at:number;text:string}[];components?:Record<string,{state:string;old?:string;new?:string}>; node_id?:number; host:string; name:string; running:boolean; stage:string; success?:boolean; warning?:string};

function SshInstall({node}:{node?:NodeData}) {
  const cache = useQueryClient();
  const [host,setHost] = useState(node?.host || '');
  const [port,setPort] = useState('22');
  const [username,setUsername] = useState('root');
  const [name,setName] = useState(node?.name || '');
  const [transport,setTransport] = useState('hysteria2');
  const [started,setStarted] = useState(false);
  const [components,setComponents] = useState(Object.keys(componentLabels));
  const confirm=useConfirm();
  const target = {host:host.trim(),port:Number(port)};
  const key = useQuery({
    queryKey:['node-ssh-key',target],
    enabled:node ? !!host && Number(port)>0 && Number(port)<=65535 : /^(?:[0-9]{1,3}\.){3}[0-9]{1,3}$/.test(target.host) && target.port > 0 && target.port <= 65535,
    retry:false, refetchOnWindowFocus:false,
    queryFn:async ({signal})=>{
      const r=await apiFetch('/api/v1/migration/fingerprint',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(target),signal});
      if(!r.ok) throw new Error('Проверьте публичный IPv4 и порт SSH.');
      return (await r.json()).fingerprint as string;
    },
  });
  const status=useQuery({
    queryKey:['node-ssh-status'],
    queryFn:async ()=>{
      const r=await apiFetch('/api/v1/nodes/ssh/status',{cache:'no-store'});
      if(!r.ok) throw new Error('Статус задачи недоступен');
      return await r.json() as SshJob[];
    },
    refetchInterval:q=>q.state.data?.[0]?.running ? 1000 : false,
  });
  const latest=status.data?.[0];
  const job=latest?.running || latest?.node_id===node?.id ? latest : undefined;
  const logRef=React.useRef<HTMLOListElement>(null);
  useEffect(()=>{
    const log=logRef.current;
    if(log) log.scrollTop=log.scrollHeight;
  },[job?.log?.length]);
  useEffect(()=>{
    if(job && !job.running) {
      void cache.invalidateQueries({queryKey:['nodes']});
      void cache.invalidateQueries({queryKey:['nodeInvites']});
    }
  },[cache,job]);
  const start=useMutation({
    mutationFn:async ({form,check}:{form:HTMLFormElement;check:boolean})=>{
      const field=form.elements.namedItem('password') as HTMLInputElement;
      const body=JSON.stringify({...target,username:username.trim(),name:name.trim(),transport,fingerprint:key.data,password:field.value,...(node?{components,check}:{})});
      field.value='';
      const res=await apiFetch(node ? `/api/v1/nodes/${node.id}/ssh/update` : '/api/v1/nodes/ssh/install',{method:'POST',headers:{'Content-Type':'application/json'},body});
      if(!res.ok){
        const detail=(await res.json().catch(()=>({}))).detail;
        throw new Error(typeof detail==='string'?detail:'Не удалось запустить задачу. Проверьте данные сервера.');
      }
      return await res.json() as SshJob;
    },
    onSuccess:data=>{cache.setQueryData(['node-ssh-status'],[data]);setStarted(!node);},
  });
  const input="mt-1 w-full rounded-lg border p-3";
  return <div className="space-y-4 text-sm">
    {status.isError && <p role="alert">{status.error.message}</p>}
    {job && <div role="status" className="rounded-xl border p-4"><strong>{job.name} · {job.host}</strong><p>{job.stage}</p>{job.warning && <p>{job.warning}</p>}
      {job.components && <dl className="my-2">{Object.entries(job.components).map(([id,item])=><div key={id} className="border-t py-2">
        <dt className="font-medium">{componentLabels[id]}</dt>
        <dd>{item.old}{item.new && item.old!==item.new && ' → '+item.new} {updateStates[item.state]}</dd>
      </div>)}</dl>}
      {job.log && <div className="mt-3"><strong>Журнал выполнения</strong>
        <ol ref={logRef} role="log" aria-label="Журнал выполнения" className="mt-2 max-h-56 overflow-y-auto rounded-lg bg-slate-950 p-3 font-mono text-xs text-slate-100">
          {job.log.map((entry,i)=><li key={i} className="flex gap-2 py-1">
            <time className="text-emerald-300" dateTime={new Date(entry.at).toISOString()}>{new Date(entry.at).toLocaleTimeString('ru-RU')}</time><span>{entry.text}</span>
          </li>)}
        </ol>
      </div>}
      {job.running && <p>После запуска службы окно можно закрыть.</p>}
      {started && !job.running && <button className="ui-button ui-button-secondary" onClick={()=>setStarted(false)}>Добавить другой узел</button>}
    </div>}
    {!job?.running && !started && <form className="space-y-4" onSubmit={async e=>{
      e.preventDefault();
      const form=e.currentTarget;
      const check=(e.nativeEvent as SubmitEvent).submitter?.getAttribute('value')==='check';
      if(node && !check && !await confirm({title:'Обновить узел '+node.name+'?',description:'Возможен перерыв связи. Обновятся выбранные компоненты. Если узел активен, заранее выберите резервный маршрут.',confirmText:'Обновить'}))return;
      start.mutate({form,check});
    }}>
      {node ? <fieldset className="space-y-2"><legend className="font-semibold">Компоненты · {node.host}</legend>
        {Object.entries(componentLabels).map(([id,label])=><label key={id} className="flex items-center gap-2">
          <input type="checkbox" checked={components.includes(id)} onChange={e=>setComponents(e.target.checked?[...components,id]:components.filter(k=>k!==id))}/>{label}
        </label>)}
        <p>Обновляются только установленные компоненты. Проверка обновит каталог APT без установки пакетов. Пароль потребуется для каждого запуска.</p>
      </fieldset> : <>
      <p>Нужен чистый VPS с Ubuntu или Debian. Панель установит Xray и зарегистрирует узел. При автоматическом выборе маршрута он может принять трафик.</p>
      <label className="block">Название узла<input className={input} required maxLength={80} value={name} onChange={e=>setName(e.target.value)}/></label>
      <label className="block">IPv4 сервера<input className={input} required value={host} onChange={e=>setHost(e.target.value.trim())}/></label></>}
      <label className="block">Пользователь SSH<input className={input} value={username} required maxLength={64} autoComplete="username" onChange={e=>setUsername(e.target.value)}/></label>
      {username.trim()!=='root' && <p>Нужен sudo без терминала. Подойдёт тот же пароль, что и для SSH, или sudo без пароля.</p>}
      <label className="block">Пароль SSH<input className={input} type="password" required name="password" autoComplete="new-password" maxLength={512}/></label>
      <details><summary>Параметры подключения</summary>
        <label className="block">Порт SSH<input type="number" min={1} max={65535} className={input} value={port} onChange={e=>setPort(e.target.value)} required/></label>
        {!node && <label className="block">Транспорт<select className={input} value={transport} onChange={e=>setTransport(e.target.value)}><option value="hysteria2">Hysteria 2 · UDP 443</option><option value="xray">VLESS Reality · TCP 443</option></select></label>}
      </details>
      {!node && <p>Откройте {transport==='hysteria2'?'UDP':'TCP'} 443 у провайдера.</p>}
      {key.isFetching && <p>Получаем ключ SSH…</p>}
      {key.isError && <button type="button" onClick={()=>void key.refetch()}>{key.error.message} Повторить</button>}
      {key.data && <div className="space-y-2"><code className="block break-all">{key.data}</code><label><input key={target.host+port+key.data} required type="checkbox"/> Я сверил отпечаток SSH с консолью VPS или данными провайдера</label></div>}
      {start.isError && <p role="alert">{start.error.message}</p>}
      {node && <button type="submit" value="check" className="ui-button ui-button-secondary w-full" disabled={!components.length || !key.data || key.isFetching || key.isError || start.isPending}>Проверить версии</button>}
      <button type="submit" value="apply" className="ui-button ui-button-primary w-full" disabled={!components.length || !key.data || key.isFetching || key.isError || start.isPending || !name.trim() || !username.trim()}>{start.isPending?'Подключаемся…':node?'Обновить выбранное':'Установить узел'}</button>
    </form>}
  </div>;
}

function AwgSetup({ scripts }: { scripts: {panel:string; node:string; port:number} }) {
  const [panel, setPanel] = useState('');
  const [remote, setRemote] = useState('');
  const [message, setMessage] = useState('');
  const valid = (value:string) => /^[A-Za-z0-9+/]{43}=$/.test(value);
  async function copy(script:string, key:string, step:number) {
    if (step !== 1 && !valid(key)) return;
    try {
      await navigator.clipboard.writeText("bash <<'MDNEXT_AWG'\n" + script.replace('__KEY__',key) + "\nMDNEXT_AWG");
      setMessage('Скопирована команда для шага ' + step);
    } catch { setMessage('Разрешите доступ к буферу обмена'); }
  }
  return <details>
    <summary className="cursor-pointer">Подготовить туннель AmneziaWG</summary>
    <div className="space-y-3 py-3">
      <p>Откройте UDP {scripts.port} на узле. Выполняйте команды от root по порядку. Вставляйте только открытые ключи из вывода команд.</p>
      <button type="button" className="ui-button ui-button-secondary" onClick={()=>copy(scripts.panel,'',1)}>1. Скопировать команду для панели</button>
      <label className="block">Открытый ключ панели<input className="w-full rounded-lg border p-2" value={panel} onChange={e=>setPanel(e.target.value.trim())}/></label>
      <button type="button" disabled={!valid(panel)} className="ui-button ui-button-secondary" onClick={()=>copy(scripts.node,panel,2)}>2. Скопировать команду для узла</button>
      <label className="block">Открытый ключ узла<input className="w-full rounded-lg border p-2" value={remote} onChange={e=>setRemote(e.target.value.trim())}/></label>
      <button type="button" disabled={!valid(remote) || !valid(panel) || remote === panel} className="ui-button ui-button-secondary" onClick={()=>copy(scripts.panel,remote,3)}>3. Завершить настройку на панели · копировать</button>
      <p role="status">{message}</p>
    </div>
  </details>;
}

function NodeChannel({ node }: { node: NodeData }) {
  const cache = useQueryClient();
  const confirm = useConfirm();
  const [choice, setChoice] = useState('');
  const [pin, setPin] = useState('');
  const [copy, setCopy] = useState('');
  const url = `/api/v1/nodes/${node.id}/channel`;
  const status = useQuery({
    queryKey: ['node-channel', node.id, node.protocol],
    queryFn: async () => {
      const response = await apiFetch(url);
      if (!response.ok) throw new Error('Не удалось получить параметры канала');
      return await response.json() as { active: string; reserve?: string; available: string[]; automatic: boolean; script: string; awg: {panel:string; node:string; port:number} };
    },
  });
  const change = useMutation({
    mutationFn: async (data: { target: string; automatic: boolean; pin?: string }) => {
      const res = await apiFetch(url, { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify(data) });
      if (!res.ok) {
        const error = await res.json().catch(() => null);
        throw new Error(typeof error?.detail === 'string' ? error.detail : 'Не удалось изменить канал');
      }
    },
    onSuccess: async () => {
      setChoice(''); setPin('');
      await Promise.all([cache.invalidateQueries({queryKey:['nodes']}), cache.invalidateQueries({queryKey:['node-channel',node.id]})]);
    },
  });
  const info = status.data;
  if (status.isError) return <p role="alert">{status.error.message}</p>;
  if (!info) return <p>Проверяем каналы…</p>;
  const labels: Record<string,string> = {xray:'VLESS Reality',hysteria2:'Hysteria 2',awg:'VLESS через AmneziaWG'};
  const options = Object.keys(labels).filter(key => key !== info.active && (key !== 'awg' || node.id <= 16383));
  const target = options.includes(choice) ? choice : options[0];
  const label = labels[target];
  const setup = target === 'hysteria2' && !info.available.includes(target);
  if (!info.script) return <p>Подключён только канал Hysteria 2.</p>;
  const peer = 4 * node.id + 2;
  return <fieldset disabled={change.isPending} className="space-y-3 my-4 text-sm">
    <legend className="font-semibold">Канал связи с узлом</legend>
    <p>Сейчас используется {labels[info.active]}</p>
    <select aria-label="Новый канал" className="w-full rounded-lg border p-2" value={target} onChange={e=>setChoice(e.target.value)}>
      {options.map(key=><option key={key} value={key}>{labels[key]}</option>)}
    </select>
    {target === 'awg' && <p>Требуется настроенный туннель mdlink{node.id} на панели. Адрес узла внутри AWG — 10.243.{Math.floor(peer / 256)}.{peer % 256}. Вход Reality должен принимать подключения через туннель.</p>}
    {target === 'awg' && info.awg?.panel && <AwgSetup scripts={info.awg}/>}
    {setup && <>
      <p>Откройте UDP 443. Выполните команду от root на узле {node.host}. Прежний вход Reality останется включённым.</p>
      <button className="ui-button ui-button-secondary" onClick={async () => {
        try {
          await navigator.clipboard.writeText("bash <<'MDNEXT_HY2'\n" + info.script + "\nMDNEXT_HY2");
          setCopy('Команда скопирована');
        } catch { setCopy('Разрешите доступ к буферу обмена'); }
      }}>Скопировать команду</button>
      <span role="status">{copy}</span>
      <label className="block">Отпечаток SHA-256 из консоли узла
        <input className="mt-2 w-full rounded-lg border p-3" value={pin} onChange={e=>setPin(e.target.value.trim().toLowerCase())} maxLength={64}/>
      </label>
    </>}
    {info.reserve && <label className="flex items-center gap-2"><input type="checkbox" checked={info.automatic}
      onChange={e=>change.mutate({target:info.active,automatic:e.target.checked})}/>При сбое переключаться на {labels[info.reserve]}</label>}
    <button className="ui-button ui-button-primary" disabled={setup && !/^[a-f0-9]{64}$/.test(pin)}
      onClick={async () => {
        if (await confirm({title: 'Переключить на ' + label + '?', description:'Сначала панель проверит выход. При смене канала возможен краткий обрыв подключений.',confirmText:'Проверить и переключить'}))
          change.mutate({target,automatic:info.automatic,pin:setup ? pin : undefined});
      }}>{change.isPending ? 'Применяем…' : 'Перейти на ' + label}</button>
    {change.isError && <p role="alert">{change.error.message}</p>}
  </fieldset>;
}

const AdminNodesManager: React.FC = () => {
  const confirm = useConfirm();
  const queryClient = useQueryClient();
  const [copied, setCopied] = useState(false);
  const [copyError, setCopyError] = useState('');
  const [updateId,setUpdateId] = useState<number>();
  const [sshMode,setSshMode] = useState(true);
  const [createModalOpen, setCreateModalOpen] = useState(false);
  const [transport, setTransport] = useState<'xray' | 'hysteria2'>('xray');
  const [inviteName, setFormInviteName] = useState('Новый узел');
  const [hostingUrl, setHostingUrl] = useState('');
  const [hostingNode, setHostingNode] = useState<NodeData | null>(null);
  const [hostingDraft, setHostingDraft] = useState('');
  const [ttlHours, setFormTtlHours] = useState(24);
  const [generatedInvite, setGeneratedInvite] = useState<GeneratedInvite | null>(null);
  const [inviteCleanupNotice, setInviteCleanupNotice] = useState('');

  const [nodeToDelete, setNodeToDelete] = useState<NodeData | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [clusterError, setClusterError] = useState<string | null>(null);
  const [failoverNotice, setFailoverNotice] = useState('');
  const [failoverDraft, setFailoverForm] = useState<FailoverSettings | null>(null);
  const [routeCheckState, setRouteCheckState] = useState<{ key: string; result: RouteCheckResult } | null>(null);
  const [now, setNow] = useState(Date.now);

  const overview = useOverview();
  const speed = useNodeSpeed();
  const nodesQuery = useQuery({
    queryKey: ['nodes'],
    ...panelPolling<NodeData[]>('/api/v1/nodes'),
  });
  const { data: nodes = [], isPending: nodesLoading, refetch: reloadNodes } = nodesQuery;
  const nodesNotice = panelPollNotice(nodesQuery);

  const routeQuery = useQuery({
    queryKey: ['clusterRoute'],
    ...panelPolling<RouteData>('/api/v1/cluster/route'),
  });
  const { data: route, refetch: reloadRoute } = routeQuery;
  const routeNotice = panelPollNotice(routeQuery);

  const { data: failoverSettings, isError: failoverError, refetch: reloadFailover } = useQuery<FailoverSettings>({
    queryKey: ['clusterFailover'],
    queryFn: async () => {
      const res = await apiFetch('/api/v1/cluster/failover');
      if (!res.ok) throw new Error('Не удалось загрузить настройки автопереключения');
      return res.json();
    },
  });

  const failoverForm = failoverDraft ?? failoverSettings;
  const routeKey = `${route?.active_node?.id}:${route?.manual_direct}`;
  const routeCheck = routeCheckState?.key === routeKey ? routeCheckState.result : null;
  const setRouteCheck = (result: RouteCheckResult | null) => setRouteCheckState(result ? { key: `${result.active_node?.id}:${result.manual_direct}`, result } : null);
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  const activeNodeMutation = useMutation({
    mutationFn: async (nodeId: number | null) => {
      const res = await apiFetch('/api/v1/cluster/active-node', {
        method: 'PUT', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ node_id: nodeId }),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(body.detail || 'Не удалось переключить маршрут');
      return body;
    },
    onSuccess: () => {
      setClusterError(null);
      setRouteCheck(null);
      queryClient.invalidateQueries({ queryKey: ['clusterRoute'] });
      queryClient.invalidateQueries({ queryKey: ['nodes'] });
      queryClient.invalidateQueries({ queryKey: ['warp-target'] });
      queryClient.invalidateQueries({ queryKey: ['warp-status'] });
      queryClient.invalidateQueries({ queryKey: ['telegramSettings'] });
    },
    onError: (error: Error) => setClusterError(error.message),
  });

  const routeCheckMutation = useMutation({
    mutationFn: async () => {
      const res = await apiFetch('/api/v1/cluster/route/check', { method: 'POST' });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(body.detail || 'Не удалось проверить фактический выход');
      return body as RouteCheckResult;
    },
    onSuccess: result => { setRouteCheck(result); setClusterError(null); },
    onError: (error: Error) => setClusterError(error.message),
  });

  const reorderMutation = useMutation({
    mutationFn: async (ids: number[]) => {
      const res = await apiFetch('/api/v1/nodes/reorder', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ids }),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(body.detail || 'Не удалось изменить приоритет нод');
    },
    onSuccess: () => { void queryClient.invalidateQueries({ queryKey: ['nodes'] }); void queryClient.invalidateQueries({ queryKey: ['clusterRoute'] }); },
    onError: (error: Error) => setClusterError(error.message),
  });

  const failoverMutation = useMutation({
    onMutate: () => setFailoverNotice(''),
    mutationFn: async (settings: FailoverSettings) => {
      const res = await apiFetch('/api/v1/cluster/failover', {
        method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(settings),
      }, 'nodes-failover-form');
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(body.detail || 'Не удалось сохранить настройки');
      return body as FailoverSettings;
    },
    onSuccess: (data) => {
      queryClient.setQueryData(['clusterFailover'],data);
      setFailoverForm(null);
      setFailoverNotice('Настройки сохранены.');
      setClusterError(null);
      queryClient.invalidateQueries({ queryKey: ['clusterFailover'] });
      queryClient.invalidateQueries({ queryKey: ['clusterRoute'] });
    },
    onError: (error: Error) => setClusterError(error.message),
  });

  const { data: invites = [], isPending: invitesLoading, isError: invitesError, refetch: reloadInvites } = useQuery<NodeInviteItem[]>({
    queryKey: ['nodeInvites'],
    refetchInterval: 30000,
    queryFn: async () => {
      const res = await apiFetch('/api/v1/nodes/invites');
      if (!res.ok) throw new Error('Не удалось загрузить приглашения');
      return res.json();
    }
  });

  const createInviteMutation = useMutation({
    mutationFn: async (payload: { name: string; ttl_hours: number; hosting_url: string; transport: typeof transport }) => {
      const res = await apiFetch('/api/v1/nodes/invites', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      if (!res.ok) { const error = await res.json().catch(() => null); throw new Error(typeof error?.detail === 'string' ? error.detail : 'Проверьте название и ссылку на хостера'); }
      return res.json();
    },
    onSuccess: (data: GeneratedInvite) => {
      queryClient.invalidateQueries({ queryKey: ['nodeInvites'] });
      setGeneratedInvite(data);
    }
  });

  const revokeInviteMutation = useMutation({
    mutationFn: async (id: number) => {
      const res = await apiFetch(`/api/v1/nodes/invites/${id}`, { method: 'DELETE' });
      if (!res.ok) throw new Error('Не удалось отозвать приглашение');
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['nodeInvites'] })
  });

  const clearInviteHistoryMutation = useMutation({
    mutationFn: async () => {
      const res = await apiFetch('/api/v1/nodes/invites/history', { method: 'DELETE' });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Не удалось очистить историю приглашений');
      return data as { deleted: number };
    },
    onMutate: () => setInviteCleanupNotice(''),
    onSuccess: (data) => {
      setInviteCleanupNotice(data.deleted ? `Удалено приглашений: ${data.deleted}. Действующие приглашения сохранены.` : 'Нет завершённых приглашений для удаления. Действующие приглашения сохранены.');
      void queryClient.invalidateQueries({ queryKey: ['nodeInvites'] });
    },
    onError: (error: Error) => setInviteCleanupNotice(error.message),
  });

  const deleteNodeMutation = useMutation({
    mutationFn: async (id: number) => {
      setDeleteError(null);
      const res = await apiFetch(`/api/v1/nodes/${id}`, { method: 'DELETE' });
      if (!res.ok) {
        let errMessage = `Не удалось удалить ноду (HTTP ${res.status}).`;
        if (res.status === 502 || res.status === 503 || res.status === 504) {
          errMessage += ' Сервер не завершил операцию. Обновите список узлов и проверьте состояние ноды перед повтором.';
        } else if (res.status >= 500) {
          errMessage += ' Внутренняя ошибка сервера. Проверьте журнал панели.';
        }
        try {
          const data = await res.json();
          if (typeof data.detail === 'string' && data.detail.trim()) errMessage = data.detail;
        } catch {}
        throw new Error(errMessage);
      }
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['nodes'] });
      queryClient.invalidateQueries({ queryKey: ['clusterRoute'] });
      queryClient.invalidateQueries({ queryKey: ['clients'] });
      queryClient.invalidateQueries({ queryKey: ['clientExitRoute'] });
      queryClient.invalidateQueries({ queryKey: ['clientExitOptions'] });
      setNodeToDelete(null);
      setDeleteError(null);
    },
    onError: (err: Error) => {
      setDeleteError(err.message);
    }
  });

  const joinCommand = generatedInvite
    ? `(f=$(mktemp) || exit 1; trap 'rm -f -- "$f"' EXIT; curl -q -fsSL --max-redirs 0 --connect-timeout 8 --max-time 20 --retry 2 --retry-all-errors --retry-delay 1 -o "$f" "${window.location.origin}/api/v1/nodes/join?token=${encodeURIComponent(generatedInvite.token)}&part=0" || { echo 'Не удалось скачать загрузчик. Проверьте доступ к панели и срок приглашения.' >&2; exit 1; }; bash "$f")`
    : '';

  const handleCopyCommand = async () => {
    if (!joinCommand) return;
    try {
      await navigator.clipboard.writeText(joinCommand);
      setCopyError(''); setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch { setCopyError('Не удалось скопировать. Выделите команду и скопируйте вручную.'); }
  };

  const handleCloseModal = () => {
    setCopied(false); setCopyError(''); createInviteMutation.reset();
    setSshMode(true);
    setCreateModalOpen(false);
    setGeneratedInvite(null);
    setTransport('xray');
    setFormInviteName('Новый узел');
    setHostingUrl('');
    setFormTtlHours(24);
  };

  const hostingMutation = useMutation({
    mutationFn: async () => {
      const response = await apiFetch(`/api/v1/nodes/${hostingNode!.id}/hosting`, {method: 'PATCH', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({hosting_url: hostingDraft})});
      if (!response.ok) throw new Error('Не удалось сохранить. Проверьте ссылку: нужен адрес HTTP или HTTPS без логина и пароля.');
    },
    onSuccess: () => { setHostingNode(null); void queryClient.invalidateQueries({queryKey: ['nodes']}); },
  });

  const [nodeSearch, setNodeSearch] = useState('');
  const [issuesOnly, setIssuesOnly] = useState(false);
  const visibleNodes = nodes.map((node,index)=>({node,index})).filter(({node})=>
    (!issuesOnly || (node.is_enabled && node.is_active && node.status !== 'healthy')) &&
    [node.name,node.country_code,node.protocol].join(' ').toLowerCase().includes(nodeSearch.toLowerCase().trim()));
  const [configId,setConfigId]=useState<number>();
  const [tools,setTools]=useState(false);
  const activeCountry = nodes.find(node => node.id === route?.active_node?.id)?.country_code;
  const dirtyFailover = !!failoverDraft && JSON.stringify(failoverDraft)!==JSON.stringify(failoverSettings);
  const reserves = nodes.filter(n=>n.is_enabled && n.status==='healthy' && n.id!==route?.active_node?.id)
    .sort((a,b)=>a.priority-b.priority || a.id-b.id);
  const activeInvites = invites.filter(invite => !invite.revoked && !invite.used_at && Date.parse(invite.expires_at) > now);
  const history = invites.filter(invite => invite.revoked || invite.used_at || Date.parse(invite.expires_at) <= now);
  const draftInvite = !generatedInvite && (transport !== 'xray' || inviteName !== 'Новый узел' || ttlHours !== 24 || hostingUrl.trim() !== '');
  const closeInvite = async () => { if (!draftInvite || await confirm({ title: 'Закрыть приглашение?', description: 'Приглашение не будет создано. Заполненные параметры будут потеряны.', confirmText: 'Закрыть форму', cancelText: 'Продолжить заполнение', tone: 'warning' })) handleCloseModal(); };

  return <div className="nodes-workspace">
    <header className="dashboard-heading"><div><div className="dashboard-eyebrow">ВАША СЕТЬ БЕЗ ПЕРЕРЫВОВ</div><h1>Узлы</h1></div><div className="page-actions"><button title="Управление узлами" aria-label="Управление узлами" className="ui-button ui-button-secondary" onClick={()=>setTools(true)}><NodeSettings size={16}/></button><button className="ui-button ui-button-secondary" onClick={() => { void reloadNodes(); void reloadRoute(); void reloadFailover(); void reloadInvites(); }} disabled={nodesLoading}><RefreshCw size={16} />Обновить</button><button onClick={() => { createInviteMutation.reset(); setCreateModalOpen(true); }} className="ui-button ui-button-primary"><Plus size={17} />Добавить узел</button></div></header>
    <section className="ui-card ui-panel node-reserve">
      <div className="flex items-center justify-between gap-3">
        <h2 className="flex items-center gap-2 font-semibold"><ShieldCheck size={19}/>Автопереключение</h2>
      <Switch label="Автопереключение" checked={failoverSettings?.mode==='auto'}
        disabled={!failoverSettings || failoverError || failoverMutation.isPending || dirtyFailover}
        onChange={async enabled=>{
          if (!failoverSettings || !await confirm({title:enabled?'Включить автопереключение?':'Выключить автопереключение?',
            description:enabled?'При сбое активного узла панель сможет сменить маршрут.':'При сбое потребуется выбрать другой узел вручную.',
            confirmText:enabled?'Включить':'Выключить'})) return;
          failoverMutation.mutate({...failoverSettings,mode:enabled?'auto':'manual'});
        }}/>
      </div>
      {failoverError && <p role="alert">Не удалось загрузить параметры. <button className="underline" onClick={()=>reloadFailover()}>Повторить</button></p>}
      {!failoverSettings && !failoverError && <p>Загрузка параметров…</p>}
      {failoverSettings && !failoverError && <>
        <div className="reserve-info">
          <div><small>Текущий выход</small><strong>{route ? route.active_node?.name || 'Прямой выход' : 'Нет данных'}</strong></div>
          <div><small>Доступный резерв по приоритету</small><strong>{nodesLoading || nodesNotice || !route ? 'Нет данных' : reserves.map(n=>n.name).join(' → ') || 'Нет доступных узлов'}</strong></div>
          <div><small>Режим</small><strong>{route?.manual_direct ? 'Прямой выход вручную' : failoverSettings.mode==='auto' ? 'Автоматический' : 'Ручной'}</strong></div>
        </div>
        <p className={!route?.manual_direct && failoverSettings.mode==="auto" ? "reserve-brief" : undefined}>{route?.manual_direct ? 'Прямой выход закреплён вручную. Для возврата к автоматике выберите активный узел.' :
          failoverSettings.mode==='manual' ? 'Проверки продолжаются. При сбое выберите другой узел вручную.' :
          `Проверка каждые ${failoverSettings.interval_s} с · Сбоев подряд до переключения — ${failoverSettings.failure_count} · Порог задержки — ${failoverSettings.ping_threshold_ms} мс`}</p>
        {failoverSettings.mode==='auto' && !route?.manual_direct && <p className="reserve-brief">{failoverSettings.failback ? 'Автовозврат включён.' : 'Автовозврат выключен.'} {failoverSettings.fallback_action==='direct' ? 'Если все узлы недоступны, трафик пойдёт напрямую через основной сервер.' : 'Если все узлы недоступны, текущий маршрут сохранится.'}</p>}
      </>}
      <details>
        <summary>Параметры резервирования<ChevronDown size={18}/>{dirtyFailover && <small>Есть изменения</small>}</summary>
        {failoverForm && <form id="nodes-failover-form" data-editable onSubmit={event => { event.preventDefault(); failoverMutation.mutate(failoverForm); }}>
          <fieldset disabled={failoverMutation.isPending || failoverError} className="reserve-grid">
            <div>
              <h3><Activity size={18}/>Переход на резерв</h3>
              <NumberField label="Порог задержки" unit="мс" value={failoverForm.ping_threshold_ms} min={1} max={60000} onChange={value => setFailoverForm({...failoverForm, ping_threshold_ms: value})} />
              <NumberField label="Интервал проверок" unit="с" value={failoverForm.interval_s} min={5} max={3600} onChange={value => setFailoverForm({...failoverForm, interval_s: value})} />
              <NumberField label="Сбоев подряд" value={failoverForm.failure_count} min={1} max={20} onChange={value => setFailoverForm({...failoverForm, failure_count: value})} />
            </div>
            <div>
              <h3><RotateCcw size={18}/>Возврат и пауза</h3>
              <div className="reserve-row">Возврат на основной узел<Switch label="Возврат на основной узел" checked={failoverForm.failback} onChange={checked => setFailoverForm({...failoverForm, failback: checked})}/></div>
              <NumberField label="Успешных проверок для возврата" disabled={!failoverForm.failback} value={failoverForm.failback_stable_checks} min={1} max={20} onChange={value => setFailoverForm({...failoverForm, failback_stable_checks: value})} />
              <NumberField label="Пауза после переключения" unit="с" value={failoverForm.cooldown_s} max={86400} onChange={value => setFailoverForm({...failoverForm, cooldown_s: value})} />
            </div>
            <fieldset className="reserve-choice">
              <legend>Если все узлы недоступны</legend>
              <label><input type="radio" name="fallback" checked={failoverForm.fallback_action==='keep'} onChange={()=>setFailoverForm({...failoverForm,fallback_action:'keep'})}/>
                <span>Сохранить маршрут<small>Выход останется прежним. Связь может прерваться.</small></span></label>
              <label><input type="radio" name="fallback" checked={failoverForm.fallback_action==='direct'} onChange={()=>setFailoverForm({...failoverForm,fallback_action:'direct'})}/>
                <span>Перейти на прямой выход<small>Сайты увидят IP основного сервера.</small></span></label>
            </fieldset>
          </fieldset>
          <div className="reserve-actions">
            <span role="status">{dirtyFailover ? 'Изменения ещё не применены' : 'Сбоем считается потеря связи, ошибка выхода или превышение порога задержки.'}</span>
            <button type="button" className="ui-button ui-button-secondary" disabled={!dirtyFailover || failoverMutation.isPending} onClick={()=>{setFailoverForm(null);setFailoverNotice('');}}>Отменить</button>
            <button className="ui-button ui-button-primary" disabled={!dirtyFailover || failoverMutation.isPending || failoverError}>{failoverMutation.isPending ? 'Сохранение…' : 'Сохранить настройки'}</button>
          </div>
          </form>}
      </details>
      {failoverNotice && !dirtyFailover && <p role="status">{failoverNotice}</p>}
      {failoverMutation.isError && <p role="alert">{failoverMutation.error.message}</p>}
    </section>
    <section className="ui-card ui-panel node-invitations" aria-label="Одноразовые приглашения">
      <div className="flex items-center gap-3">
        <span className="node-section-icon"><KeyRound size={19}/></span>
        <h2 className="text-sm font-semibold">Активные приглашения</h2>
        <span className="text-sm tabular-nums">{invitesError || invitesLoading ? '—' : activeInvites.length}</span>
      </div>
      {invitesError && <p role="alert" className="mt-4 text-sm text-red-700">Не удалось загрузить приглашения. <button className="underline" onClick={() => reloadInvites()}>Повторить</button></p>}
      {invitesLoading && <p className="mt-4 text-sm text-neutral-500">Загрузка приглашений…</p>}
      {revokeInviteMutation.isError && <p role="alert">{revokeInviteMutation.error.message}</p>}
      {activeInvites.length > 0 && <ul aria-label="Активные приглашения">
        {activeInvites.map(invite => <li key={invite.id}>
          <strong className="min-w-0 break-words">{invite.name}</strong>
          <time dateTime={invite.expires_at}>До {new Date(invite.expires_at).toLocaleString('ru-RU',{day:'numeric',month:'short',year:'numeric',hour:'2-digit',minute:'2-digit'})}</time>
          <button type="button" className="ui-button ui-button-secondary" aria-label={`Отозвать приглашение: ${invite.name}`}
            disabled={invitesError || revokeInviteMutation.isPending || clearInviteHistoryMutation.isPending}
            onClick={async () => {
              if (await confirm({title:'Отозвать приглашение?',description:`Команда подключения для узла «${invite.name}» перестанет действовать.`,confirmText:'Отозвать',tone:'danger'}))
                revokeInviteMutation.mutate(invite.id);
            }}>Отозвать</button>
        </li>)}
      </ul>}
      <details>
        <summary>История приглашений · {history.length}</summary>
      <ul className="mt-4 divide-y divide-neutral-100">{history.map(invite => <li key={invite.id} className="flex flex-wrap items-center justify-between gap-3 py-3"><div className="min-w-0"><p className="break-words text-sm font-medium">{invite.name}</p><p className="mt-1 text-xs text-neutral-500">{invite.revoked ? 'Отозван' : invite.used_at ? 'Использован' : 'Истёк'} · До {new Date(invite.expires_at).toLocaleString('ru-RU')}</p></div></li>)}</ul>
      {!invitesLoading && !invitesError && !history.length && <p className="text-sm text-neutral-500">Нет завершённых приглашений</p>}
      {revokeInviteMutation.isError && <p role="alert" className="mt-3 text-sm text-red-700">{revokeInviteMutation.error.message}</p>}
      <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-neutral-200 pt-4"><p role={clearInviteHistoryMutation.isError ? 'alert' : 'status'} className={`text-xs ${clearInviteHistoryMutation.isError ? 'text-red-700' : 'text-neutral-500'}`}>{inviteCleanupNotice || 'Действующие приглашения и ноды сохраняются. Очистка удаляет использованные, отозванные и истёкшие приглашения.'}</p><button type="button" disabled={!history.length || clearInviteHistoryMutation.isPending || createInviteMutation.isPending || revokeInviteMutation.isPending} onClick={async () => { if (await confirm({ title: 'Очистить историю приглашений?', description: 'Использованные, отозванные и истёкшие приглашения будут удалены. Действующие приглашения и подключённые ноды сохранятся.', confirmText: 'Очистить историю', tone: 'danger' })) clearInviteHistoryMutation.mutate(); }} className="ui-button ui-button-secondary"><Trash2 size={16} />{clearInviteHistoryMutation.isPending ? 'Очищаем…' : 'Очистить историю'}</button></div>
    </details>
    </section>
    <section className="node-list-card">
      <div className="sr-only"><div><span className="node-section-icon"><Server size={20} /></span><h2>Подключённые узлы <span className="node-count">{nodes.length}</span></h2></div><span className="node-priority-hint">Порядок определяет приоритет резервирования</span></div>
      {nodesNotice && <p role="status" className="mb-3 text-sm text-amber-700">{nodesNotice} <button className="underline" onClick={() => reloadNodes()}>Повторить</button></p>}
      {nodesLoading && !nodesNotice && <p className="text-sm text-neutral-500">Загрузка нод…</p>}
      {nodesQuery.data && !nodesNotice && !nodes.length && <p className="py-5 text-sm text-neutral-500">Узлы ещё не подключены. Добавьте ноду по одноразовому приглашению.</p>}
      {nodes.length > 0 && <SpeedControls speed={speed}/>}
      {nodes.length > 0 && <div className="filter-line">
        <input type="search" className="ui-input" aria-label="Поиск узлов" placeholder="Название, код страны или протокол" value={nodeSearch} onChange={event=>setNodeSearch(event.target.value)}/>
        <button type="button" className="ui-button ui-button-secondary" aria-pressed={issuesOnly} onClick={()=>setIssuesOnly(!issuesOnly)}>Только с проблемами</button>
        <span role="status">Показано {visibleNodes.length} из {nodes.length}</span>
        {(issuesOnly || nodeSearch) && <button className="panel-action" onClick={()=>{setIssuesOnly(false);setNodeSearch('');}}>Сбросить</button>}
      </div>}
      <ul aria-label="Список нод" className="node-list panel-grid">{visibleNodes.map(({node, index}) => {
        const info=overview.data?.nodes.find(n=>n.id===node.id);
        const selected=route?.active_node?.id === node.id;
        const hostingLink=safeHostingLink(node.hosting_url);
        return <li key={node.id} className="panel-box">
          <div className="node-heading">
            <span className="panel-symbol"><CountryFlag code={node.country_code}/></span>
            <div><h3>{node.name} · {cityName(info?.geo) || 'Город неизвестен'}</h3>
              <span>{node.host || 'Скрыт политикой доступа'}</span>
              {node.hosting_url && <div className="node-hosting">
                {hostingLink ? <a href={hostingLink} target="_blank" rel="noopener noreferrer"
                  aria-label={`Открыть сайт хостера ${new URL(hostingLink).host} в новой вкладке`}>
                  {new URL(hostingLink).host}<ExternalLink size={13} aria-hidden="true"/>
                </a> : <span>{node.hosting_url}</span>}
              </div>}
            </div>
            <span className="node-role" data-state={node.status!=='healthy'?'down':selected?'active':'reserve'}>
              {node.status!=='healthy' ? node.status==='disabled'?'Выключен':'Недоступен' : selected?'Активный':'Резерв'}
            </span>
          </div>
          <div className="node-transport">
            <span>Протокол <b>{node.protocol === 'hysteria' ? 'Hysteria 2' : node.protocol === 'awg-vless' ? 'VLESS через AWG' : node.protocol?.toUpperCase() || '—'}</b></span>
            <span>Пинг сейчас <b>{node.ping_ms != null ? node.ping_ms+' мс' : '—'}</b></span>
          </div>
          <ChannelLoad id={node.id} capacity={overview.data?.policy.capacity[node.id]}
            measured={recentSpeed(speed.data?.history[node.id]??[])}/>
          <SpeedCard id={node.id} speed={speed} enabled={node.is_enabled}/>
          <footer>
            {!selected && <button type="button" className="panel-action" onClick={()=>activeNodeMutation.mutate(node.id)}
              disabled={!node.is_enabled || node.status!=='healthy' || activeNodeMutation.isPending || !!routeNotice || !!nodesNotice || !route}
              aria-label={`Сделать активной: ${node.name}`}><SelectNode size={16}/>Выбрать</button>}
            <button className="ui-button ui-button-secondary" onClick={()=>{setUpdateId(undefined);setConfigId(node.id);}}><NodeSettings size={16}/>Настроить</button>
          </footer>
          {configId===node.id && <Drawer title={node.name} onClose={()=>setConfigId(undefined)}>
            <dl><div className="panel-pair"><dt>Порт</dt><dd>{node.port}</dd></div>
          <div className="panel-pair"><dt>WARP</dt><dd>{info?.warp ? info.warp.ok ? 'Работает' : 'Ошибка проверки' : 'Нет проверки'}</dd></div>
            </dl>
            {node.host && <details className="my-4 rounded-xl border p-4" onToggle={e=>setUpdateId(e.currentTarget.open?node.id:undefined)}><summary className="cursor-pointer font-semibold">Обновить узел</summary>{updateId===node.id && <SshInstall key={node.id} node={node}/>}</details>}
            {node.is_enabled && node.transport !== 'mdnt' && ['vless','hysteria','awg-vless'].includes(node.protocol || '') && <NodeChannel key={node.id} node={node}/>}
        <div className="mt-2 flex items-center gap-2">{node.hosting_url && !hostingLink && <span className="text-xs text-neutral-600">{node.hosting_url}</span>}{hostingLink && <a href={hostingLink} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 text-xs text-emerald-700 hover:underline"><ExternalLink size={12} />Хостер</a>}<button type="button" aria-label={`Изменить хостера: ${node.name}`} className="inline-flex items-center gap-1 text-xs text-neutral-500 hover:underline" onClick={() => { hostingMutation.reset(); setConfigId(undefined); setHostingNode(node); setHostingDraft(node.hosting_url || ''); }}><Pencil size={12} />{node.hosting_url ? 'Изменить' : 'Указать хостера'}</button></div>
        <div className="node-controls"><span className="mr-1 text-xs text-neutral-500"><span className="sr-only">Приоритет </span>#{node.priority + 1}</span>
          <button aria-label={`Поднять приоритет: ${node.name}`} disabled={index === 0 || reorderMutation.isPending} onClick={() => { const ids = nodes.map(item => item.id); [ids[index - 1], ids[index]] = [ids[index], ids[index - 1]]; reorderMutation.mutate(ids); }} className="ui-button ui-button-secondary !min-h-9 !p-2"><ArrowUp size={16} /></button>
          <button aria-label={`Опустить приоритет: ${node.name}`} disabled={index === nodes.length - 1 || reorderMutation.isPending} onClick={() => { const ids = nodes.map(item => item.id); [ids[index + 1], ids[index]] = [ids[index], ids[index + 1]]; reorderMutation.mutate(ids); }} className="ui-button ui-button-secondary !min-h-9 !p-2"><ArrowDown size={16} /></button>
          <button aria-label={`Удалить ноду: ${node.name}`} onClick={() => { setConfigId(undefined); setNodeToDelete(node); setDeleteError(null); }} className="ui-button ui-button-secondary !min-h-9 !p-2 text-neutral-500"><Trash2 size={16} /></button>
            </div>
          </Drawer>}
        </li>;})}</ul>
    </section>

    <Drawer open={tools} title="Управление узлами" onClose={()=>setTools(false)}>
    <NodeInsights />
    <div className="nodes-summary">
      <section className="node-summary-card"><span className="node-summary-icon"><Server size={21} /></span><div><h2>Всего узлов</h2><b>{!nodesQuery.data ? '—' : nodes.length}</b><p>Подключённые серверы</p></div></section>
      <section className="node-summary-card"><span className="node-summary-icon"><Globe size={21} /></span><div><h2>Доступны</h2><b>{!nodesQuery.data ? '—' : <>{nodes.filter(node => node.is_enabled && node.is_active && node.status === 'healthy').length}<span> / {nodes.length}</span></>}</b><p>{nodesNotice ? 'Обновление не получено' : 'По последней проверке'}</p></div></section>
      <section className="node-summary-card"><span className="node-summary-icon"><ShieldCheck size={21} /></span><div><h2>Автопереключение</h2><b className="node-mode-label">{failoverError ? 'Нет данных' : failoverSettings ? failoverSettings.mode === 'auto' ? 'Включено' : 'Ручной режим' : 'Загрузка…'}</b><p>{route?.next_candidate ? `Резерв: ${route.next_candidate.name}` : 'Резерв не выбран'}</p></div></section>
    </div>
    <section className="ui-card ui-panel node-route-card">
      <div className="node-section-heading"><div><span className="node-section-icon"><ArrowRight size={20} /></span><h2>Текущий маршрут</h2></div><button className="ui-button ui-button-secondary" disabled={!route || routeCheckMutation.isPending} onClick={() => routeCheckMutation.mutate()}>{routeCheckMutation.isPending ? 'Проверка…' : 'Проверить внешний IP'}</button></div>
      <div className="node-current-route">
        <div className="node-route-stop"><span className="node-stop-icon"><Users size={22} /></span><div><b>Клиенты</b><small>VPN-подключения</small></div></div><ArrowRight className="node-flow-arrow" size={20} />
        <div className="node-route-stop"><span className="node-stop-icon"><Server size={22} /></span><div><b>Основной сервер</b><small>{route?.server.hostname || 'Нет данных'}</small></div></div><ArrowRight className="node-flow-arrow" size={20} />
        <div className="node-route-stop node-route-stop-active"><span className="node-stop-icon">{route?.active_node && activeCountry ? <CountryFlag code={activeCountry} /> : <Globe size={22} />}</span><div><small>Текущий выход</small><b>{route ? route.active_node?.name || 'Прямой выход' : routeNotice ? 'Нет данных' : 'Загрузка…'}</b><small>{route?.active_node ? `${route.active_node.status === 'healthy' ? 'Доступна' : 'Недоступна'} · ${route.active_node.ping_ms > 0 ? `${route.active_node.ping_ms} мс` : 'Задержка неизвестна'}` : route ? 'Через сервер панели' : 'Получаем маршрут'}</small></div></div>
      </div>
      <div className="node-route-caption"><span>{route?.active_node ? route.active_node.ip : route ? route.server.public_ip || route.server.hostname : 'Ожидание данных'}</span><span>{route ? route.failover_mode === 'auto' ? 'Автопереключение включено' : 'Ручной режим' : 'Получаем маршрут'}</span></div>
      {routeNotice && <p role="status" className="mt-3 text-sm text-amber-700">{routeNotice} <button className="underline" onClick={() => reloadRoute()}>Повторить</button></p>}
      {route && !route.vpn.xray && <p role="alert" className="mt-3 text-sm text-red-700">Xray не работает. Проверьте состояние сервиса.</p>}
      {route?.manual_direct && <p className="mt-3 text-xs text-amber-700">Прямой выход выбран вручную. Автоматика не заменит его нодой.</p>}
      {routeCheck && <p role="status" className="mt-4 border-l-2 border-emerald-600 pl-3 text-sm">Внешний IP через Xray: <b>{routeCheck.exit_ip}</b>{routeCheck.country ? ` · ${routeCheck.country}` : ''}<span className="mt-1 block text-xs text-neutral-500">{new Date(routeCheck.checked_at).toLocaleString('ru-RU')} · {routeCheck.manual_direct ? 'Прямой выход' : routeCheck.active_node?.name || 'Прямой выход'}</span></p>}
      <button className="ui-button ui-button-secondary mt-4" onClick={() => activeNodeMutation.mutate(null)} disabled={activeNodeMutation.isPending || !!routeNotice || !route?.active_node}>Прямой выход</button>
    </section>

    {clusterError && <p role="alert" className="rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-700">{clusterError}</p>}





    </Drawer>
    {hostingNode && <Drawer title={`Хостер · ${hostingNode.name}`} busy={hostingMutation.isPending} dirty={hostingDraft !== (hostingNode.hosting_url || '')} onClose={async () => { if (hostingDraft === (hostingNode.hosting_url || '') || await confirm({title: 'Закрыть без сохранения?', description: 'Изменение хостера не сохранится.', confirmText: 'Закрыть'})) setHostingNode(null); }}>
      <form className="space-y-5" onSubmit={event => {event.preventDefault(); hostingMutation.mutate();}}>
        <label className="block text-sm font-medium">Хостер<input type="text" maxLength={2048} placeholder="Название хостера или ссылка" value={hostingDraft} onChange={event => setHostingDraft(event.target.value)} disabled={hostingMutation.isPending} className="mt-2 w-full rounded-lg border p-3" /></label>
        <p className="text-xs text-neutral-500">Название или ссылка. Видно только администратору.</p>
        {hostingMutation.error && <p role="alert" className="text-sm text-red-700">{hostingMutation.error.message}</p>}
        <div className="flex justify-end gap-3"><button className="ui-button ui-button-primary" disabled={hostingMutation.isPending}>{hostingMutation.isPending ? 'Сохранение…' : 'Сохранить'}</button></div>
      </form>
    </Drawer>}

    {nodeToDelete && <Drawer title="Удаление ноды" busy={deleteNodeMutation.isPending} onClose={() => { setNodeToDelete(null); setDeleteError(null); }}>
      <p className="text-sm leading-6">Удалить ноду <strong>{nodeToDelete.name}</strong> ({nodeToDelete.host})? Закреплённые за ней клиенты перейдут на общий выход. Конфигурация Xray будет перестроена.</p>
      {deleteError && <p role="alert" className="mt-4 text-sm text-red-700">{deleteError}</p>}
      <div className="mt-6 flex justify-end gap-3"><button className="ui-button ui-button-secondary" disabled={deleteNodeMutation.isPending} onClick={() => { setNodeToDelete(null); setDeleteError(null); }}>Отмена</button><button className="ui-button ui-button-danger" disabled={deleteNodeMutation.isPending} onClick={() => deleteNodeMutation.mutate(nodeToDelete.id)}>{deleteNodeMutation.isPending ? 'Удаление…' : 'Удалить'}</button></div>
    </Drawer>}

    {createModalOpen && <Drawer title={generatedInvite ? "Установка ноды" : "Добавить узел"} busy={createInviteMutation.isPending} dirty={draftInvite} onClose={closeInvite}>
      {!generatedInvite && <div className="mb-4 flex gap-2">{[true,false].map(auto=><button key={String(auto)} aria-pressed={sshMode===auto} className={'ui-button '+(sshMode===auto?'ui-button-primary':'ui-button-secondary')} onClick={()=>setSshMode(auto)}>{auto?'Установка по SSH':'Команда вручную'}</button>)}</div>}
      {sshMode && !generatedInvite ? <SshInstall/> : !generatedInvite ? <form className="space-y-4" onSubmit={event => { event.preventDefault(); createInviteMutation.mutate({name: inviteName, ttl_hours: ttlHours, hosting_url: hostingUrl, transport}); }}>
        <p className="text-sm text-neutral-500">Создайте одноразовую команду и выполните её на сервере новой ноды.</p>
        <fieldset disabled={createInviteMutation.isPending} className="space-y-4">
          <label className="block text-sm font-medium">Связь панели с узлом
            <select className="mt-2 w-full rounded-lg border p-3" value={transport}
              onChange={event => setTransport(event.target.value === 'hysteria2' ? 'hysteria2' : 'xray')}>
              <option value="xray">VLESS Reality · TCP 443</option>
              <option value="hysteria2">Hysteria 2 · UDP 443</option>
            </select>
          </label>
          {transport === 'hysteria2' && <p className="text-sm">Откройте UDP 443 на новом узле. Установщик создаст сертификат для IPv4 и передаст его отпечаток панели. Нужен прямой канал без промежуточного WARP.</p>}
          <label className="block text-sm font-medium">Название будущего узла<input required type="text" value={inviteName} onChange={event => setFormInviteName(event.target.value)} className="mt-2 w-full rounded-lg border p-3" /></label><label className="block text-sm font-medium">Хостер <span className="font-normal text-neutral-400">· необязательно</span><input type="text" maxLength={2048} value={hostingUrl} onChange={event => setHostingUrl(event.target.value)} placeholder="Название хостера или ссылка" className="mt-2 w-full rounded-lg border p-3" /><span className="mt-2 block text-xs font-normal text-neutral-500">Название или ссылка на личный кабинет. Не указывайте пароль.</span></label><label className="block text-sm font-medium">Срок действия токена<select className="mt-2 w-full rounded-lg border p-3" value={ttlHours} onChange={event => setFormTtlHours(Number(event.target.value))}><option value={1}>1 час</option><option value={24}>24 часа (1 день)</option><option value={168}>7 дней</option></select></label></fieldset>
        {createInviteMutation.isError && <p role="alert" className="text-sm text-red-700">{createInviteMutation.error.message}</p>}
        <button className="ui-button ui-button-primary w-full" disabled={createInviteMutation.isPending}>{createInviteMutation.isPending ? 'Создаём…' : 'Сгенерировать одноразовую команду'}</button>
      </form> : <div className="space-y-4">
          <div className="rounded-xl border border-neutral-200 p-4 text-sm text-neutral-600 space-y-2"><p>Выполните команду от root. Дождитесь сообщения «Установка запущена отдельной службой». После этого обрыв SSH не остановит установку. Перезагрузка сервера остановит задание.</p><p>Журнал появится автоматически. Ctrl+C закроет только просмотр. После повторного входа откройте журнал командой <code>journalctl -u md-next-node-install -f</code></p><p>Результат после повторного входа: <code>systemctl status md-next-node-install --no-pager</code>. Успех — <code>active (exited)</code> и код <code>0/SUCCESS</code>; ошибка — <code>failed</code>. Появление ноды в панели до завершения задания ещё не подтверждает готовность.</p></div>
        <p className="flex gap-2 rounded-xl bg-amber-50 p-3 text-sm text-amber-800"><AlertTriangle size={20} className="shrink-0" />Сохраните команду сейчас: токен показывается только один раз.</p>
        <pre className="whitespace-pre-wrap break-all rounded-xl bg-neutral-950 p-4 font-mono text-xs text-emerald-400">{joinCommand}</pre>
        <button className="ui-button ui-button-secondary" onClick={handleCopyCommand}>{copied ? <Check size={16} /> : <Copy size={16} />}{copied ? 'Скопировано' : 'Скопировать'}</button>
        {copyError && <p role="alert" className="text-sm text-red-700">{copyError}</p>}
        <button className="ui-button ui-button-primary w-full" onClick={handleCloseModal}>Готово / Закрыть</button>
      </div>}
    </Drawer>}
  </div>;
};
