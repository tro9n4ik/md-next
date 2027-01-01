import { eventTime } from '../utils/ru';
import { useSearchParams } from 'react-router-dom';
import PanelEditor from '../components/ui/PanelEditor';
import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ScrollText, ChevronDown, Search } from 'lucide-react';
import PageLayout from '../components/ui/PageLayout';
import QueryError from '../components/ui/QueryError';
import { request } from '../utils/operations';
import { translateCategory } from '../utils/ru';

type Event = { id: number; ts: string; level: string; category: string; message: string; meta: Record<string, unknown> | null };
const initial = { level: '', category: '', since: '', until: '', client_id: '', node_id: '' };
const levels: Record<string, string> = { error: 'Ошибка', warning: 'Предупреждение', info: 'Информация' };
const results: Record<string, string> = {
  warp_off: 'Проверка показала, что WARP выключен', warp_timeout: 'Истекло время проверки WARP',
  warp_probe_failed: 'Не удалось получить результат проверки WARP', warp_rotate_failed: 'Ошибка при переподключении WARP',
  google_region_ru: 'Google определяет регион как Россию', region_blocked: 'Gemini недоступен в этом регионе',
  unknown: 'Результат неизвестен', ok: 'Всё в порядке', failed: 'Сбой', online: 'В сети', offline: 'Нет связи',
};

function EventRow({ event }: { event: Event }) {
  const { meta, level, category, ts } = event;
  const time = eventTime(ts);
  const summary = [
    typeof meta?.node_id === 'number' && `Узел №${meta.node_id}`,
    typeof meta?.client_id === 'number' && `Клиент №${meta.client_id}`,
    typeof meta?.status === 'string' && results[meta.status],
    typeof meta?.automatic === 'boolean' && (meta.automatic ? 'Автоматически' : 'Вручную'),
    typeof meta?.changed === 'boolean' && (meta.changed ? 'Изменения применены' : 'Без изменений'),
  ].filter(Boolean).join(' · ');
  const color = level === 'error' ? 'journal-error' : level === 'warning' ? 'journal-warning' : 'journal-info';
  return <details className="overview-event">
    <summary>
      <time dateTime={time.toISOString()}>{time.toLocaleTimeString('ru',{hour:'2-digit',minute:'2-digit'})}</time>
      <i className={'event-'+level} aria-label={levels[level] || level}/>
      <b>{event.message}</b><span>{translateCategory(category)}</span><ChevronDown size={16}/>
    </summary>
    <div className="event-content">
      <span className={color}>{levels[level] || level}</span> · {time.toLocaleString('ru-RU')}
      {summary && <p className="mt-1">{summary}</p>}
      {meta && Object.keys(meta).length > 0 && <details className="mt-2 text-xs">
        <summary className="cursor-pointer text-[var(--muted)]">Технические данные</summary>
        <pre className="mt-2 whitespace-pre-wrap break-all rounded border border-[var(--line)] p-3">{JSON.stringify(meta, null, 2)}</pre>
      </details>}
    </div>
  </details>;
}

export default function EventsPage({ embedded = false }: { embedded?: boolean }) {
  const [params]=useSearchParams();
  const nodeId=params.get("node_id") || "";
  const [term,setTerm]=useState('');
  const [category,setCategory]=useState('');
  const [values, setValues] = useState({...initial,node_id:nodeId});
  const [filter, setFilter] = useState(nodeId?'&node_id='+encodeURIComponent(nodeId):''); const [page, setPage] = useState(0);
  const query = useQuery({ queryKey: ['event-log', filter, page], queryFn: () => request<Event[]>(`/api/v1/events?limit=51&offset=${page * 50}${filter}`) });
  function apply(next=values) { const params = new URLSearchParams(); Object.entries(next).forEach(([key, value]) => { if (value) params.set(key, key === 'since' || key === 'until' ? new Date(value).toISOString() : value); }); setFilter('&' + params); setPage(0); }
  const visible=query.data?.slice(0,50).filter(e=>[e.message,translateCategory(e.category),levels[e.level]].join(' ').toLowerCase().includes(term.trim().toLowerCase()));
  return <PageLayout embedded={embedded} title="Журнал событий" description="История ошибок, клиентов, нод и изменений настроек; хранение до 30 дней и 5000 записей" icon={ScrollText}>
    {values.node_id && <button className="ui-button ui-button-secondary self-start" onClick={()=>{const next={...values,node_id:''};setValues(next);apply(next)}}>Узел № {values.node_id} · Сбросить</button>}
    <div className="board-filters"><label><Search size={16}/><input aria-label="Поиск на странице журнала" placeholder="Поиск по разделу" type="search" value={term} onChange={e=>setTerm(e.target.value)}/></label>
      <div>{Object.entries({'':'Все',node:'Узлы',warp:'WARP',client:'Клиенты',dns:'DNS',system:'Система'}).map(([key,title])=>
        <button key={key} aria-pressed={category===key} onClick={()=>{const next={...values,category:key};setValues(next);setCategory(key);apply(next)}}>{title}</button>)}</div>
    </div>
    {query.error && <QueryError error={query.error} retry={() => query.refetch()} />}
    <section className="ui-card ui-panel journal"><h2 className="ui-card-title">События</h2>{query.isLoading ? <p>Загрузка…</p> : visible?.length ? visible.map(event => <EventRow key={event.id} event={event} />) : !query.error && <p className="text-neutral-500">По выбранным фильтрам событий нет.</p>}{(page>0 || (query.data?.length??0)>50) && <div className="col-span-full flex flex-wrap justify-between gap-3"><button className="ui-button ui-button-secondary" disabled={!page || query.isFetching} onClick={() => setPage(page - 1)}>Назад</button><span className="text-sm">Страница {page + 1}</span><button className="ui-button ui-button-secondary" disabled={(query.data?.length ?? 0) <= 50 || query.isFetching} onClick={() => setPage(page + 1)}>Далее</button></div>}</section>
    <div className="panel-grid"><PanelEditor icon={<ScrollText/>} title="Журнал" subtitle="Журнал событий"
      facts={[['Хранение','До 30 дней'],['Записей','До 5000']]}>
    <form onSubmit={e => { e.preventDefault(); apply(); setCategory(values.category); }} className="ui-card ui-panel grid gap-3 text-sm sm:grid-cols-2 lg:grid-cols-4"><label>Уровень<select value={values.level} onChange={e => setValues({ ...values, level: e.target.value })} className="mt-1 w-full border p-2"><option value="">Все</option><option value="error">Ошибки</option><option value="warning">Предупреждения</option><option value="info">Информация</option></select></label><label>Категория<input className="mt-1 w-full border p-2" value={values.category} onChange={e => setValues({ ...values, category: e.target.value })} placeholder="warp, client, node…" /></label><button type="submit" className="ui-button ui-button-primary self-end">Применить фильтры</button>
      <button type="button" className="ui-button ui-button-secondary self-end" onClick={() => { setValues(initial); setTerm(''); setCategory(''); setFilter(''); setPage(0); }}>Сбросить</button>
      <details className="col-span-full" open={Boolean(values.since || values.until || values.client_id || values.node_id)}>
        <summary className="cursor-pointer">Период, клиент и узел</summary>
        <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">{(['since', 'until', 'client_id', 'node_id'] as const).map(key => <label key={key}>{({ since: 'От', until: 'До', client_id: 'ID клиента', node_id: 'ID узла' })[key]}<input type={key.includes('_id') ? 'number' : 'datetime-local'} min={key.includes('_id') ? 1 : undefined} className="mt-1 w-full border p-2" value={values[key]} onChange={e => setValues({ ...values, [key]: e.target.value })} /></label>)}</div></details></form>
    </PanelEditor></div>
  </PageLayout>;
}
