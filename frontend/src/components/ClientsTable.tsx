import { useConfirm } from '../contexts/ConfirmationContext';
import React, { useEffect, useState } from 'react';
import { flushSync } from 'react-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate, useSearchParams, useLocation } from 'react-router-dom';
import { QRCodeSVG } from "qrcode.react";
import { Copy, QrCode, Plus, Search, Trash2, Pause, Play, Users, FolderPlus, SlidersHorizontal, ArrowRight, Radio, Clock3, PauseCircle, Smartphone, Monitor, MapPin, Globe2, CalendarDays, ChevronDown } from 'lucide-react';
import { useCurrentUser } from '../contexts/AuthContext';
import { apiFetch } from '../utils/api';
import { formatBytes, translateProfile } from '../utils/ru';
import SubscriptionFields from './SubscriptionFields';

import { GroupEditor } from './ClientGroups';
import { groupRequest } from '../utils/clientGroups';
import type { ClientGroup, GroupSummary } from './ClientGroups';
import { clientStatus, formatSubscriptionDate, subscriptionPayload } from '../utils/subscriptions';
import { lastOnlineLabel } from '../utils/clientPresence';
import ClientQuickActions from './ClientQuickActions';
import CountryFlag from './ui/CountryFlag';
import { ExitNodeSelect } from './ClientExitRoute';
import { useExitOptions } from '../utils/clientExit';
import type { ExitRoute } from '../utils/clientExit';
import type { ClientLimits, SubscriptionValues } from '../utils/subscriptions';

type Profile = { id: number; kind: string; is_enabled: boolean };
type Client = ClientLimits & {
  id: number; name: string; phone?: string; email?: string; is_active: boolean;
  traffic_total: number; traffic_limit: number; traffic_up: number; traffic_down: number; profiles: Profile[];
  device_system?: string; network?: {city?: string; provider?: string; at:number} | null;
  connection_status: 'online' | 'offline' | 'unknown'; connected_protocols: string[];
  can_delete: boolean; can_pause: boolean; can_change_group: boolean;
  group_id: number | null; group: ClientGroup | null; last_seen_at: string | null;
  exit_route?: ExitRoute;
};
type SortField = 'status' | 'name' | 'traffic' | 'protocol' | 'created' | 'online';

async function responseError(response: Response, fallback: string) {
  const body = await response.json().catch(() => ({}));
  return typeof body.detail === 'string' ? body.detail : fallback;
}
const formatTraffic = formatBytes;

const ClientsTable: React.FC<{ description?: string }> = ({ description = 'Пользователи, условия подписки и профили подключения' }) => {
  const confirm = useConfirm();
  const queryClient = useQueryClient();
  const user = useCurrentUser();
  const isAdmin = user.role === 'admin';
  const canIssue = isAdmin || user.can_issue_subscriptions;
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const [qr, setQr] = useState<{name: string; url: string} | null>(null);
  const delivery = useMutation({
    mutationFn: async ({id, name, copy}: {id: number; name: string; copy: boolean}) => {
      const response = await apiFetch(`/api/v1/clients/${id}/profiles`);
      if (!response.ok) throw new Error();
      const {subscription_url: url} = await response.json();
      if (!url || typeof url !== 'string') throw new Error();
      if (copy) await navigator.clipboard.writeText(url);
      else setQr({name, url});
    },
  });
  const [search, setSearch] = useState(params.get('q') || '');
  useEffect(() => {
    if (params.get('create') === '1') {
      const next = new URLSearchParams(params); next.delete('create');
      navigate(`/clients/new?${next}`, { replace: true });
    }
  }, [params, navigate]);
  const createModalOpen = useLocation().pathname === "/clients/new";
  const setCreateModalOpen = (open: boolean) => { if (open) navigate("/clients/new?" + params.toString()); };
  const createOpen = createModalOpen || params.get('create') === '1';
  const setCreateOpen = (open: boolean) => {
    setCreateModalOpen(open);
    if (!open && params.has('create')) {
      const next = new URLSearchParams(params); next.delete('create'); setParams(next, { replace: true });
    }
  };
  const [name, setName] = useState('');
  const [phone, setPhone] = useState('');
  const [email, setEmail] = useState('');
  const [newGroupId, setNewGroupId] = useState<string | null>(null);
  const [newExitId, setNewExitId] = useState<number | null>(null);
  const exits = useExitOptions(isAdmin);
  const [subscription, setSubscription] = useState<SubscriptionValues>({ period: 'month', date: '', quotaGB: '', cdnQuotaGB: '' });
  const [error, setError] = useState('');
  const [groupEditor, setGroupEditor] = useState<ClientGroup | 'new' | null>(null);
  const q = params.get('q') || '';
  const status = params.get('status') || 'all';

  const sort = (params.get('sort') || 'created') as SortField;
  const order = params.get('order') || 'desc';
  const groupFilter = params.get('group') || '';
  const exitFilter = isAdmin ? params.get('exit') || '' : '';

  useEffect(() => {
    const timer = window.setTimeout(() => {
      const next = new URLSearchParams(params);
      if (search.trim()) next.set('q', search.trim()); else next.delete('q');
      if (next.toString() !== params.toString()) setParams(next, { replace: true });
    }, 300);
    return () => window.clearTimeout(timer);
  }, [search, params, setParams]);

  const groups = useQuery({
    queryKey: ['clientGroups'],
    queryFn: () => groupRequest<GroupSummary>('/api/v1/client-groups'),
    refetchInterval: 15000,
  });
  const clientsQuery = useQuery<Client[]>({
    queryKey: ['clients', q, status, sort, order, groupFilter, exitFilter, isAdmin],
    enabled: !createModalOpen,
    refetchInterval: 15000,
    queryFn: async () => {
      const query = new URLSearchParams({ q, status: 'all', sort, order });
      if (groupFilter) query.set('group_id', groupFilter);
      if (exitFilter) query.set('exit_node_id', exitFilter);
      const response = await apiFetch(`/api/v1/clients?${query}`);
      if (!response.ok) throw new Error(await responseError(response, 'Не удалось загрузить клиентов'));
      return response.json();
    },
  });
  const refreshClients = () => {
    void queryClient.invalidateQueries({ queryKey: ['clients'] });
    void queryClient.invalidateQueries({ queryKey: ['clientGroups'] });
    void queryClient.invalidateQueries({ queryKey: ['clientExitOptions'] });
  };
  const createMutation = useMutation({
    mutationFn: async () => {
      const selectedGroup = newGroupId ?? (groupFilter !== '0' ? groupFilter : '');
      const response = await apiFetch('/api/v1/clients', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name, phone, email, group_id: selectedGroup ? Number(selectedGroup) : null, ...(isAdmin ? { exit_node_id: newExitId } : {}), ...subscriptionPayload(subscription) }),
      }, 'new-client-drawer');
      if (!response.ok) throw new Error(await responseError(response, 'Не удалось создать клиента'));
      return response.json();
    },
    onSuccess: (result) => {
      // Закрываем форму до перехода, чтобы снять защиту несохранённых изменений.
      flushSync(() => setCreateOpen(false));
      setName(''); setPhone(''); setEmail(''); setError(''); setNewGroupId(null);
      setNewExitId(null);
      setSubscription({ period: 'month', date: '', quotaGB: '', cdnQuotaGB: '' });
      navigate(`/clients/${result.client.id}/access`);
    },
    onError: (reason: Error) => setError(reason.message),
    onSettled: refreshClients,
  });
  const deleteMutation = useMutation({
    mutationFn: async (id: number) => {
      const response = await apiFetch(`/api/v1/clients/${id}`, { method: 'DELETE' });
      if (!response.ok) throw new Error(await responseError(response, 'Не удалось удалить клиента'));
    },
    onError: (reason: Error) => setError(reason.message), onSettled: refreshClients,
  });
  const pauseMutation = useMutation({
    mutationFn: async (client: Client) => {
      const response = await apiFetch(`/api/v1/clients/${client.id}/status`, {
        method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ is_active: !client.is_active }),
      });
      if (!response.ok) throw new Error(await responseError(response, 'Не удалось изменить доступ клиента'));
    },
    onError: (reason: Error) => setError(reason.message), onSettled: refreshClients,
  });
  const assignGroup = useMutation({
    mutationFn: ({ id, groupId }: { id: number; groupId: string }) => groupRequest(`/api/v1/clients/${id}/group`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ group_id: groupId ? Number(groupId) : null }),
    }),
    onError: (reason: Error) => setError(reason.message), onSettled: refreshClients,
  });
  const setFilter = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value); else next.delete(key);
    setParams(next);
  };
  const all = clientsQuery.data || [];
  const now = clientsQuery.dataUpdatedAt;
  const remaining = (c: Client) => c.expires_at ? Math.ceil((Date.parse(c.expires_at) - now) / 86400000) : Infinity;
  const tabs = [
    {key:'all', title:'Все клиенты', icon:Users, rows:all},
    {key:'online', title:'Онлайн', icon:Radio, rows:all.filter(c => c.connection_status === 'online')},
    {key:'expiring', title:'Истекают за 7 дней', icon:Clock3, rows:all.filter(c => remaining(c)>0 && remaining(c)<=7)},
    {key:'paused', title:'На паузе', icon:PauseCircle, rows:all.filter(c => !c.is_active)},
  ];
  const rows = tabs.find(t => t.key === status)?.rows ?? all.filter(c => (c.is_active && c.access_allowed) === (status === 'active'));

  const selectedGroup = groups.data?.groups.find(g => String(g.id) === groupFilter);

  if (createModalOpen && canIssue) return <div className="new-client-page"><button className="ui-button ui-button-secondary" onClick={() => navigate("/clients")}>← К списку клиентов</button><header className="dashboard-heading"><div><div className="dashboard-eyebrow">ЛЮДИ И ПОДКЛЮЧЕНИЯ</div><h1>Новый клиент</h1><p>Подписка, доступ и параметры подключения</p></div></header>      <form id="new-client-drawer" data-editable onSubmit={event => { event.preventDefault(); setError(''); createMutation.mutate(); }} className="client-editor-form ui-card new-client-form">
        <p className="client-form-hint">Создадим подписку и профили всех включённых протоколов.</p>
        {error && <div role="alert" className="client-form-error">{error}</div>}
        <label>Имя клиента<input autoFocus required maxLength={64} value={name} onChange={event => setName(event.target.value)} placeholder="Имя или название" /></label>
        <label>Группа<select aria-label="Группа" disabled={groups.isLoading || groups.isError} value={newGroupId ?? (groupFilter !== '0' ? groupFilter : '')} onChange={event => setNewGroupId(event.target.value)}><option value="">Без группы</option>{groups.data?.groups.map(group => <option key={group.id} value={group.id}>{group.name}</option>)}</select></label>
        <label>Телефон <span>необязательно</span><input value={phone} onChange={event => setPhone(event.target.value)} placeholder="+7 …" /></label>
        <label>Электронная почта <span>необязательно</span><input type="email" value={email} onChange={event => setEmail(event.target.value)} placeholder="mail@example.com" /></label>
        {isAdmin && (exits.data ? <ExitNodeSelect options={exits.data} value={newExitId} onChange={setNewExitId} disabled={createMutation.isPending} /> : <p className="client-form-hint">Общий маршрут панели. Индивидуальный выход можно выбрать в карточке клиента после создания.</p>)}
        <div className="client-subscription-fields"><h3>Условия подписки</h3><SubscriptionFields value={subscription} onChange={setSubscription} /></div>
        <button disabled={createMutation.isPending || groups.isLoading || groups.isError} className="ui-button ui-button-primary">{createMutation.isPending ? 'Создаём…' : 'Создать клиента'}<ArrowRight size={16} /></button>
      </form>
</div>;

  return <div className="clients-workspace directory">
    <header className="directory-heading"><h1>Клиенты</h1><p className="sr-only">{description}</p>
      {isAdmin && <button title="Управление группами" onClick={()=>setGroupEditor(selectedGroup || 'new')}><FolderPlus size={17}/>{selectedGroup ? 'Изменить группу' : 'Новая группа'}</button>}
      {canIssue && <button onClick={() => { setError(''); setNewGroupId(null); setCreateOpen(true); }} className="ui-button ui-button-primary"><Plus size={17} />Добавить клиента</button>}
    </header>
    {groups.isError && <div role="alert" className="client-form-error">Не удалось загрузить группы. <button onClick={() => groups.refetch()}>Повторить</button></div>}
    {groupEditor && isAdmin && <GroupEditor group={groupEditor === 'new' ? null : groupEditor} onClose={() => setGroupEditor(null)} />}
    <div className="directory-summary">
      {tabs.map(({key,title,icon:Icon,rows:subset})=><button key={key} aria-pressed={status===key} onClick={()=>setFilter('status',key)}>
        <i><Icon size={18}/></i>{title}<b>{clientsQuery.isLoading ? '…' : subset.length}</b>
      </button>)}
    </div>
    <div className="directory-tools">
      <label><Search size={17}/><input aria-label="Поиск клиентов" value={search} onChange={event=>setSearch(event.target.value)} placeholder={isAdmin ? 'Имя, номер, город или оператор' : 'Имя, телефон или почта'}/></label>
      <select aria-label="Группа" value={groupFilter} onChange={e=>setFilter('group',e.target.value)}>
        <option value="">Все группы</option>
        {groups.data?.groups.map(g=><option key={g.id} value={g.id}>{g.name}</option>)}
        <option value="0">Без группы</option>
      </select>
      {isAdmin && <select aria-label="Фильтр по выходу" value={exitFilter} onChange={e=>setFilter('exit',e.target.value)}>
        <option value="">Все узлы</option><option value="0">Общий маршрут</option>
        {exits.data?.nodes.map(n=><option key={n.id} value={n.id}>{n.name}</option>)}
      </select>}
      <select aria-label="Сортировка" value={sort+'-'+order} onChange={e=>{
        const [field,direction]=e.target.value.split('-');
        const next=new URLSearchParams(params); next.set('sort',field); next.set('order',direction); setParams(next);
      }}>
        <option value="created-desc">Сначала новые</option><option value="created-asc">Сначала старые</option>
        <option value="online-desc">Сначала онлайн</option>
        {['name','traffic','protocol','status'].map((field,index)=>['asc','desc'].map(dir=><option key={field+dir} value={field+'-'+dir}>{['Имя','Трафик','Протоколы','Доступ'][index]} {dir==='asc'?'↑':'↓'}</option>))}
      </select>
    </div>
    <section>
      {error && !createOpen && <div role="alert" className="client-form-error mx-5 my-3">{error}</div>}
      {clientsQuery.isError && <div role="alert" className="client-form-error mx-5 my-3">Не удалось загрузить клиентов. <button onClick={() => clientsQuery.refetch()}>Повторить</button></div>}
      {qr && canIssue && <dialog className="subscription-preview" ref={el => { if (el && !el.open) el.showModal(); }} onClose={() => setQr(null)} aria-label="QR-код подписки">
        <h3>{qr.name}</h3>
        <QRCodeSVG value={qr.url} size={220} includeMargin />
        <form method="dialog"><button className="ui-button ui-button-secondary">Закрыть</button></form>
      </dialog>}
      <div className="client-cards">
        {rows.map(client => {
          const days=remaining(client);
          const online=client.connection_status==='online';
          const node=client.exit_route?.node;
          const geo=[client.network?.city,client.network?.provider].filter(Boolean).join(' · ');
          const protocol=client.connected_protocols?.[0] || client.profiles.find(p=>p.is_enabled)?.kind;
          const Device=/Windows|Linux|Mac/i.test(client.device_system || '') ? Monitor : Smartphone;
          const paused=!client.is_active;
          const blocked=paused || !client.access_allowed;
          const expiry=client.expires_at ? new Date(client.expires_at).toLocaleDateString('ru-RU',{day:'numeric',month:'short',year:'numeric'}) : 'Бессрочно';
          const usage=client.monthly_traffic_limit ? Math.min(100,100*client.monthly_traffic_used/client.monthly_traffic_limit) : 0;
          return <article key={client.id} className="client-card" aria-label={client.name}>
            <dialog id={`client-info-${client.id}`} aria-label="Настройки клиента" className="subscription-preview">
        <h3>{client.name}</h3>
        <p>{client.email || client.phone}</p>
        <p>{lastOnlineLabel(client.last_seen_at)}</p>
        <p>Всего: {formatTraffic(client.traffic_total)} · Обход БС: {formatTraffic(client.cdn_monthly_traffic_used)} / {client.cdn_monthly_traffic_limit ? formatTraffic(client.cdn_monthly_traffic_limit) : '∞'}</p>
        <p>Обновление: {formatSubscriptionDate(client.traffic_period_end)}</p>
        <p>{client.profiles.filter(p=>p.is_enabled).map(p=>translateProfile(p.kind)).join(' · ')}</p>
        {canIssue && <button onClick={()=>{(document.getElementById("client-info-"+client.id) as HTMLDialogElement)?.close();navigate('/clients/'+client.id+'/access')}}>{isAdmin?'Настроить доступ':'Выдать подключение'}</button>}
            {(isAdmin || (user.can_delete_subscriptions && client.can_delete)) && <button disabled={deleteMutation.isPending} title="Удалить клиента" aria-label={`Удалить клиента ${client.name}`} onClick={async () => { (document.getElementById("client-info-"+client.id) as HTMLDialogElement)?.close(); if (await confirm({ title: 'Удалить клиента?', description: `Клиент «${client.name}» и его профили будут удалены. Это действие нельзя отменить.`, confirmText: 'Удалить клиента', tone: 'danger' })) deleteMutation.mutate(client.id); }} className="ui-button client-delete-action"><Trash2 size={16} />Удалить клиента</button>}
        <form method="dialog"><button>Закрыть</button></form>
      </dialog>
            <div className="person">
              <b className="initials">{client.name.trim().split(/\s+/).slice(0,2).map(w=>w.charAt(0)).join('').toUpperCase()}</b>
              <div><h2>{client.name}</h2><div className="membership">№ {client.id}
            <div className="membership-group">{(isAdmin || (canIssue && client.can_change_group)) ? <select aria-label={`Группа клиента ${client.name}`} value={client.group_id ?? ''} disabled={assignGroup.isPending || groups.isError || groups.isLoading} onChange={event => { setError(''); assignGroup.mutate({ id: client.id, groupId: event.target.value }); }}><option value="">Без группы</option>{groups.data?.groups.map(group => <option key={group.id} value={group.id}>{group.name}</option>)}</select> : <span>{client.group?.name || 'Без группы'}</span>}</div>
              </div></div>
              <button aria-label={isAdmin?'Настроить доступ':canIssue?'Выдать подключение':'Сведения о клиенте'} title="Настройки клиента" onClick={()=>(document.getElementById("client-info-"+client.id) as HTMLDialogElement)?.showModal()}><SlidersHorizontal size={18}/></button>
            </div>
            <div className="presence-line">
              <span title={lastOnlineLabel(client.last_seen_at)} className={blocked?'warning':online?'connected':''}><i/>
                {paused?'Пауза':blocked?clientStatus(client.blocked_reason):online?'Онлайн':client.last_seen_at?new Date(client.last_seen_at).toLocaleString('ru-RU',{day:'numeric', month:'short',hour:'2-digit',minute:'2-digit'}):client.connection_status==='unknown'?'Нет данных':'Офлайн'}
              </span>
              {protocol && <strong title={translateProfile(protocol)}>{protocol.toLowerCase().startsWith('vless')?'VLESS':translateProfile(protocol)}</strong>}
            </div>
            {isAdmin && <>
              <div className="fact"><Device/>{client.device_system || 'Устройство неизвестно'}{geo && <b title="Последняя сеть VPN"><MapPin/>{geo}</b>}</div>
              <div className="fact"><Globe2/>Узел выхода<button title={client.exit_route?.mode === "node" ? "Своя нода" : "Общий маршрут"} aria-label={`Изменить выход клиента ${client.name}`} onClick={()=>navigate(`/clients/${client.id}/access`)}>
                {node?.country_code && <CountryFlag code={node.country_code}/>}{node?.name || (client.exit_route?'Автовыбор':'Нет данных')}<ChevronDown/>
              </button></div>
            </>}
            <div className="fact"><CalendarDays/>Подписка<b className={days<=7?'warning':''}>{days<=0?'Истекла':days<=7?'Осталось '+days+' дн. · '+expiry:client.expires_at?'до '+expiry:expiry}</b></div>
            <div className="usage"><div>Трафик за месяц<span><b>{formatTraffic(client.monthly_traffic_used)}</b> / {client.monthly_traffic_limit?formatTraffic(client.monthly_traffic_limit):'∞'}</span></div>
              <progress max={100} value={usage} aria-label={`Трафик ${client.name}`} className={usage>=80?'high':''}/>
            </div>
            <footer>
              {canIssue && <>
              <button className="share-link" disabled={delivery.isPending} title="Копировать ссылку" aria-label={`Копировать ссылку для ${client.name}`} onClick={() => delivery.mutate({id: client.id, name: client.name, copy: true})}><Copy size={16} />Ссылка</button>
              <button className="qr-icon" disabled={delivery.isPending} title="QR-код подписки" aria-label={`QR-код для ${client.name}`} onClick={() => delivery.mutate({id: client.id, name: client.name, copy: false})}><QrCode size={16} /></button>
              </>}
              {isAdmin && <ClientQuickActions client={client} variant="card" refresh={async()=>refreshClients()}/>}
            {(isAdmin || (user.can_pause_subscriptions && client.can_pause)) && <button disabled={pauseMutation.isPending} onClick={async () => { setError(''); if (await confirm({ title: client.is_active ? 'Приостановить доступ?' : 'Возобновить доступ?', description: client.is_active ? `Доступ клиента «${client.name}» будет приостановлен. Профили и ссылки сохранятся.` : `Доступ клиента «${client.name}» будет возобновлён. Срок и лимиты подписки сохранятся.`, confirmText: client.is_active ? 'Приостановить' : 'Возобновить', tone: client.is_active ? 'warning' : 'default' })) pauseMutation.mutate(client); }} title={client.is_active ? 'Приостановить' : 'Возобновить'} aria-label={client.is_active ? 'Приостановить' : 'Возобновить'} className="ui-button ui-button-secondary">{client.is_active ? <Pause size={16} /> : <Play size={16} />}</button>}
            </footer>
          {delivery.variables?.id === client.id && <small role="status">{delivery.isError ? 'Не удалось получить или скопировать ссылку. Откройте настройки доступа.' : delivery.isSuccess && delivery.variables.copy ? 'Ссылка скопирована' : ''}</small>}
          </article>;
        })}
        {clientsQuery.isLoading && <div className="client-list-empty">Загрузка клиентов…</div>}
        {!clientsQuery.isLoading && !clientsQuery.isError && !rows.length && <div className="client-list-empty"><Users size={30} /><b>Клиенты не найдены</b><span>{q || status !== 'all' ? 'Попробуйте изменить поиск или фильтр.' : groupFilter ? 'Добавьте клиента в эту группу или выберите другую.' : 'Создайте первую подписку, чтобы начать работу.'}</span></div>}
      </div>
      <footer className="client-list-footer"><span>Онлайн — трафик за последние 3 минуты. Проверка раз в минуту.</span><span>Время активности — по часовому поясу устройства</span></footer>
    </section>
  </div>;
};

export default ClientsTable;
