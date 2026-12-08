import { useMemo, useState } from 'react';
import { ChevronLeft, ChevronRight, Search } from 'lucide-react';
import Switch from './ui/Switch';

type Client = { id: number; name: string; eligible: boolean };
type Props = { clients: Client[]; selected: number[]; onToggle: (id: number, checked: boolean) => void; disabled?: boolean; pageSize?: number; draft?: boolean };

export default function PrivateClientAccessList({ clients, selected, onToggle, disabled = false, pageSize = 10, draft = false }: Props) {
  const [search, setSearch] = useState('');
  const [filter, setFilter] = useState<'all' | 'selected' | 'other'>('all');
  const [page, setPage] = useState(1);
  const ids = useMemo(() => new Set(selected), [selected]);
  const selectedCount = clients.filter(c => ids.has(c.id)).length;
  const filtered = useMemo(() => {
    const term = search.trim().toLocaleLowerCase('ru');
    return clients.filter(c => (filter === 'all' || (filter === 'selected' ? ids.has(c.id) : !ids.has(c.id))) && (!term || c.name.toLocaleLowerCase('ru').includes(term) || String(c.id) === term));
  }, [clients, ids, search, filter]);
  const pages = Math.max(1, Math.ceil(filtered.length / pageSize));
  const current = Math.min(page, pages);
  const start = (current - 1) * pageSize;
  const rows = filtered.slice(start, start + pageSize);
  return <div className="private-client-list">
    <div className="private-client-toolbar"><label className="private-client-search"><Search size={16} aria-hidden="true" /><input aria-label="Найти клиента" placeholder="Имя или номер клиента" value={search} onChange={e => { setSearch(e.target.value); setPage(1); }} /></label><span className="private-client-total">{draft ? 'Выбрано' : 'С доступом'}: {selectedCount}</span></div>
    <div className="private-client-filters" aria-label="Фильтр клиентов">{([
      ['all', 'Все', clients.length], ['selected', draft ? 'Выбрано' : 'С доступом', selectedCount], ['other', draft ? 'Остальные' : 'Без доступа', clients.length - selectedCount],
    ] as const).map(([key, title, count]) => <button key={key} type="button" aria-pressed={filter === key} onClick={() => { setFilter(key); setPage(1); }}>{title}<span>{count}</span></button>)}</div>
    <div className="private-client-rows">{rows.map(c => {
      const checked = ids.has(c.id);
      return <div className="private-client-row" key={c.id}><div className="private-client-name"><span title={c.name}>{c.name}</span><small>№ {c.id}{!c.eligible ? ' · Нет активного профиля' : ''}</small></div><Switch label={`Доступ: ${c.name}`} checked={checked} disabled={disabled || (!c.eligible && !checked)} onChange={value => onToggle(c.id, value)} /></div>;
    })}{!rows.length && <div className="private-client-empty">{search ? 'Клиенты не найдены' : filter === 'selected' ? 'Пока никого нет' : 'Нет клиентов'}</div>}</div>
    <div className="private-client-pagination"><span>{filtered.length ? `${start + 1}–${Math.min(start + pageSize, filtered.length)} из ${filtered.length}` : '0 клиентов'}</span><div><button type="button" className="ui-button ui-button-secondary" aria-label="Предыдущая страница клиентов" disabled={current === 1} onClick={() => setPage(current - 1)}><ChevronLeft size={16} /></button><label><span className="sr-only">Страница клиентов</span><select aria-label="Страница клиентов" value={current} onChange={e => setPage(Number(e.target.value))}>{Array.from({ length: pages }, (_, i) => <option key={i + 1} value={i + 1}>{i + 1} / {pages}</option>)}</select></label><button type="button" className="ui-button ui-button-secondary" aria-label="Следующая страница клиентов" disabled={current === pages} onClick={() => setPage(current + 1)}><ChevronRight size={16} /></button></div></div>
  </div>;
}
