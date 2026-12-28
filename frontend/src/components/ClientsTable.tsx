import { cityName } from '../utils/location';
import { useConfirm } from '../contexts/ConfirmationContext';
import React, { useEffect, useState } from 'react';
import { flushSync } from 'react-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate, useSearchParams, useLocation } from 'react-router-dom';
import { Pencil, Plus, Search, Trash2, Pause, Play, KeyRound, Users, SlidersHorizontal, ArrowRight, RefreshCw, ArrowDown, ArrowUp, Radio, Clock, CirclePause, Copy, QrCode, CalendarPlus, Smartphone, Monitor, Globe2, CalendarDays, MapPin, ChevronDown } from 'lucide-react';
import { useCurrentUser } from '../contexts/AuthContext';
import { apiFetch } from '../utils/api';
import { formatBytes, translateProfile } from '../utils/ru';
import SubscriptionFields from './SubscriptionFields';

import { GroupEditor } from './ClientGroups';
import { groupRequest } from '../utils/clientGroups';
import type { ClientGroup, GroupSummary } from './ClientGroups';
import { clientStatus, formatSubscriptionDate, subscriptionPayload } from '../utils/subscriptions';
import { lastOnlineLabel } from '../utils/clientPresence';
import Drawer from './ui/Drawer';
import CountryFlag from './ui/CountryFlag';
import { QRCodeSVG } from 'qrcode.react';
import { SubscriptionEditor } from '../pages/ClientAccessPage';
import ClientExitRoute, { ExitNodeSelect } from './ClientExitRoute';
import { useExitOptions } from '../utils/clientExit';
import type { ExitRoute } from '../utils/clientExit';
import type { ClientLimits, SubscriptionValues } from '../utils/subscriptions';

type Profile = { id: number; kind: string; is_enabled: boolean };
const appLabels: Record<string,string> = {
  happ:'Happ', karing:'Karing', hiddify:'Hiddify', v2rayng:'v2rayNG', streisand:'Streisand',
  shadowrocket:'Shadowrocket', 'sing-box':'sing-box', clashmeta:'Clash Meta', clash:'Clash',
};

type Client = ClientLimits & {
  id: number; name: string; phone?: string; email?: string; is_active: boolean;
  traffic_total: number; traffic_limit: number; traffic_up: number; traffic_down: number; profiles: Profile[];
  last_device?: {system:string; app:string; at:number} | null;
  network?: {country?: string; city?: string; provider?: string; at:number} | null;
  connection_status: 'online' | 'offline' | 'unknown'; connected_protocols: string[];
  can_delete: boolean; can_pause: boolean; can_change_group: boolean;
  group_id: number | null; group: ClientGroup | null; last_seen_at: string | null;
  exit_route?: ExitRoute;
};
type SortField = 'status' | 'name' | 'traffic' | 'protocol' | 'created' | 'online' | 'expiry';

async function responseError(response: Response, fallback: string) {
  const body = await response.json().catch(() => ({}));
  return typeof body.detail === 'string' ? body.detail : fallback;
}
const formatTraffic = formatBytes;

function EditClient({ client, close, saved }: { client: Client; close: () => void; saved: () => void }) {
  const confirm = useConfirm();
  const [original] = useState(client.name);
  const [name, setName] = useState(original);
  const dirty = name.trim() !== original;
  const save = useMutation({
    mutationFn: async () => {
      const response = await apiFetch(`/api/v1/clients/${client.id}`, {
        method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: name.trim() }),
      }, 'edit-client');
      if (!response.ok) throw new Error(await responseError(response, 'Не удалось изменить имя клиента.'));
    },
    onSuccess: saved,
  });
  async function dismiss() {
    if (!dirty || await confirm({ title: 'Отменить изменения?', description: 'Введённые данные не сохранятся.', confirmText: 'Отменить изменения', tone: 'warning' })) close();
  }
  return <Drawer title="Переименовать клиента" dirty={dirty} busy={save.isPending} onClose={dismiss}>
    <form id="edit-client" data-editable className="client-editor-form" onSubmit={event => {
      event.preventDefault();
      if (dirty && name.trim() && !save.isPending) save.mutate();
    }}>
      <p className="client-form-hint">Клиент № {client.id} · Ссылка подписки и настройки подключения сохранятся.</p>
      <label>Имя клиента<input autoFocus required maxLength={64} disabled={save.isPending} value={name} onChange={e => setName(e.target.value)}/></label>
      {save.isError && <p role="alert" className="client-form-error">{save.error.message}</p>}
      <div className="flex flex-wrap gap-3">
        <button type="submit" className="ui-button ui-button-primary" disabled={!dirty || !name.trim() || save.isPending}>{save.isPending ? 'Сохранение…' : 'Сохранить'}</button>
        <button type="button" className="ui-button ui-button-secondary" disabled={save.isPending} onClick={dismiss}>Отмена</button>
      </div>
    </form>
  </Drawer>;
}

const ClientsTable: React.FC<{ description?: string }> = ({ description = 'Пользователи, условия подписки и профили подключения' }) => {
  const confirm = useConfirm();
  const queryClient = useQueryClient();
  const user = useCurrentUser();
  const isAdmin = user.role === 'admin';
  const canIssue = isAdmin || user.can_issue_subscriptions;
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const [search, setSearch] = useState(params.get('q') || '');
  useEffect(() => {
    if (params.get('create') === '1') {
      const next = new URLSearchParams(params); next.delete('create');
      navigate(`/clients/new?${next}`, { replace: true });
    }
  }, [params, navigate]);
  const createModalOpen = useLocation().pathname === "/clients/new";
  const setCreateModalOpen = (open: boolean) => { if (open) navigate("/clients/new?" + params.toString()); };
  const setCreateOpen = (open: boolean) => {
    setCreateModalOpen(open);
    if (!open && params.has('create')) {
      const next = new URLSearchParams(params); next.delete('create'); setParams(next, { replace: true });
    }
  };
  const [submitted,setSubmitted]=useState(false);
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
  const [panel, setPanel] = useState<{id:number; mode:'exit'|'renew'|'qr'|'edit'} | null>(null);
  const [notice, setNotice] = useState('');
  useEffect(() => {
    if (!notice) return;
    const timer = setTimeout(() => setNotice(''), 3500);
    return () => clearTimeout(timer);
  }, [notice]);
  const profiles = async (id: number) => {
    const response = await apiFetch(`/api/v1/clients/${id}/profiles`);
    if (!response.ok) throw new Error(await responseError(response, 'Нет доступа к подписке'));
    const data = await response.json() as {subscription_url:string};
    return data;
  };
  const qr = useQuery({
    queryKey: ['cardProfiles', panel?.id], enabled: canIssue && panel?.mode === 'qr',
    queryFn: () => profiles(panel!.id), retry: false, gcTime: 0,
  });
  const copy = async (id:number) => {
    try {
      const data = await profiles(id);
      if (!data.subscription_url) throw new Error('Ссылка недоступна');
      await navigator.clipboard.writeText(data.subscription_url);
      setNotice('Ссылка скопирована');
    } catch (e) { setNotice(e instanceof Error ? e.message : 'Не удалось скопировать ссылку'); }
  };
  const fields: Record<SortField, [string,string,string]> = {
    created: ['Дата создания','Сначала старые','Сначала новые'],
    traffic: ['За месяц','Меньше трафика сначала','Больше трафика сначала'],
    name: ['Имя','От А до Я','От Я до А'],
    online: ['Активность','Сначала офлайн','Сначала онлайн'],
    expiry: ['Осталось','Скоро истекают','Позже истекают'],
    status: ['Доступ','Сначала без доступа','Сначала с доступом'],
    protocol: ['Протокол','От А до Я','От Я до А'],
  };
  const requested = params.get('sort') as SortField;
  const sort: SortField = Object.hasOwn(fields, requested) ? requested : 'created';
  const order = params.get('order') === 'asc' ? 'asc' : 'desc';
  const Direction = order === 'asc' ? ArrowUp : ArrowDown;
  const changeSort = (field: SortField) => {
    const ascending = field === sort ? order === 'desc' : ['name','protocol','expiry'].includes(field);
    const next = new URLSearchParams(params);
    next.set('sort', field);
    next.set('order', ascending ? 'asc' : 'desc');
    setParams(next);
  };
  const column = (field: SortField, label: string) => (
    <button type="button" className={field === 'traffic' ? 'volume' : undefined}
      aria-pressed={field === sort} onClick={() => changeSort(field)}
      title={field === sort ? fields[field][order === 'asc' ? 1 : 2] : 'Сортировать по столбцу'}>
      {label}{field === sort && <Direction aria-hidden="true" />}
    </button>
  );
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
    queryKey: ['clients', '', 'all', sort, order, groupFilter, exitFilter, isAdmin],

    refetchInterval: 15000,
    queryFn: async () => {
      const query = new URLSearchParams({ status: 'all', sort, order });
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
  const operation = React.useRef<string | null>(null);
  const [checking, setChecking] = useState(false);
  const [uncertain, setUncertain] = useState(false);
  const createMutation = useMutation({
    mutationFn: async () => {
      const selectedGroup = newGroupId ?? (groupFilter !== '0' ? groupFilter : '');
      const payload = subscriptionPayload(subscription);
      const request_id = operation.current ??= Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, '0')).join('');
      const body = JSON.stringify({ request_id, name, phone, email, group_id: selectedGroup ? Number(selectedGroup) : null,
        ...(isAdmin ? { exit_node_id: newExitId } : {}), ...payload });
      const response = await apiFetch('/api/v1/clients', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body,
      }, 'new-client-drawer').catch(() => null);
      if (response && !response.ok && response.status < 500) {
        setUncertain(false);
        throw new Error(await responseError(response, 'Не удалось создать клиента'));
      }
      const result = response?.ok ? await response.json().catch(() => null) : null;
      if (result?.client?.id) return result;
      setChecking(true);
      try {
        for (const delay of [1000, 2000, 3000, 4000]) {
          await new Promise(resolve => setTimeout(resolve, delay));
          const status = await apiFetch('/api/v1/clients/creation/' + request_id, {
            cache: 'no-store', signal: AbortSignal.timeout(4000),
          }).catch(() => null);
          const saved = status?.ok ? await status.json().catch(() => null) : null;
          if (saved?.client?.id) return saved;
        }
      } finally {
        setChecking(false);
      }
      setUncertain(true);
      throw new Error('Не удалось подтвердить создание. Повторите отправку в этой форме, чтобы избежать дубля.');
    },
    onSuccess: (result) => {
      operation.current = null;
      setUncertain(false);
      // Закрываем форму до перехода, чтобы снять защиту несохранённых изменений.
      flushSync(() => {
        window.dispatchEvent(new CustomEvent('api:mutation-saved', {
          detail: { scope: document.getElementById('client-create-dialog') },
        }));
        setSubmitted(true);
      });
      setName(''); setPhone(''); setEmail(''); setError(''); setNewGroupId(null);
      setNewExitId(null);
      setSubscription({ period: 'month', date: '', quotaGB: '', cdnQuotaGB: '' });
      // Дождаться снятия блокировки перехода после закрытия диалога.
      window.setTimeout(() => navigate(`/clients/${result.client.id}/access`, { replace: true }), 0);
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
  const now = clientsQuery.dataUpdatedAt;
  const days = (c:Client) => c.expires_at ? Math.ceil((Date.parse(c.expires_at) - now)/86400000) : Infinity;
  const matches = (c:Client, key:string) => {
    switch (key) {
      case 'online': return c.is_active && c.access_allowed && c.connection_status === 'online';
      case 'expiring': return days(c) > 0 && days(c) <= 7;
      case 'disabled': return !c.is_active;
      case 'active': return c.is_active && c.access_allowed;
      default: return true;
    }
  };
  const clients = clientsQuery.data || [];
  const filtered = clients.filter(c => !q || [c.name,c.id,c.phone,c.email,c.network?.city,cityName(c.network),c.network?.provider].join(' ').toLowerCase().includes(q.toLowerCase()));
  const rows = filtered.filter(c => matches(c,status));
  const selectedId = Number(params.get('selected'));
  const selectClient = (id:number) => {
    const next = new URLSearchParams(params);
    next.set('selected', String(id));
    setParams(next, {replace:true});
  };
  const selected = rows.find(row => row.id === selectedId) ?? rows.find(row => String(row.id) === q) ?? rows[0];
  const stats = [['all','Все клиенты',Users],['online','Онлайн',Radio],['expiring','Истекают за 7 дней',Clock],['disabled','На паузе',CirclePause]] as const;
  const client = clients.find(c => c.id === panel?.id);
  const refresh = async () => {
    refreshClients();
    await queryClient.invalidateQueries({queryKey:['clientProfiles',client?.id]});
  };
  const closeCreation = () => navigate('/clients?' + params.toString(), { replace: true });
  const creation = createModalOpen && canIssue && !submitted && <Drawer id="client-create-dialog" title="Добавить клиента"
    dirty={!!(name || phone || email || newExitId !== null || newGroupId !== null || subscription.period!=='month' || subscription.quotaGB || subscription.cdnQuotaGB || subscription.date)} busy={createMutation.isPending}
    onClose={closeCreation}>
      <form id="new-client-drawer" data-editable onSubmit={event => { event.preventDefault(); if (!createMutation.isPending) { setError(''); createMutation.mutate(); } }} className="client-editor-form client-create-form">
        <fieldset disabled={createMutation.isPending || uncertain}>
        <div className="create-pair">
        <label>Имя клиента<input autoFocus required maxLength={64} value={name} onChange={event => setName(event.target.value)} placeholder="Имя или название" /></label>
        <label>Группа<select aria-label="Группа" disabled={groups.isLoading || groups.isError} value={newGroupId ?? (groupFilter !== '0' ? groupFilter : '')} onChange={event => setNewGroupId(event.target.value)}><option value="">Без группы</option>{groups.data?.groups.map(group => <option key={group.id} value={group.id}>{group.name}</option>)}</select></label>
        </div>
        <details><summary>Контактные данные <span>необязательно</span></summary>
        <div className="create-pair">
        <label>Телефон<input type="tel" value={phone} onChange={event => setPhone(event.target.value)} placeholder="+7 …" /></label>
        <label>Электронная почта<input type="email" value={email} onChange={event => setEmail(event.target.value)} placeholder="mail@example.com" /></label>
        </div></details>
        {isAdmin && (exits.data ? <ExitNodeSelect options={exits.data} value={newExitId} onChange={setNewExitId} disabled={createMutation.isPending} /> : <p className="client-form-hint">Общий маршрут панели. Индивидуальный выход можно выбрать в карточке клиента после создания.</p>)}
        <div className="client-subscription-fields"><h3>Условия подписки</h3><SubscriptionFields columns value={subscription} onChange={setSubscription} /></div>
        </fieldset>
        {error && <div role="alert" className="client-form-error">{error}</div>}
        <div className="create-actions">
        <button type="button" className="ui-button ui-button-secondary" disabled={createMutation.isPending} onClick={closeCreation}>Отмена</button>
        <button disabled={createMutation.isPending || groups.isLoading || groups.isError} className="ui-button ui-button-primary">{checking ? 'Проверяем результат…' : createMutation.isPending ? 'Создаём…' : uncertain ? 'Повторить отправку' : 'Создать клиента'}<ArrowRight size={16} /></button>
        </div>
      </form>
    </Drawer>;

  return <div className="clients-workspace">
    {creation}
    <div className="people">
      <div className="flex heading"><h1>Клиенты</h1>
        {canIssue && <button className="primary" onClick={() => {setError(''); setSubmitted(false); operation.current = null; setUncertain(false); setNewGroupId(null); setCreateOpen(true);}}><Plus />Добавить клиента</button>}
      </div>
      {!isAdmin && <p>{description}</p>}
      <nav className="summary" aria-label="Статус клиентов">
        {stats.map(([key,label,Icon]) => <button key={key} aria-pressed={status===key} onClick={() => setFilter('status',status===key ? '' : key)}>
          <i><Icon /></i>{label}<b>{clientsQuery.data ? filtered.filter(c=>matches(c,key)).length : '…'}</b>
        </button>)}
      </nav>
      <div className="tools">
        <label><Search /><input aria-label="Поиск клиентов" placeholder="Имя, номер, город или оператор" value={search} onChange={e=>setSearch(e.target.value)}/></label>
        <select aria-label="Группа" value={groupFilter} onChange={e=>{
          const v=e.target.value;
          if(v==='new') setGroupEditor('new');
          else if(v==='edit') setGroupEditor(groups.data?.groups.find(g=>String(g.id)===groupFilter) || null);
          else setFilter('group',v);
        }}>
          <option value="">Все группы</option><option value="0">Без группы</option>
          {groups.data?.groups.map(g=><option key={g.id} value={g.id}>{g.name} · {g.count}</option>)}
          {isAdmin && <option value="new">+ Новая группа</option>}
          {isAdmin && Number(groupFilter)>0 && <option value="edit">Настроить группу</option>}
        </select>
        {isAdmin && <select aria-label="Фильтр по выходу" value={exitFilter} onChange={e=>setFilter('exit',e.target.value)}>
          <option value="">Все узлы</option><option value="0">Общий маршрут</option>
          {exits.data?.nodes.map(n=><option key={n.id} value={n.id}>{n.name} · {n.assigned_clients ?? 0}</option>)}
        </select>}
        <div className="client-sort">
          <select aria-label="Сортировка" value={sort} onChange={e=>changeSort(e.target.value as SortField)}>
            {Object.entries(fields).map(([field,[label]])=><option key={field} value={field}>{label}</option>)}
          </select>
          <button type="button" onClick={()=>changeSort(sort)}
            title={fields[sort][order === 'asc' ? 1 : 2]}
            aria-label={`Изменить порядок. Сейчас ${fields[sort][order === 'asc' ? 1 : 2]}`}>
            <Direction aria-hidden="true"/>
          </button>
        </div>
      </div>
      {groups.isError && <button onClick={()=>groups.refetch()}>Повторить загрузку групп</button>}
      {!createModalOpen && error && <p role="alert">{error}</p>}
      {clientsQuery.isError && <button onClick={()=>clientsQuery.refetch()}>Повторить загрузку клиентов</button>}
      {clientsQuery.isLoading && <p>Загрузка клиентов…</p>}
      {clientsQuery.data && !rows.length && <p>Клиенты не найдены</p>}
      <div className="cards flow-directory">
        {selected && <section className="flow-list" aria-label="Список клиентов">
          <div className="flow-row">
            {column('name','Клиент')}{column('online','Статус')}
            {column('traffic','За месяц')}{column('expiry','Осталось')}
          </div>
          {rows.map(row => {
            const remaining = days(row);
            const online = row.is_active && row.access_allowed && row.connection_status === 'online';
            return <button type="button" className="flow-row" key={row.id}
              aria-pressed={selected.id === row.id} onClick={() => selectClient(row.id)}>
              <span><strong>{row.name}</strong><small>№ {row.id} · {row.group?.name || 'Без группы'}</small></span>
              <span className={online ? 'online' : ''}>{!row.is_active ? 'Пауза' : !row.access_allowed ? 'Нет доступа' : online ? 'Онлайн' : 'Офлайн'}</span>
              <span className="volume">{formatBytes(row.monthly_traffic_used)}</span>
              <span className={remaining <= 7 ? 'warn' : ''}>{!row.expires_at ? '∞' : remaining <= 0 ? 'Истекла' : remaining + ' дн.'}</span>
            </button>;
          })}
        </section>}
        {selected && (() => {
          const client = selected;
          const online=client.connection_status==='online';
          const remaining=days(client);
          const ratio=client.monthly_traffic_limit>0 ? Math.min(100,100*client.monthly_traffic_used/client.monthly_traffic_limit) : 0;
          const protocols=client.profiles.filter(p=>p.is_enabled).map(p=>translateProfile(p.kind));
          const route=client.exit_route;
          const geo=[cityName(client.network),client.network?.provider].filter(Boolean).join(' · ');
          const device=client.last_device;
          const Device=/windows|linux|mac/i.test(device?.system || '') ? Monitor : Smartphone;
          const deviceName=[device?.system, device && appLabels[device.app]].filter(Boolean).join(' · ');
          return <article className="person" key={client.id} aria-label={client.name}>
            <div className="flex top">
              <i className={'avatar a'+(client.id%3)}>{client.name.trim().split(/\s+/).slice(0,2).map(w=>w.charAt(0)).join('').toUpperCase()}</i>
              <div className="name"><h2>{client.name}</h2><div className="flex"><small>№ {client.id}</small>
                <label className="pick">{(isAdmin || (canIssue && client.can_change_group)) ? <><select aria-label={`Группа клиента ${client.name}`} value={client.group_id ?? ''} disabled={assignGroup.isPending || groups.isError || groups.isLoading} onChange={event => { setError(''); assignGroup.mutate({ id: client.id, groupId: event.target.value }); }}><option value="">Без группы</option>{groups.data?.groups.map(group => <option key={group.id} value={group.id}>{group.name}</option>)}</select>{client.group?.name || "Без группы"}<ChevronDown /></> : <span>{client.group?.name || 'Без группы'}</span>}</label>
              </div></div>
              {isAdmin && <button type="button" aria-label={`Переименовать клиента ${client.name}`} title="Переименовать клиента"
                onClick={() => setPanel({id: client.id, mode: 'edit'})}><Pencil /></button>}
              <details className="settings-menu" name="client-menu" onKeyDown={e=>{if(e.key==='Escape') e.currentTarget.open=false;}}><summary aria-label={'Настройки клиента '+client.name}><SlidersHorizontal /></summary><div className="space-y-4">
        <p>{client.email || client.phone || '№ '+client.id}</p>
        <p>Всего трафика · {formatTraffic(client.traffic_total)}</p>
        <p>Обход БС · {formatTraffic(client.cdn_monthly_traffic_used)} / {client.cdn_monthly_traffic_limit ? formatTraffic(client.cdn_monthly_traffic_limit) : '∞'}</p>
        <p>Обновление лимита · {formatSubscriptionDate(client.traffic_period_end)}</p>
        <p>{client.profiles.filter(p=>p.is_enabled).map(p=>translateProfile(p.kind)).join(' · ')}</p>
        {canIssue && <button onClick={() => navigate(`/clients/${client.id}/access`)} title={isAdmin ? 'Настроить доступ' : 'Выдать подключение'} aria-label={isAdmin ? 'Настроить доступ' : 'Выдать подключение'} className="ui-button ui-button-secondary grow"><KeyRound size={16} />{isAdmin ? 'Настроить доступ' : 'Выдать подключение'}</button>}
        {(isAdmin || (user.can_delete_subscriptions && client.can_delete)) && <button disabled={deleteMutation.isPending} title="Удалить клиента" aria-label={`Удалить клиента ${client.name}`} onClick={async () => { if (await confirm({ title: 'Удалить клиента?', description: `Клиент «${client.name}» и его профили будут удалены. Это действие нельзя отменить.`, confirmText: 'Удалить клиента', tone: 'danger' })) { setPanel(null); deleteMutation.mutate(client.id); } }} className="ui-button client-delete-action"><Trash2 size={16} />Удалить клиента</button>}
      </div></details>
            </div>
            <div className="flex activity">
              <span className={!client.is_active || !client.access_allowed ? 'warn' : online ? 'online' : ''}><b/>
                {!client.is_active ? 'Пауза' : !client.access_allowed ? clientStatus(client.blocked_reason) : online ? 'Онлайн' : client.last_seen_at ? lastOnlineLabel(client.last_seen_at).replace('Был онлайн ','') : 'Нет активности'}
              </span>
              <span title={protocols.join(', ')}>{client.connected_protocols?.length && online ? translateProfile(client.connected_protocols[0]) : protocols[0] || '—'}{protocols.length>1 && ' +'+(protocols.length-1)}</span>
            </div>
            {isAdmin && <>
              <div className="flex line"><Device />Устройство
                <span className="right" title={device?.at ? 'Обновление подписки · '+new Date(device.at*1000).toLocaleString('ru') : undefined}>{deviceName || 'Нет данных'}</span>
              </div>
              <div className="flex line"><MapPin />Сеть
                <span className="right" title={client.network?.at ? 'Последняя сеть · '+new Date(client.network.at*1000).toLocaleString('ru') : undefined}>{geo || 'Нет данных'}</span>
              </div>
            </>}
            {isAdmin && <div className="flex line"><Globe2 />Узел выхода
              <button className={'pick right '+(route && !['healthy','direct'].includes(route.status) ? 'warn' : '')} aria-label={'Изменить выход клиента '+client.name} onClick={()=>setPanel({id:client.id,mode:'exit'})}>
                {route?.mode==='node' && <span className="sr-only">Своя нода</span>}
                {route?.node?.country_code && <CountryFlag code={route.node.country_code}/>}
                {route?.mode==='node' ? route.node?.name || 'Недоступен' : route?.status==='direct' ? 'Напрямую' : 'Автовыбор'}<ChevronDown />
              </button>
            </div>}
            <div className="flex line"><CalendarDays />Подписка
              <span className={'right '+(remaining<=7?'warn':'')}>{remaining>0 && remaining<=7 && 'Осталось '+remaining+' дн. · '}{client.expires_at ? 'до '+new Date(client.expires_at).toLocaleDateString('ru',{dateStyle:'medium'}) : 'Бессрочно'}</span>
            </div>
            <div className="quota"><div className="flex">Трафик за месяц<span className="right"><strong>{formatTraffic(client.monthly_traffic_used)}</strong> / {client.monthly_traffic_limit ? formatTraffic(client.monthly_traffic_limit) : '∞'}</span></div>
              <div className="track"><div className={ratio>=80?'high':''} style={{width:ratio+'%'}} /></div>
              {client.cdn_quota_exhausted && <span className="warn">Лимит обхода БС исчерпан</span>}
            </div>
            <footer>
              {canIssue && <><button onClick={()=>copy(client.id)}><Copy />Ссылка</button>
              <button aria-label={'QR-код '+client.name} onClick={()=>setPanel({id:client.id,mode:'qr'})}><QrCode /></button></>}
              {isAdmin && <button onClick={()=>setPanel({id:client.id,mode:'renew'})}><CalendarPlus />Продлить</button>}
              {(isAdmin || (user.can_pause_subscriptions && client.can_pause)) && <button disabled={pauseMutation.isPending} onClick={async () => { setError(''); if (await confirm({ title: client.is_active ? 'Приостановить доступ?' : 'Возобновить доступ?', description: client.is_active ? `Доступ клиента «${client.name}» будет приостановлен. Профили и ссылки сохранятся.` : `Доступ клиента «${client.name}» будет возобновлён. Срок и лимиты подписки сохранятся.`, confirmText: client.is_active ? 'Приостановить' : 'Возобновить', tone: client.is_active ? 'warning' : 'default' })) pauseMutation.mutate(client); }} title={client.is_active ? 'Приостановить' : 'Возобновить'} aria-label={client.is_active ? 'Приостановить' : 'Возобновить'} >{client.is_active ? <Pause size={16} /> : <Play size={16} />}</button>}
            </footer>

          </article>;
        })()}
      </div>
      <div className="flex mt-4"><small>Онлайн — трафик за последние 3 минуты</small>
        <button className="right" aria-label="Обновить список" onClick={refreshClients}><RefreshCw /></button>
      </div>
      {notice && <div role="status">{notice}</div>}
    </div>
    {groupEditor && isAdmin && <GroupEditor group={groupEditor === 'new' ? null : groupEditor} onClose={() => setGroupEditor(null)} />}
    {client && panel?.mode==='edit' && isAdmin && <EditClient key={client.id} client={client} close={()=>setPanel(null)}
      saved={()=>{ setPanel(null); selectClient(client.id); setNotice('Имя клиента изменено'); void refresh(); }}/> }
    {client && panel && panel.mode!=='edit' && <Drawer title={client.name} onClose={()=>setPanel(null)}>
      {panel.mode==='renew' && isAdmin && <SubscriptionEditor client={client} refresh={refresh}/>}
      {panel.mode==='exit' && isAdmin && <ClientExitRoute clientId={client.id} clientName={client.name}/>}
      {panel.mode==='qr' && canIssue && <div className="grid justify-items-center gap-4">
        {qr.data?.subscription_url ? <><div className="bg-white p-4 rounded-xl"><QRCodeSVG value={qr.data.subscription_url} size={220}/></div>
        <button className="ui-button ui-button-secondary" onClick={()=>copy(client.id)}>Копировать ссылку</button></> : qr.isPending ? 'Загрузка…' : 'Не удалось получить ссылку'}
      </div>}
    </Drawer>}
  </div>;
};

export default ClientsTable;
