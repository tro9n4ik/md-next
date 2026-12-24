import { useEffect, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { Activity, ChevronRight, ArrowRight, CircleAlert, Cpu, Cloud, Route, Stethoscope, ScrollText, Globe, Plus, RefreshCw, Server, Users } from 'lucide-react';

import TrafficHistory from '../components/TrafficHistory';
import { trafficUrl, trafficKey, type TrafficSummary } from '../utils/traffic';
import Drawer from '../components/ui/Drawer';
import DashboardBottom, { DashboardServices } from '../components/DashboardBottom';
import { apiFetch } from '../utils/api';
import { panelPolling, panelPollNotice } from '../utils/panelPolling';
import { formatBytes, formatNumber, formatSpeed, translateStatus } from '../utils/ru';

type Stats = { cpu_percent: number; memory: { used: number; total: number }; disk: { used: number; total: number }; uptime: number; net_speed: { rx_bytes_per_sec: number; tx_bytes_per_sec: number } };
type Client = { name: string; access_allowed: boolean; id: number; connection_status: string; is_active: boolean; expires_at: string | null };
type Node = { name: string; ping_ms: number | null; protocol?: string; id: number; is_enabled: boolean; is_active: boolean; status: string };
type RouteNode = { id: number; name: string; ping_ms: number; status: string };
type Route = { server: { hostname: string }; active_node: RouteNode | null; next_candidate: RouteNode | null; failover_mode: string };
type Sample = { time: number; rx: number; tx: number };
async function get<T>(url: string): Promise<T> {
  const response = await apiFetch(url);
  if (!response.ok) throw new Error('Не удалось загрузить данные');
  return response.json();
}

function TrafficChart({ samples }: { samples: Sample[] }) {
  const ceiling = Math.max(1024, ...samples.flatMap(point => [point.rx, point.tx])) * 1.15;
  const x = (index: number) => 48 + index * 702 / Math.max(1, samples.length - 1);
  const y = (value: number) => 206 - value / ceiling * 174;
  const points = (key: 'rx' | 'tx') => samples.map((point, index) => `${x(index)},${y(point[key])}`).join(' ');
  const timeLabel = (time: number) => new Date(time).toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
  return <div className="traffic-plot">
    <svg viewBox="0 0 770 240" preserveAspectRatio="none" role="img" aria-label="Входящая и исходящая скорость сети за время открытия страницы">
      <defs><linearGradient id="traffic-rx" x1="0" y1="0" x2="0" y2="1"><stop stopColor="#07966c" stopOpacity=".19" /><stop offset="1" stopColor="#07966c" stopOpacity=".01" /></linearGradient></defs>
      {[0, 1, 2, 3, 4].map(tick => <g key={tick}><line x1="48" x2="750" y1={32 + tick * 43.5} y2={32 + tick * 43.5} className="chart-grid" /><text x="38" y={36 + tick * 43.5} textAnchor="end">{formatNumber(ceiling * (4 - tick) / 4 / 1024, 0)}</text></g>)}
      <text x="48" y="17">КБ/с</text>
      {samples.length > 1 && <><polygon points={`${x(0)},206 ${points('rx')} ${x(samples.length - 1)},206`} fill="url(#traffic-rx)" /><polyline points={points('rx')} fill="none" stroke="#07966c" strokeWidth="2.4" strokeLinejoin="round" /><polyline points={points('tx')} fill="none" stroke="#508be8" strokeWidth="2" strokeLinejoin="round" /></>}
      {samples.length > 1 && [0, Math.floor((samples.length - 1) / 2), samples.length - 1].map((index, i) => <text key={i} x={x(index)} y="231" textAnchor={i === 0 ? 'start' : i === 2 ? 'end' : 'middle'}>{timeLabel(samples[index].time)}</text>)}
    </svg>
    {samples.length < 2 && <div className="chart-placeholder">Собираем данные о скорости…<span>График появится после следующего измерения</span></div>}
  </div>;
}

export default function DashboardPage() {

  const queryClient = useQueryClient();
  const stats = useQuery({ queryKey: ['systemStats'], queryFn: () => get<Stats>('/api/v1/system/stats'), refetchInterval: 5000 });
  const traffic = useQuery({ queryKey: trafficKey, queryFn: () => get<TrafficSummary>(trafficUrl), refetchInterval: 30000 });
  const daily = traffic.data?.clients;
  const clients = useQuery({ queryKey: ['clients'], queryFn: () => get<Client[]>('/api/v1/clients'), refetchInterval: 15000 });
  const nodes = useQuery({ queryKey: ['nodes'], ...panelPolling<Node[]>('/api/v1/nodes') });
  const route = useQuery({ queryKey: ['clusterRoute'], ...panelPolling<Route>('/api/v1/cluster/route') });
  const nodesNotice = panelPollNotice(nodes);
  const routeNotice = panelPollNotice(route);
  const [samples, setSamples] = useState<Sample[]>([]);
  useEffect(() => queryClient.getQueryCache().subscribe(event => {
    if (event.query.queryKey[0] !== 'systemStats' || event.type !== 'updated' || event.action.type !== 'success') return;
    const data = event.query.state.data as Stats;
    const point = { time: event.query.state.dataUpdatedAt, rx: data.net_speed.rx_bytes_per_sec, tx: data.net_speed.tx_bytes_per_sec };
    setSamples(previous => previous.at(-1)?.time === point.time ? previous : [...previous, point].filter(sample => sample.time >= point.time - 600000).slice(-120));
  }), [queryClient]);
  const queries = [stats, traffic, clients, nodes, route];
  const refreshing = queries.some(query => query.isFetching);
  const expiring = (clients.data ?? []).filter(client => client.expires_at &&
    Date.parse(client.expires_at) > clients.dataUpdatedAt &&
    Date.parse(client.expires_at) <= clients.dataUpdatedAt + 7 * 86400000)
    .sort((a,b) => Date.parse(a.expires_at!) - Date.parse(b.expires_at!));
  const available = nodes.data?.filter(node => node.is_enabled && node.is_active && node.status === 'healthy').length;
  const offline = nodes.data?.filter(node => node.is_enabled && node.is_active && node.status !== "healthy") ?? [];
  const [resources, setResources] = useState(false);
  const current = route.data?.active_node;
  return <div className="page-layout dashboard-page">
    <header className="dashboard-heading"><div><h1>Обзор сети</h1></div><div className="page-actions"><Link to="/clients?create=1" className="ui-button ui-button-primary"><Plus size={18} />Добавить клиента</Link></div></header>
    <div className="dashboard-metrics">
      <Link to="/clients?status=online" className="overview-metric"><span className="metric-icon"><Users size={21} /></span><div><h2>Клиенты онлайн</h2><strong>{clients.data ? `${clients.data.filter(c=>c.is_active && c.access_allowed && c.connection_status==='online').length} из ${clients.data.length}` : '—'}</strong></div><ChevronRight size={16} /></Link>
      <Link to="/traffic" className="overview-metric"><span className="metric-icon"><Activity size={21} /></span>
        <div><h2>Трафик сегодня</h2><strong>{daily?.history_since && daily.has_today !== false ? formatBytes(daily.today.total) : '—'}</strong>
          {daily?.partial_today && daily.history_since && <p>С {new Date(daily.history_since).toLocaleTimeString('ru')}</p>}
        </div><ChevronRight size={16} />
      </Link>
      <Link to="/nodes" className="overview-metric"><span className="metric-icon"><Server size={21} /></span>
        <div><h2>Узлы доступны</h2><strong>{nodes.data ? `${available} из ${nodes.data.length}` : '—'}</strong>{nodesNotice && <p>{nodesNotice}</p>}</div><ChevronRight size={16} />
      </Link>
      <button type="button" className="overview-metric" aria-haspopup="dialog" onClick={()=>setResources(true)}>
        <span className="metric-icon"><Cpu size={21} /></span><div><h2>Нагрузка CPU</h2><strong>{stats.data ? `${formatNumber(stats.data.cpu_percent, 1)} %` : '—'}</strong></div><ChevronRight size={16} />
      </button>
    </div>
    {[stats, traffic, clients].some(query => query.isError) && <div role="alert" className="dashboard-notice"><CircleAlert size={18} /><span>Часть данных недоступна. Попробуйте обновить страницу кнопкой «Обновить».{<button className="ui-button ui-button-secondary" disabled={refreshing} onClick={() => { void Promise.all([...queries.map(query => query.refetch()), queryClient.refetchQueries({ queryKey: ['systemHealth'] }), queryClient.refetchQueries({ queryKey: ['events'] })]); }}><RefreshCw size={16} className={refreshing ? 'animate-spin' : ''} />Обновить</button>}</span></div>}
    {routeNotice && <div role="status" className="dashboard-notice"><CircleAlert size={18} /><span>Маршрут. {routeNotice}</span></div>}
    <div className="dashboard-middle">
      <TrafficHistory compact />
      <section className="ui-card ui-panel flow-attention">
        <div className="dashboard-card-heading"><h2>Требуют внимания</h2><Link to="/clients?status=expiring">Подписки ({clients.data ? expiring.length : '—'})</Link></div>
        {offline.length > 0 && <Link className="flow-incident" to="/nodes"><CircleAlert size={18}/><span>
          <b>{offline[0].name} · {translateStatus(offline[0].status)}</b>
          {offline.length>1 ? 'Ещё узлов для проверки: '+(offline.length-1) : 'Проверить состояние узла'}
        </span><ChevronRight size={16}/></Link>}
        <p>Подписки истекают в течение 7 дней</p>
        {!clients.data ? <p>{clients.isError ? 'Клиенты недоступны' : 'Загрузка…'}</p> :
          !expiring.length && <p>Ближайших продлений нет</p>}
        {expiring.slice(0,3).map(c => <Link className="flow-item" key={c.id} to={'/clients?status=expiring&selected='+c.id}>
          <b>{c.name}</b><span className="deadline">{Math.ceil((Date.parse(c.expires_at!) - clients.dataUpdatedAt)/86400000)} дн.</span>
        </Link>)}
        <Link className="ui-button ui-button-secondary" to="/clients?status=disabled">На паузе · {clients.data?.filter(c=>!c.is_active).length ?? '—'} <ArrowRight size={16}/></Link>
      </section>
      <section className="ui-card ui-panel flow-nodes">
        <div className="dashboard-card-heading"><h2>Состояние узлов</h2><Link to="/nodes">Все узлы →</Link></div>
        {!nodes.data?.length && <p>{nodes.data ? 'Нет узлов' : nodesNotice || 'Загрузка…'}</p>}
        {!!nodes.data?.length && <div className="flow-node-labels"><span>Узел</span><span>Протокол</span><span>Задержка</span><span>Статус</span></div>}
        {nodes.data?.map(node => <Link key={node.id} to="/nodes" className="flow-item">
          <b>{node.name}</b><span>{node.protocol?.toUpperCase()}</span>
          <span>{node.ping_ms && node.ping_ms > 0 ? formatNumber(node.ping_ms)+' мс' : '—'}</span>
          <span>{!node.is_enabled || !node.is_active ? 'Отключён' : node.status !== 'healthy' ? translateStatus(node.status) : current?.id === node.id ? 'Активный' : 'Резерв'}</span>
        </Link>)}
      </section>
      <section className="ui-card route-card"><div className="dashboard-card-heading"><h2>Активный маршрут</h2>{route.data && <i className={current && current.status !== "healthy" ? "status-dot status-warning" : "status-dot"} />}</div>{route.data ? <><div className="route-flow"><div className="route-stop"><span className="route-symbol"><Users size={21} /></span><div><b>Клиенты</b><span>VPN-подключения</span></div></div><div className="route-connector" /><div className="route-stop"><span className="route-symbol"><Server size={21} /></span><div><b>Основной сервер</b><span>{route.data.server.hostname}</span></div></div><div className="route-connector" /><div className="route-stop"><span className="route-symbol route-symbol-active"><Globe size={22} /></span><div><b>{current?.name || 'Прямой выход'}</b><span>{current ? [current.ping_ms > 0 && `${formatNumber(current.ping_ms)} мс`, nodes.data?.find(node=>node.id === current.id)?.protocol?.toUpperCase(), current.status !== 'healthy' && translateStatus(current.status)].filter(Boolean).join(' · ') || translateStatus(current.status) : 'Через основной сервер'}</span></div></div></div></> : <p className="dashboard-empty">{routeNotice ? 'Нет данных о маршруте' : 'Загрузка маршрута…'}</p>}<Link className="ui-button ui-button-secondary" to="/nodes">Управление узлами <ArrowRight size={16} /></Link></section>
    </div>
    <DashboardBottom />
    {resources && <Drawer title="Сеть и ресурсы сервера" onClose={()=>setResources(false)}>
      <button className="ui-button ui-button-secondary" disabled={refreshing} onClick={() => { void Promise.all([...queries.map(query => query.refetch()), queryClient.refetchQueries({ queryKey: ['systemHealth'] }), queryClient.refetchQueries({ queryKey: ['events'] })]); }}><RefreshCw size={16} className={refreshing ? 'animate-spin' : ''} />Обновить</button>
      {stats.data && <p>Память {formatBytes(stats.data.memory.used)} / {formatBytes(stats.data.memory.total)}</p>}
      {route.data && <div className="route-backup"><Server size={16} /><span>{route.data.next_candidate ? `Резерв: ${route.data.next_candidate.name} · ${formatNumber(route.data.next_candidate.ping_ms)} мс` : 'Резервный узел недоступен'}<small>{route.data.failover_mode === 'auto' ? 'Автоматическое переключение' : 'Ручное переключение'}</small></span></div>}
      <DashboardServices />
      <section className="ui-card traffic-card"><div className="dashboard-card-heading"><div><h2>Сеть сервера</h2><p>Скорость сети · последние 10 минут с открытия страницы</p></div><span className="live-label"><i className="status-dot" />В реальном времени</span></div><TrafficChart samples={samples} /><div className="chart-legend"><span><i style={{ background: '#07966c' }} />Входящий <b>{stats.data ? formatSpeed(stats.data.net_speed.rx_bytes_per_sec) : '—'}</b></span><span><i style={{ background: '#508be8' }} />Исходящий <b>{stats.data ? formatSpeed(stats.data.net_speed.tx_bytes_per_sec) : '—'}</b></span></div><div className="server-details traffic-period-details"><span>Клиенты сегодня <b>{daily?.history_since && daily.has_today !== false ? formatBytes(daily.today.total) : '—'}</b>{traffic.data?.clients.partial_today && <small> · с начала учёта</small>}</span><span>Часовой пояс <b>{traffic.data?.timezone || '—'}</b></span></div><div className="server-details"><span>Диск <b>{stats.data ? `${formatBytes(stats.data.disk.used)} / ${formatBytes(stats.data.disk.total)}` : '—'}</b></span><span>Время работы <b>{stats.data ? `${Math.floor(stats.data.uptime / 86400)} д ${Math.floor(stats.data.uptime % 86400 / 3600)} ч` : '—'}</b></span></div></section>

    <nav className="overview-shortcuts" aria-label="Быстрые действия">
      <Link to="/routing"><Route size={18} />Маршрутизация</Link>
      <Link to="/warp"><Cloud size={18} />WARP</Link>
      <Link to="/settings/diagnostics"><Stethoscope size={18} />Диагностика</Link>
      <Link to="/settings/events"><ScrollText size={18} />Журнал событий</Link>
    </nav>

    <footer className="dashboard-footer"><RefreshCw size={12} />{stats.dataUpdatedAt ? `Данные сервера обновлены в ${new Date(stats.dataUpdatedAt).toLocaleTimeString('ru-RU')}` : 'Ожидание данных сервера'} · автообновление каждые 5 секунд</footer>
    </Drawer>}
  </div>;
}
