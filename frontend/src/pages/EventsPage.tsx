import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ScrollText } from 'lucide-react';
import PageLayout from '../components/ui/PageLayout';
import QueryError from '../components/ui/QueryError';
import { request } from '../utils/operations';
import { translateCategory } from '../utils/ru';

type Event = { id: number; ts: string; level: string; category: string; message: string; meta: Record<string, unknown> | null };
const initial = { level: '', category: '', since: '', until: '', client_id: '', node_id: '' };
const levels: Record<string, string> = { error: 'Ошибка', warning: 'Предупреждение', info: 'Информация' };
const results: Record<string, string> = {
  google_region_ru: 'Google определяет регион как Россию', region_blocked: 'Gemini недоступен в этом регионе',
  unknown: 'Результат неизвестен', ok: 'Всё в порядке', failed: 'Сбой', online: 'В сети', offline: 'Нет связи',
};

function EventRow({ event }: { event: Event }) {
  const { meta, level, category, ts } = event;
  const time = new Date(/[zZ]|[+-]\d{2}:?\d{2}$/.test(ts) ? ts : ts + 'Z');
  const summary = [
    typeof meta?.node_id === 'number' && `Узел №${meta.node_id}`,
    typeof meta?.client_id === 'number' && `Клиент №${meta.client_id}`,
    typeof meta?.status === 'string' && results[meta.status],
    typeof meta?.automatic === 'boolean' && (meta.automatic ? 'Автоматически' : 'Вручную'),
    typeof meta?.changed === 'boolean' && (meta.changed ? 'Изменения применены' : 'Без изменений'),
  ].filter(Boolean).join(' · ');
  const color = level === 'error' ? 'bg-red-100 text-red-900' : level === 'warning' ? 'bg-amber-100 text-amber-900' : 'bg-slate-100 text-slate-700';
  return <article className="grid gap-2 border-b border-[var(--line)] py-4 md:grid-cols-[10rem_10rem_1fr]">
    <time className="text-sm tabular-nums" dateTime={time.toISOString()}>{time.toLocaleString('ru-RU')}</time>
    <div><span className={`inline-block rounded px-2 py-1 text-xs font-medium ${color}`}>{levels[level] || level}</span></div>
    <div className="min-w-0 break-words text-sm">
      <h3 className="font-semibold"><span className="text-[var(--muted)]">{translateCategory(category)} · </span>{event.message}</h3>
      {summary && <p className="mt-1">{summary}</p>}
      {meta && Object.keys(meta).length > 0 && <details className="mt-2 text-xs">
        <summary className="cursor-pointer text-[var(--muted)]">Технические данные</summary>
        <pre className="mt-2 whitespace-pre-wrap break-all rounded border border-[var(--line)] p-3">{JSON.stringify(meta, null, 2)}</pre>
      </details>}
    </div>
  </article>;
}

export default function EventsPage({ embedded = false }: { embedded?: boolean }) {
  const [values, setValues] = useState(initial);
  const [filter, setFilter] = useState(''); const [page, setPage] = useState(0);
  const query = useQuery({ queryKey: ['event-log', filter, page], queryFn: () => request<Event[]>(`/api/v1/events?limit=51&offset=${page * 50}${filter}`) });
  function apply() { const params = new URLSearchParams(); Object.entries(values).forEach(([key, value]) => { if (value) params.set(key, key === 'since' || key === 'until' ? new Date(value).toISOString() : value); }); setFilter('&' + params); setPage(0); }
  return <PageLayout embedded={embedded} title="Журнал событий" description="История ошибок, клиентов, нод и изменений настроек; хранение до 30 дней и 5000 записей" icon={ScrollText}>
    <form onSubmit={e => { e.preventDefault(); apply(); }} className="ui-card ui-panel grid gap-3 text-sm sm:grid-cols-2 lg:grid-cols-4"><label>Уровень<select value={values.level} onChange={e => setValues({ ...values, level: e.target.value })} className="mt-1 w-full border p-2"><option value="">Все</option><option value="error">Ошибки</option><option value="warning">Предупреждения</option><option value="info">Информация</option></select></label><label>Категория<input className="mt-1 w-full border p-2" value={values.category} onChange={e => setValues({ ...values, category: e.target.value })} placeholder="warp, client, node…" /></label><button type="submit" className="ui-button ui-button-primary self-end">Применить фильтры</button>
      <button type="button" className="ui-button ui-button-secondary self-end" onClick={() => { setValues(initial); setFilter(''); setPage(0); }}>Сбросить</button>
      <details className="col-span-full" open={Boolean(values.since || values.until || values.client_id || values.node_id)}>
        <summary className="cursor-pointer">Период, клиент и узел</summary>
        <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">{(['since', 'until', 'client_id', 'node_id'] as const).map(key => <label key={key}>{({ since: 'От', until: 'До', client_id: 'ID клиента', node_id: 'ID узла' })[key]}<input type={key.includes('_id') ? 'number' : 'datetime-local'} min={key.includes('_id') ? 1 : undefined} className="mt-1 w-full border p-2" value={values[key]} onChange={e => setValues({ ...values, [key]: e.target.value })} /></label>)}</div></details></form>
    {query.error && <QueryError error={query.error} retry={() => query.refetch()} />}
    <section className="ui-card ui-panel">{query.isLoading ? <p>Загрузка…</p> : query.data?.length ? query.data.slice(0, 50).map(event => <EventRow key={event.id} event={event} />) : !query.error && <p className="text-neutral-500">По выбранным фильтрам событий нет.</p>}<div className="mt-4 flex justify-between gap-3"><button className="ui-button ui-button-secondary" disabled={!page || query.isFetching} onClick={() => setPage(page - 1)}>Назад</button><span className="text-sm">Страница {page + 1}</span><button className="ui-button ui-button-secondary" disabled={(query.data?.length ?? 0) <= 50 || query.isFetching} onClick={() => setPage(page + 1)}>Далее</button></div></section>
  </PageLayout>;
}
