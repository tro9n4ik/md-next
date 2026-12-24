import PanelCard from '../components/ui/PanelCard';
import { useConfirm } from '../contexts/ConfirmationContext';
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Navigate } from 'react-router-dom';
import { Network, ExternalLink, Copy, Download, RefreshCw, ShieldCheck, KeyRound, Check, Plus } from 'lucide-react';
import '../styles/private-networks.css';
import Switch from '../components/ui/Switch';
import PrivateNetworkSetup from '../components/PrivateNetworkSetup';
import PrivateClientAccessList from '../components/PrivateClientAccessList';
import Drawer from '../components/ui/Drawer';
import PageLayout from '../components/ui/PageLayout';
import { useCurrentUser } from '../contexts/AuthContext';
import { request, saveFile } from '../utils/operations';

type DevicePort = { local_port: number; public_port: number; scheme: string };
type Resource = { ports?: {local_port: number; port: number; scheme: string; pending_approval: boolean}[]; id: number; name: string; domain: string; address: string; port: number; enabled: boolean; client_ids: number[]; scheme?: 'http' | 'https'; pending_approval?: boolean; local_address?: string; local_port?: number };
type Overview = { available: boolean; revision: number; agent: null | { name: string; online: boolean; version: string | null; last_seen: number | null; ui_url: string | null; expires_at: string | null; recovery_available: boolean; ui_password_available?: boolean; renewal_enabled?: boolean }; resources: Resource[]; clients: { id: number; name: string; eligible: boolean }[] };
const agentDownload = 'https://github.com/tro9n4ik/md-next/releases/download/private-agent-synology-0.4.0/md-next-private-agent-synology-amd64.zip?package=20261214';
const endpoint = '/api/v1/private-networks';

export default function PrivateNetworksPage() {
  const confirm = useConfirm();
  const user = useCurrentUser();
  const owner = user.role === 'admin' && user.username === 'admin';
  const cache = useQueryClient();
  const [tab, setTab] = useState<'overview' | 'access' | 'settings'>('overview');
  const [selected, setSelected] = useState<number | null>(null);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const [password, setPassword] = useState('');
  const [manualConfig, setManualConfig] = useState('');
  const [busy, setBusy] = useState(false);
  const query = useQuery({ queryKey: ['privateNetworks'], enabled: owner, queryFn: () => request<Overview>(endpoint), refetchInterval: 5000 });
  const access = useMutation({
    mutationFn: ({ resource, ids, enabled }: { resource: Resource; ids: number[]; enabled: boolean }) => request(`${endpoint}/resources/${resource.id}/access`, { revision: query.data!.revision, client_ids: ids, enabled }, 'PUT'),
    onSuccess: () => { setError(''); setMessage('Права сохранены'); },
    onError: (e: Error) => { setMessage(''); setError(e.message); },
    onSettled: () => cache.invalidateQueries({ queryKey: ['privateNetworks'] }),
  });
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<number | null>(null);
  const [draft, setDraft] = useState({ name: '', local_address: '', ports: [{local_port:80,public_port:80,scheme:'http'}] as DevicePort[], client_ids: [] as number[] });
  const [formError, setFormError] = useState('');
  const create = useMutation({
    mutationFn: () => request<{id: number; pending_approval: boolean}>(editing === null ? `${endpoint}/resources` : `${endpoint}/resources/${editing}`, { ...draft, revision: query.data!.revision }, editing === null ? 'POST' : 'PUT'),
    onSuccess: result => { setAdding(false); setSelected(result.id); setMessage(result.pending_approval ? 'Устройство сохранено. Разрешите новые порты в интерфейсе агента на NAS.' : 'Устройство сохранено'); setError(''); cache.invalidateQueries({queryKey: ['privateNetworks']}); },
    onError: (e: Error) => { setFormError(e.message); cache.invalidateQueries({queryKey: ['privateNetworks']}); },
  });
  function openCreate() { setEditing(null); setDraft({name:'',local_address:'',ports:[{local_port:80,public_port:80,scheme:'http'}],client_ids:[]}); setFormError(''); setAdding(true); }
  function openEdit(resource: Resource) { setEditing(resource.id); setDraft({name:resource.name,local_address:resource.local_address || '',ports:resource.ports?.map(p=>({local_port:p.local_port,public_port:p.port,scheme:p.scheme})) || [{local_port:resource.local_port || resource.port,public_port:resource.port,scheme:resource.scheme || 'http'}],client_ids:[...resource.client_ids]}); setFormError('');setAdding(true); }
  function changePort(index: number, patch: Partial<DevicePort>) {setDraft(value=>({...value,ports:value.ports.map((p,i)=>i===index?{...p,...patch}:p)}));}

  if (!owner) return <Navigate to="/clients" replace />;
  const data = query.data;
  if (data && 'enabled' in data && data.enabled === false) return <Navigate to="/settings" replace />;
  const agent = data?.agent;
  const resource = data?.resources.find(r => r.id === selected) || data?.resources[0];
  async function config(download = false) {
    setBusy(true); setError(''); setMessage('');
    try {
      const bundle = await request<unknown>(`${endpoint}/agent/recovery`);
      const text = JSON.stringify(bundle, null, 2);
      if (download) saveFile(text, 'md-next-agent.json');
      else {
        try { await navigator.clipboard.writeText(text); setMessage('Конфиг скопирован. Вставьте его в интерфейс домашнего агента.'); }
        catch { setManualConfig(text); setMessage('Выделите и скопируйте конфиг ниже.'); }
      }
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }
  async function removeAgent() {
    if (!await confirm({title:'Удалить агента, устройства и их права доступа из панели?', description:'Частная сеть отключится. Для повторного подключения потребуется новая установка. Контейнер на NAS останется.',confirmText:'Удалить агента',tone:'danger'})) return;
    setBusy(true); setError(''); setMessage('');
    try { await request(`${endpoint}/agent`, {confirm:'delete-agent'}, 'DELETE'); setPassword(''); setManualConfig(''); setSelected(null); setTab('overview'); setMessage('Агент удалён. Можно настроить приватную сеть заново.'); await cache.invalidateQueries({queryKey:['privateNetworks']}); await cache.invalidateQueries({queryKey:['privateNetworkSetup']}); }
    catch(e) {setError((e as Error).message);}
    finally {setBusy(false);}
  }
  async function credentials() {
    if (password) { setPassword(''); return; }
    setBusy(true); setError('');
    try { setPassword((await request<{ password: string }>(`${endpoint}/agent/ui-login`)).password); }
    catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }
  return <PageLayout title="Приватные сети" description="Домашние ресурсы через ваш VPN" icon={Network} actions={<><a className="ui-button ui-button-secondary" href={agentDownload} target="_blank" rel="noreferrer"><Download size={16} />Скачать агент</a><button className="ui-button ui-button-secondary" onClick={() => query.refetch()}><RefreshCw size={16} />Обновить</button>{data?.available && <button className="ui-button ui-button-primary" onClick={openCreate}><Plus size={16} />Добавить устройство</button>}</>}>
    <p className="private-preview-note"><strong>Экспериментальный раздел</strong> Функции приватных сетей ещё в разработке и могут измениться.</p>
    {query.isLoading && <div className="ui-card ui-panel text-sm text-neutral-500">Загружаем приватную сеть…</div>}
    {query.error && <div role="alert" className="ui-card ui-panel text-red-600">{query.error.message}</div>}
    {data && !data.available && <PrivateNetworkSetup />}
    {data?.available && <>
      <div className="private-tabs" role="tablist" aria-label="Приватная сеть">{(['overview', 'access', 'settings'] as const).map(key => <button key={key} role="tab" aria-selected={tab === key} className={tab === key ? 'active' : ''} onClick={() => { setTab(key); setPassword(''); setManualConfig(''); setMessage(''); setError(''); }}>{key === 'overview' ? 'Устройства' : key === 'access' ? 'Доступ' : 'Настройки'}</button>)}</div>
      {tab !== 'access' ? <>
        {tab === 'overview' && !agent?.online && agent?.recovery_available && <section className="ui-card ui-panel space-y-3"><h2 className="font-semibold">Подключите агент на NAS</h2><p className="text-sm text-neutral-500">Распакуйте архив на NAS и создайте проект в Container Manager из docker-compose.yml. Запустится один контейнер; образ и тома данных подготовятся автоматически. Скачайте персональный JSON и импортируйте его в веб-интерфейс агента. Затем назначьте клиентов на вкладке «Доступ».</p><div className="flex flex-wrap gap-2"><button className="ui-button ui-button-primary" disabled={busy} onClick={() => config(true)}><Download size={16} />Скачать персональный конфиг</button>{agent.ui_url && <a className="ui-button ui-button-secondary" href={agent.ui_url} target="_blank" rel="noreferrer">Открыть агент на NAS</a>}</div><p className="text-xs text-neutral-500">Пароль задаётся при первом импорте конфигурации и хранится в данных агента на NAS. Конфиг содержит ключи; храните его в безопасном месте.</p></section>}
        {tab === 'overview' && <div className="panel-grid">
          <PanelCard icon={<Network/>} title={agent?.name || 'Домашняя сеть'} subtitle="Приватные сети"
            facts={[['Связь',agent?.online?'В сети':'Нет связи'],['Версия',agent?.version],
              ['Последняя связь',agent?.last_seen ? new Date(agent.last_seen*1000).toLocaleString('ru') : 'Ещё не подключался']]}/>
          <PanelCard icon={<Network/>} title="Устройства" subtitle="Приватные сети"
            facts={[['Всего',data.resources.length],['Включено',data.resources.filter(r=>r.enabled).length],
              ['Ожидают подтверждения',data.resources.filter(r=>r.pending_approval || r.ports?.some(p=>p.pending_approval)).length]]}/>
        </div>}
        {tab === 'settings' && <>
        <section className="ui-card ui-panel space-y-5"><div className="flex flex-wrap items-start justify-between gap-4"><div><div className="text-xs font-medium uppercase tracking-wider text-neutral-400">Домашний агент</div><h2 className="mt-1 text-lg font-semibold">{agent?.name || 'Домашняя сеть'}</h2><p className="mt-1 text-sm text-neutral-500">Прямое соединение с основным сервером, без выходных нод</p></div><span className={`rounded-full px-3 py-1.5 text-xs font-medium ${agent?.online ? 'bg-emerald-50 text-emerald-700' : 'bg-amber-50 text-amber-700'}`}>{agent?.online ? '● В сети' : '○ Нет связи'}</span></div>
          <div className="grid gap-5 border-t border-neutral-100 pt-4 sm:grid-cols-3"><div><p className="text-xs text-neutral-400">Последняя связь</p><p className="mt-1 text-sm">{agent?.last_seen ? new Date(agent.last_seen * 1000).toLocaleString('ru') : 'Ещё не подключался'}</p></div><div><p className="text-xs text-neutral-400">Версия</p><p className="mt-1 text-sm">{agent?.version || '—'}</p></div><div><p className="text-xs text-neutral-400">Сертификат действует до</p><p className={`mt-1 text-sm ${agent?.expires_at && Date.parse(agent.expires_at) < query.dataUpdatedAt ? 'text-red-600' : ''}`}>{agent?.expires_at ? new Date(agent.expires_at).toLocaleDateString('ru') : '—'}</p><p className="mt-1 text-xs text-neutral-500">{agent?.renewal_enabled ? 'Автопродление включено' : 'Для автопродления нужны обновлённая панель и агент 0.4+'}</p></div></div>
          <div className="flex flex-wrap gap-2"><button disabled={busy} className="ui-button ui-button-secondary text-red-600" onClick={removeAgent}>Удалить агента</button>{agent?.ui_url && <a className="ui-button ui-button-secondary" href={agent.ui_url} target="_blank" rel="noreferrer"><ExternalLink size={16} />Управление агентом</a>}{agent?.ui_password_available && <button disabled={busy || !agent?.ui_url} className="ui-button ui-button-secondary" onClick={credentials}><KeyRound size={16} />{password ? 'Скрыть пароль' : 'Пароль агента'}</button>}</div>{!agent?.ui_password_available && <p className="text-xs text-neutral-500">При первом импорте конфигурации задайте пароль в интерфейсе агента. Он сохраняется в данных агента на NAS; пароль DSM не используется.</p>}
          {password && <div className="flex flex-wrap items-center gap-3 rounded-xl bg-neutral-50 p-3"><code className="break-all text-sm">{password}</code><button className="ui-button ui-button-secondary" onClick={async () => { try { await navigator.clipboard.writeText(password); setMessage('Пароль скопирован'); } catch { setMessage('Выделите и скопируйте пароль'); } }}><Copy size={14} />Копировать</button></div>}
        </section>
        <section className="ui-card ui-panel space-y-4"><div className="flex flex-wrap items-start justify-between gap-3"><div><h2 className="font-semibold">Персональный конфиг агента</h2><p className="mt-1 max-w-xl text-sm text-neutral-500">При первом подключении или восстановлении импортируйте этот JSON в веб-интерфейс агента на NAS. В нём уже есть нужные сертификаты и ключи.</p></div><div className="flex gap-2"><button disabled={busy || !agent?.recovery_available} onClick={() => config()} className="ui-button ui-button-primary"><Copy size={16} />Скопировать конфиг</button><button disabled={busy || !agent?.recovery_available} onClick={() => config(true)} className="ui-button ui-button-secondary" aria-label="Скачать конфиг"><Download size={16} /></button></div></div><p className="text-xs text-neutral-400">Конфиг содержит секретные ключи. Для истёкшего сертификата нужен новый комплект.</p>{manualConfig && <div><textarea className="w-full rounded-xl border border-neutral-200 p-3 font-mono text-xs" rows={8} value={manualConfig} readOnly aria-label="Конфиг агента" onFocus={e => e.currentTarget.select()} /><button className="ui-button ui-button-secondary mt-2" onClick={() => setManualConfig('')}>Скрыть конфиг</button></div>}</section>
        </>}
        {tab === 'overview' && data.resources.length>0 && <section className="ui-card ui-panel space-y-4"><div className="flex items-center justify-between"><h2 className="font-semibold">Устройства</h2><span className="text-sm text-neutral-400">{data.resources.length}</span></div>{data.resources.map(r => <div key={r.id} className="private-device"><div className="flex items-center gap-3"><span className="rounded-xl bg-emerald-50 p-3 text-emerald-600"><ShieldCheck size={19} /></span><div><h3 className="font-medium">{r.name}</h3><span className="private-device-address">{r.address} · {(r.ports || [{port:r.port}]).map(p=>p.port).join(', ')}</span><p className="text-xs text-neutral-500">{r.pending_approval ? 'Ожидает разрешения на NAS' : r.enabled ? `Клиентов с доступом: ${r.client_ids.length}` : 'Доступ отключён'}</p></div></div><div className="flex flex-wrap gap-2">{r.pending_approval && agent?.ui_url && <a href={agent.ui_url} target="_blank" rel="noreferrer" className="ui-button ui-button-primary">Разрешить на NAS</a>}<button className="ui-button ui-button-secondary" onClick={()=>openEdit(r)}>Редактировать</button><button className="ui-button ui-button-secondary" onClick={() => { setSelected(r.id); setTab('access'); }}>Права доступа</button>{r.enabled && (r.ports || [{port:r.port,scheme:r.scheme || 'http',pending_approval:r.pending_approval}]).filter(p=>!p.pending_approval && p.scheme!=='tcp').map(p=><a key={p.port} href={`${p.scheme}://${r.address}:${p.port}/`} target="_blank" rel="noreferrer" className="ui-button ui-button-secondary"><ExternalLink size={15} />{p.scheme.toUpperCase()} · {p.port}</a>)}</div></div>)}<p className="text-xs text-neutral-400">Откройте устройство при включённом VPN. Доступ получают только выбранные клиенты.</p></section>}
      </> : resource && <section className="ui-card ui-panel space-y-5"><div className="flex flex-wrap items-center justify-between gap-3"><div><h2 className="font-semibold">Доступ к устройствам</h2><p className="mt-1 text-sm text-neutral-500">Доступ получают только отмеченные клиенты.</p></div><select aria-label="Устройство" className="rounded-xl border border-neutral-200 bg-transparent p-2 text-sm" value={resource.id} onChange={e => setSelected(Number(e.target.value))}>{data.resources.map(r => <option key={r.id} value={r.id}>{r.name}</option>)}</select></div>
          <div className="private-access-enabled"><span>Устройство доступно</span><Switch label="Устройство доступно" checked={resource.enabled} disabled={access.isPending} onChange={enabled => access.mutate({resource, ids: resource.client_ids, enabled})} /></div>
          <PrivateClientAccessList key={resource.id} clients={data.clients} selected={resource.client_ids} disabled={access.isPending} onToggle={(id, checked) => access.mutate({resource, enabled: resource.enabled, ids: checked ? [...resource.client_ids, id] : resource.client_ids.filter(value => value !== id)})} />
          <p className="text-xs text-neutral-400">Изменения применяются сразу. При выдаче нового доступа VPN может кратковременно переподключиться.</p>
        </section>}
      {(message || error || access.isPending) && <div role={error ? 'alert' : 'status'} className={`flex items-center gap-2 text-sm ${error ? 'text-red-600' : 'text-emerald-600'}`}>{!error && !access.isPending && <Check size={16} />}{error || (access.isPending ? 'Применяем права…' : message)}</div>}
    </>}
    {adding && <Drawer title={editing === null ? "Добавить устройство" : "Редактировать устройство"} onClose={() => setAdding(false)} busy={create.isPending}>
      <form className="private-device-form space-y-5" onSubmit={e => { e.preventDefault(); setFormError(''); create.mutate(); }}>
        <label className="block text-sm font-medium">Название<input autoFocus required maxLength={80} className="ui-input mt-2 w-full" value={draft.name} onChange={e => setDraft({...draft, name: e.target.value})} placeholder="Например, Home Assistant" /></label>
        <label className="block text-sm font-medium">Локальный IP<input required className="ui-input mt-2 w-full" value={draft.local_address} onChange={e => setDraft({...draft, local_address: e.target.value})} placeholder="192.168.1.50" /></label>
        <section className="space-y-3"><div className="flex flex-wrap items-center justify-between gap-2"><h3 className="text-sm font-medium">TCP-порты устройства</h3><button type="button" className="ui-button ui-button-secondary" onClick={()=>setDraft(value=>({...value,ports:[{local_port:80,public_port:80,scheme:'http'},{local_port:554,public_port:554,scheme:'rtsp'},{local_port:8000,public_port:8000,scheme:'tcp'}]}))}>Набор HiWatch / Hikvision</button></div>
        {draft.ports.map((port,index)=><div key={index} className="grid grid-cols-2 gap-3 rounded-xl border border-neutral-200 p-3 sm:grid-cols-4"><label className="text-xs text-neutral-500">Порт устройства<input required type="number" min={1} max={65535} className="ui-input mt-1 w-full" value={port.local_port} onChange={e=>{const value=Number(e.target.value);changePort(index,{local_port:value,...(port.public_port===port.local_port?{public_port:value}:{})});}} /></label><label className="text-xs text-neutral-500">Порт через VPN<input required type="number" min={1} max={65535} className="ui-input mt-1 w-full" value={port.public_port} onChange={e=>changePort(index,{public_port:Number(e.target.value)})} /></label><label className="text-xs text-neutral-500">Назначение<select className="ui-input mt-1 w-full" value={port.scheme} onChange={e=>changePort(index,{scheme:e.target.value})}><option value="http">HTTP</option><option value="https">HTTPS</option><option value="rtsp">RTSP</option><option value="tcp">Приложение</option></select></label><div className="flex items-end"><button type="button" className="ui-button ui-button-secondary" disabled={draft.ports.length===1} onClick={()=>setDraft(value=>({...value,ports:value.ports.filter((_,i)=>i!==index)}))}>Убрать</button></div></div>)}
        <button type="button" className="ui-button ui-button-secondary" disabled={draft.ports.length>=16} onClick={()=>setDraft(value=>({...value,ports:[...value.ports,{local_port:0,public_port:0,scheme:'tcp'}]}))}><Plus size={15}/>Добавить порт</button><p className="text-xs text-neutral-500">Один адрес VPN для всех портов. Доступ получают одни и те же клиенты. Для видео выберите TCP в приложении регистратора. UDP и автоматический поиск устройств не поддерживаются.</p></section>
        <details open={editing === null} className="rounded-xl border border-neutral-200 p-3"><summary className="cursor-pointer text-sm font-medium">Кому разрешён доступ · выбрано: {draft.client_ids.length}</summary><div className="mt-3"><PrivateClientAccessList clients={data?.clients.filter(c => c.eligible) || []} selected={draft.client_ids} draft pageSize={5} onToggle={(id, checked) => setDraft(value => ({...value, client_ids: checked ? [...value.client_ids, id] : value.client_ids.filter(item => item !== id)}))} /><p className="mt-2 text-xs text-neutral-500">Если никого не выбрать, доступ останется закрытым.</p></div></details>
        <p className="rounded-xl bg-neutral-50 p-3 text-xs text-neutral-500">Новые адреса и порты нужно разрешить в интерфейсе агента на NAS. Повторно загружать конфиг не нужно.</p>
        {formError && <p role="alert" className="text-sm text-red-600">{formError}</p>}
        <div className="flex justify-end gap-2"><button type="button" className="ui-button ui-button-secondary" disabled={create.isPending} onClick={() => setAdding(false)}>Отмена</button><button type="submit" className="ui-button ui-button-primary" disabled={create.isPending}>{create.isPending ? 'Сохраняем…' : editing === null ? 'Добавить' : 'Сохранить'}</button></div>
      </form>
    </Drawer>}
  </PageLayout>;
}
