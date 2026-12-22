import { useConfirm } from '../contexts/ConfirmationContext';
import React, { useEffect, useState } from 'react';
import { flushSync } from 'react-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate, useSearchParams, useLocation } from 'react-router-dom';
import { QRCodeSVG } from "qrcode.react";
import { Copy, QrCode, Plus, Search, Trash2, Pause, Play, KeyRound, Users, Folder, FolderPlus, SlidersHorizontal, ArrowRight, RefreshCw, Network, ArrowDownWideNarrow } from 'lucide-react';
import { useCurrentUser } from '../contexts/AuthContext';
import { apiFetch } from '../utils/api';
import { formatBytes, translateProfile } from '../utils/ru';
import SubscriptionFields from './SubscriptionFields';

import { GroupEditor } from './ClientGroups';
import { groupRequest } from '../utils/clientGroups';
import type { ClientGroup, GroupSummary } from './ClientGroups';
import { clientStatus, formatSubscriptionDate, subscriptionPayload } from '../utils/subscriptions';
import { lastOnlineLabel } from '../utils/clientPresence';
import { ExitNodeSelect, ExitRouteBadge } from './ClientExitRoute';
import { useExitOptions } from '../utils/clientExit';
import type { ExitRoute } from '../utils/clientExit';
import type { ClientLimits, SubscriptionValues } from '../utils/subscriptions';

type Profile = { id: number; kind: string; is_enabled: boolean };
type Client = ClientLimits & {
  id: number; name: string; phone?: string; email?: string; is_active: boolean;
  traffic_total: number; traffic_limit: number; traffic_up: number; traffic_down: number; profiles: Profile[];
  network?: {city?: string; provider?: string; at:number} | null;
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
      const query = new URLSearchParams({ q, status, sort, order });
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
  const setSort = (field: SortField) => {
    const nextOrder = sort === field && order === 'asc' ? 'desc' : 'asc';
    const next = new URLSearchParams(params); next.set('sort', field); next.set('order', nextOrder); setParams(next);
  };
  const sortButton = (label: string, field: SortField) => <button aria-pressed={sort === field} onClick={() => setSort(field)}>{label}{sort === field ? (order === 'asc' ? ' ↑' : ' ↓') : ''}</button>;
  const selectedGroup = groups.data?.groups.find(item => String(item.id) === groupFilter);
  const rows = clientsQuery.data || [];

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

  return <div className="clients-workspace">
    <header className="dashboard-heading"><div><div className="dashboard-eyebrow">ЛЮДИ И ПОДКЛЮЧЕНИЯ</div><h1>Клиенты</h1><p>{description}</p></div><div className="page-actions">
      {isAdmin && <button className="ui-button ui-button-secondary" onClick={() => setGroupEditor('new')}><FolderPlus size={17} />Новая группа</button>}
      {canIssue && <button onClick={() => { setError(''); setNewGroupId(null); setCreateOpen(true); }} className="ui-button ui-button-primary"><Plus size={17} />Добавить клиента</button>}
    </div></header>

    <nav className="client-groups" aria-label="Группы клиентов">
      <button className={`client-group-card ${!groupFilter ? 'selected' : ''}`} aria-pressed={!groupFilter} onClick={() => setFilter('group', '')}><span className="client-group-icon"><Users size={19} /></span><span>Все клиенты<b>{groups.data?.total ?? '—'}</b></span></button>
      {groups.data?.groups.map(group => <div key={group.id} className={`client-group-card group-${group.color} ${groupFilter === String(group.id) ? 'selected' : ''}`}>
        <button className="client-group-select" aria-pressed={groupFilter === String(group.id)} onClick={() => setFilter('group', String(group.id))}><span className="client-group-icon"><Folder size={19} /></span><span>{group.name}<b>{group.count}</b></span></button>
        {isAdmin && <button className="client-group-edit" title={`Настроить группу ${group.name}`} aria-label={`Настроить группу ${group.name}`} onClick={() => setGroupEditor(group)}><SlidersHorizontal size={15} /></button>}
      </div>)}
      <button className={`client-group-card group-slate ${groupFilter === '0' ? 'selected' : ''}`} aria-pressed={groupFilter === '0'} onClick={() => setFilter('group', '0')}><span className="client-group-icon"><Folder size={19} /></span><span>Без группы<b>{groups.data?.ungrouped_count ?? '—'}</b></span></button>
    </nav>
    {groups.isError && <div role="alert" className="client-form-error">Не удалось загрузить группы. <button onClick={() => groups.refetch()}>Повторить</button></div>}
    {groupEditor && isAdmin && <GroupEditor group={groupEditor === 'new' ? null : groupEditor} onClose={() => setGroupEditor(null)} />}



    <section className="ui-card client-list-card">
      <div className="client-list-heading"><div><h2>{selectedGroup?.name || (groupFilter === '0' ? 'Без группы' : groupFilter ? 'Группа' : 'Все клиенты')}<span>{clientsQuery.data ? rows.length : '…'}</span></h2><p>Управляйте подписками и доступом в одном месте</p></div><button className="client-refresh" title="Обновить список" aria-label="Обновить список" disabled={clientsQuery.isFetching} onClick={() => { void clientsQuery.refetch(); void groups.refetch(); }}><RefreshCw size={17} className={clientsQuery.isFetching ? 'animate-spin' : ''} /></button></div>
      <div className="client-toolbar">
        <div className="client-status-tabs" aria-label="Фильтр по доступу">
          {([['all', 'Все'], ['active', 'Доступ разрешён'], ['disabled', 'Доступ закрыт']] as const).map(([value, label]) => <button key={value} aria-pressed={status === value} onClick={() => setFilter('status', value)} className={status === value ? 'selected' : ''}>{label}</button>)}
        </div>
        {isAdmin && exits.data && <label className="client-exit-filter"><Network size={15} /><select aria-label="Фильтр по выходу" value={exitFilter} onChange={event => setFilter('exit', event.target.value)}><option value="">Все выходы</option><option value="0">Общий маршрут</option>{exits.data.nodes.map(node => <option key={node.id} value={node.id}>{node.name} · закреплено: {node.assigned_clients ?? 0}</option>)}</select></label>}
        <button type="button" className="ui-button ui-button-secondary" aria-pressed={sort === 'online'} onClick={() => {
          const next = new URLSearchParams(params);
          next.set('sort', sort === 'online' ? 'created' : 'online');
          next.set('order', 'desc');
          setParams(next);
        }}><ArrowDownWideNarrow size={17} />Сначала онлайн</button>
        <label className="client-search"><Search size={17} /><input aria-label="Поиск клиентов" value={search} onChange={event => setSearch(event.target.value)} placeholder={isAdmin ? "Имя, контакты, город, оператор" : "Имя, телефон или почта"} /></label>
      </div>
      {error && !createOpen && <div role="alert" className="client-form-error mx-5 my-3">{error}</div>}
      {clientsQuery.isError && <div role="alert" className="client-form-error mx-5 my-3">Не удалось загрузить клиентов. <button onClick={() => clientsQuery.refetch()}>Повторить</button></div>}
      <div className="client-card-sort" role="group" aria-label="Сортировка клиентов">
        <span>Сортировка</span>
        {sortButton('Имя', 'name')}{sortButton('Активность', 'status')}
        {sortButton('Трафик', 'traffic')}{sortButton('Протоколы', 'protocol')}
      </div>
      {qr && canIssue && <dialog className="subscription-preview" ref={el => { if (el && !el.open) el.showModal(); }} onClose={() => setQr(null)} aria-label="QR-код подписки">
        <h3>{qr.name}</h3>
        <QRCodeSVG value={qr.url} size={220} includeMargin />
        <form method="dialog"><button className="ui-button ui-button-secondary">Закрыть</button></form>
      </dialog>}
      <div className="client-cards">
        {rows.map(client => <article key={client.id} className="client-card" aria-label={client.name}>
          <div data-label="Клиент"><div className="client-identity"><span className={`client-avatar group-${client.group?.color || 'slate'}`}>{client.name.charAt(0).toUpperCase()}</span><div><b>{client.name}</b><span className="client-contact">{client.email || client.phone || `ID ${client.id}`}</span></div></div>
            <div className={`client-group-badge group-${client.group?.color || 'slate'}`}><i />{(isAdmin || (canIssue && client.can_change_group)) ? <select aria-label={`Группа клиента ${client.name}`} value={client.group_id ?? ''} disabled={assignGroup.isPending || groups.isError || groups.isLoading} onChange={event => { setError(''); assignGroup.mutate({ id: client.id, groupId: event.target.value }); }}><option value="">Без группы</option>{groups.data?.groups.map(group => <option key={group.id} value={group.id}>{group.name}</option>)}</select> : <span>{client.group?.name || 'Без группы'}</span>}</div>
            {isAdmin && <div className="client-route-cell"><button type="button" aria-label={`Изменить выход клиента ${client.name}`} onClick={() => navigate(`/clients/${client.id}/access`)}><ExitRouteBadge route={client.exit_route} /></button></div>}
          </div>
          <div data-label="Активность и доступ"><span className={`client-presence ${client.connection_status === 'online' ? 'is-online' : ''}`}><i />{client.connection_status === 'online' ? 'Онлайн' : client.connection_status === 'unknown' ? 'Нет данных' : client.last_seen_at ? 'Был онлайн' : 'Офлайн'}</span>
            <p className="client-last-seen">{client.last_seen_at ? <time dateTime={client.last_seen_at}>{lastOnlineLabel(client.last_seen_at)}</time> : 'Активность ещё не зафиксирована'}</p>
            {client.network && (client.network.city || client.network.provider) && <p className="client-last-seen">
              VPN · {[client.network.city,client.network.provider].filter(Boolean).join(' · ')} · {new Date(client.network.at*1000).toLocaleString('ru')}
            </p>}
            <span className={`client-access ${!client.is_active || !client.access_allowed ? 'is-blocked' : ''}`}>{!client.is_active ? 'Приостановлен' : client.access_allowed ? 'Доступ разрешён' : clientStatus(client.blocked_reason)}</span>
            <p className="client-expiry">{client.expires_at ? 'До ' : ''}{formatSubscriptionDate(client.expires_at)}</p>
          </div>
          <div data-label="Трафик"><div className="client-traffic-value"><b>{formatTraffic(client.monthly_traffic_used)}</b><span> / {client.monthly_traffic_limit > 0 ? formatTraffic(client.monthly_traffic_limit) : '∞'}</span></div>
            {client.monthly_traffic_limit > 0 && <progress className="client-quota" aria-label={`Использованный месячный трафик ${client.name}`} max={client.monthly_traffic_limit} value={Math.min(client.monthly_traffic_used, client.monthly_traffic_limit)} />}
            <p className="client-traffic-detail">Обход БС: {formatTraffic(client.cdn_monthly_traffic_used)} / {client.cdn_monthly_traffic_limit > 0 ? formatTraffic(client.cdn_monthly_traffic_limit) : '∞'}{client.cdn_quota_exhausted && <span className="text-amber-700"> · лимит исчерпан</span>}</p>
            <p className="client-traffic-detail">Всего: {formatTraffic(client.traffic_total)}</p><p className="client-traffic-detail">Обновление: {formatSubscriptionDate(client.traffic_period_end)}</p>
          </div>
          <div data-label="Протоколы"><div className="client-protocols">{client.profiles.filter(profile => profile.is_enabled).map(profile => {
            const isActive = client.connection_status === 'online' && client.connected_protocols?.includes(profile.kind);
            return <span key={profile.id} className={isActive ? 'is-active' : undefined} title={isActive ? 'Была передача трафика за последние 3 минуты' : undefined}>
              {isActive && <i aria-hidden="true" />}{translateProfile(profile.kind)}
              {isActive && <span className="sr-only"> — была передача трафика за последние 3 минуты</span>}
            </span>;
          })}</div></div>
          <div data-label="Действия"><div className="client-row-actions">
            {canIssue && <>
              <button className="ui-button ui-button-secondary" disabled={delivery.isPending} title="Копировать ссылку" aria-label={`Копировать ссылку для ${client.name}`} onClick={() => delivery.mutate({id: client.id, name: client.name, copy: true})}><Copy size={16} /></button>
              <button className="ui-button ui-button-secondary" disabled={delivery.isPending} title="QR-код подписки" aria-label={`QR-код для ${client.name}`} onClick={() => delivery.mutate({id: client.id, name: client.name, copy: false})}><QrCode size={16} /></button>
            </>}
            {canIssue && <button onClick={() => navigate(`/clients/${client.id}/access`)} title={isAdmin ? 'Настроить доступ' : 'Выдать подключение'} aria-label={isAdmin ? 'Настроить доступ' : 'Выдать подключение'} className="ui-button ui-button-secondary"><KeyRound size={16} /></button>}
            {(isAdmin || (user.can_pause_subscriptions && client.can_pause)) && <button disabled={pauseMutation.isPending} onClick={async () => { setError(''); if (await confirm({ title: client.is_active ? 'Приостановить доступ?' : 'Возобновить доступ?', description: client.is_active ? `Доступ клиента «${client.name}» будет приостановлен. Профили и ссылки сохранятся.` : `Доступ клиента «${client.name}» будет возобновлён. Срок и лимиты подписки сохранятся.`, confirmText: client.is_active ? 'Приостановить' : 'Возобновить', tone: client.is_active ? 'warning' : 'default' })) pauseMutation.mutate(client); }} title={client.is_active ? 'Приостановить' : 'Возобновить'} aria-label={client.is_active ? 'Приостановить' : 'Возобновить'} className="ui-button ui-button-secondary">{client.is_active ? <Pause size={16} /> : <Play size={16} />}</button>}
            {(isAdmin || (user.can_delete_subscriptions && client.can_delete)) && <button disabled={deleteMutation.isPending} title="Удалить клиента" aria-label={`Удалить клиента ${client.name}`} onClick={async () => { if (await confirm({ title: 'Удалить клиента?', description: `Клиент «${client.name}» и его профили будут удалены. Это действие нельзя отменить.`, confirmText: 'Удалить клиента', tone: 'danger' })) deleteMutation.mutate(client.id); }} className="ui-button client-delete-action"><Trash2 size={16} /></button>}
          </div>
          {delivery.variables?.id === client.id && <small role="status">{delivery.isError ? 'Не удалось получить или скопировать ссылку. Откройте настройки доступа.' : delivery.isSuccess && delivery.variables.copy ? 'Ссылка скопирована' : ''}</small>}
          </div>
        </article>)}
        {clientsQuery.isLoading && <div className="client-list-empty">Загрузка клиентов…</div>}
        {!clientsQuery.isLoading && !clientsQuery.isError && !rows.length && <div className="client-list-empty"><Users size={30} /><b>Клиенты не найдены</b><span>{q || status !== 'all' ? 'Попробуйте изменить поиск или фильтр.' : groupFilter ? 'Добавьте клиента в эту группу или выберите другую.' : 'Создайте первую подписку, чтобы начать работу.'}</span></div>}
      </div>
      <footer className="client-list-footer"><span>Онлайн — трафик за последние 3 минуты. Проверка раз в минуту.</span><span>Время активности — по часовому поясу устройства</span></footer>
    </section>
  </div>;
};

export default ClientsTable;
