import React, { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { Search, Plus, Trash2, RefreshCw } from 'lucide-react';
import { apiFetch } from '../utils/api';
const actions: Record<string, string> = { proxy: 'Через узел', direct: 'Напрямую', warp: 'WARP', block: 'Блокировать' };
const field = 'w-full min-w-0 rounded-xl border border-[var(--line)] bg-[var(--surface)] px-3 py-2.5 text-sm';

interface RoutingRule {
  id: number;
  domain_or_ip: string;
  target_node_id: number | null;
  action: string;
  description: string | null;
  is_active: boolean;
}
interface NodeOption { id: number; name: string; host: string; is_enabled: boolean }

export const RoutingRules: React.FC = () => {
  const queryClient = useQueryClient();
  const [domainOrIp, setDomainOrIp] = useState('');
  const [action, setAction] = useState('proxy');
  const [targetNodeId, setTargetNodeId] = useState<number | ''>('');
  const [description, setDescription] = useState('');

  const [search, setSearch] = useState('');
  const [filter, setFilter] = useState('');
  const [editing, setEditing] = useState(false);
  const [changed, setChanged] = useState(false);
  const { data: rules = [], isLoading, error, refetch } = useQuery<RoutingRule[]>({
    queryKey: ['routing_rules'],
    queryFn: async () => {
      const res = await apiFetch('/api/v1/routing/rules');
      if (!res.ok) throw new Error('Не удалось загрузить правила');
      return res.json();
    }
  });
  const { data: nodes = [], error: nodeError, refetch: reloadNodes } = useQuery<NodeOption[]>({
    queryKey: ['nodes'],
    queryFn: async () => { const res = await apiFetch('/api/v1/nodes'); if (!res.ok) throw new Error('Не удалось загрузить список узлов'); const data = await res.json(); return Array.isArray(data) ? data : (data.nodes || []); }
  });

  const createRuleMutation = useMutation({
    mutationFn: async (payload: Omit<RoutingRule, 'id'>) => {
      const res = await apiFetch('/api/v1/routing/rules', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      if (!res.ok) { const data = await res.json().catch(() => ({})); throw new Error(data.detail || 'Не удалось создать правило'); }
      return res.json();
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['routing_rules'] });
      setDomainOrIp('');
      setDescription('');
      setTargetNodeId('');
      setEditing(false);
      setSearch('');
      setFilter('');
      setChanged(true);
    }
  });

  const deleteRuleMutation = useMutation({
    mutationFn: async (id: number) => {
      const res = await apiFetch(`/api/v1/routing/rules/${id}`, { method: 'DELETE' });
      if (!res.ok) throw new Error('Не удалось удалить правило');
    },
    onSuccess: () => {
      setChanged(true);
      return queryClient.invalidateQueries({ queryKey: ['routing_rules'] });
    }
  });

  const applyRulesMutation = useMutation({
    mutationFn: async () => {
      const res = await apiFetch('/api/v1/routing/apply', { method: 'POST' });
      if (!res.ok) { const data = await res.json().catch(() => ({})); throw new Error(data.detail || 'Не удалось применить правила'); }
      return res.json();
    }
  });

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!domainOrIp.trim() || busy) return;
    applyRulesMutation.reset();
    deleteRuleMutation.reset();
    createRuleMutation.mutate({
      domain_or_ip: domainOrIp.trim(),
      action,
      target_node_id: action === 'proxy' && targetNodeId !== '' ? Number(targetNodeId) : null,
      description,
      is_active: true
    });
  };


  const busy = createRuleMutation.isPending || deleteRuleMutation.isPending || applyRulesMutation.isPending;
  const names = new Map(nodes.map(node => [node.id, node.name]));
  const destination = (r: RoutingRule) => r.action === 'proxy' && r.target_node_id
    ? names.get(r.target_node_id) || `Узел №${r.target_node_id}` : '';
  const shown = rules.filter(r => (!filter || filter === r.action) &&
    [r.domain_or_ip, r.description, destination(r)].join(' ').toLowerCase().includes(search.trim().toLowerCase()));
  const failure = createRuleMutation.error || deleteRuleMutation.error || applyRulesMutation.error;
  return <>
    <section className="ui-card ui-panel space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="ui-card-title">Правила <span className="ml-1 text-sm text-neutral-500">{shown.length} из {rules.length}</span></h2>
        <button className="ui-button ui-button-secondary" aria-expanded={editing} onClick={() => setEditing(!editing)}>
          {!editing && <Plus size={16}/>}{editing ? 'Свернуть форму' : 'Добавить правило'}
        </button>
      </div>
      {editing &&       <form onSubmit={handleSubmit} className="grid grid-cols-1 md:grid-cols-2 gap-4 p-4 rounded-xl border border-[var(--line)]">
        <div>
          <label className="block text-xs font-semibold text-neutral-500 mb-1" htmlFor="rule-0">Домен / IP / Geosite</label>
          <input id="rule-0"
            type="text"
            required
            value={domainOrIp}
            onChange={(e) => setDomainOrIp(e.target.value)}
            placeholder="domain:example.org"
            className={field}
          />
        </div>

        <div>
          <label className="block text-xs font-semibold text-neutral-500 mb-1" htmlFor="rule-1">Действие</label>
          <select id="rule-1"
            value={action}
            onChange={(e) => setAction(e.target.value)}
            className={field}
          >
            <option value="proxy">Через узел</option>
            <option value="direct">Напрямую</option>
            <option value="block">Блокировать</option>
            <option value="warp">WARP</option>
          </select>
        </div>

        {action === "proxy" && <div>
          <label className="block text-xs font-semibold text-neutral-500 mb-1" htmlFor="rule-2">Узел выхода</label>
          <select id="rule-2" required value={targetNodeId} onChange={(e) => setTargetNodeId(e.target.value ? Number(e.target.value) : "")} className={field}>
            <option value="">Выберите узел</option>
            {nodes.filter((node) => node.is_enabled !== false).map((node) => <option key={node.id} value={node.id}>{node.name} ({node.host})</option>)}
          </select>
        </div>}

        <div>
          <label className="block text-xs font-semibold text-neutral-500 mb-1" htmlFor="rule-3">Описание</label>
          <input id="rule-3"
            type="text"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="Необязательно"
            className={field}
          />
        </div>

        <div className="flex items-end">
          <button
            type="submit"
            disabled={busy || !domainOrIp.trim()}
            className="ui-button ui-button-primary w-full"
          >
            <Plus className="w-4 h-4" />
            <span>Сохранить правило</span>
          </button>
        </div>
      </form>
}
      {nodeError && <p role="alert">Не удалось загрузить узлы. <button onClick={() => reloadNodes()}>Повторить</button></p>}
      <div className="grid gap-3 sm:grid-cols-[1fr_210px]">
        <div className="relative min-w-0"><Search size={16} className="absolute left-3 top-3 text-neutral-500"/>
          <input type="search" aria-label="Поиск правил" style={{paddingLeft:36}} className={field} value={search} onChange={e => setSearch(e.target.value)} placeholder="Адрес, описание или узел" />
        </div>
        <select className={field} aria-label="Фильтр по действию" value={filter} onChange={e => setFilter(e.target.value)}>
          <option value="">Все действия</option>
          {Object.entries(actions).map(([key,title]) => <option key={key} value={key}>{title}</option>)}
        </select>
      </div>
      {error && <p role="alert">Не удалось загрузить правила. <button onClick={() => refetch()}>Повторить</button></p>}
      {isLoading && <p role="status">Загрузка правил…</p>}
      {!error && !isLoading && !shown.length && <p className="py-6 text-center text-sm text-neutral-500">
        {rules.length ? <>Совпадений нет. <button className="underline" onClick={() => { setSearch(''); setFilter(''); }}>Сбросить фильтры</button></> : 'Правила маршрутизации не заданы'}
      </p>}
      <ul>{shown.map(rule => <li key={rule.id} className="grid grid-cols-[1fr_auto] items-center gap-x-4 gap-y-2 border-t border-[var(--line)] py-3 text-sm sm:grid-cols-[1fr_32%_auto]">
        <div className="min-w-0 [overflow-wrap:anywhere]">
          <code>{rule.domain_or_ip}</code>
          {rule.description && <p className="mt-1 text-neutral-500">{rule.description}</p>}
        </div>
        <div className="col-start-1 row-start-2 flex flex-wrap items-center gap-2 sm:col-start-2 sm:row-start-1">
          <span className={`rounded-lg px-2 py-1 text-xs font-medium ${rule.action === 'block' ? 'bg-red-50 text-red-700' : 'bg-emerald-50 text-emerald-800'}`}>{actions[rule.action] || rule.action}</span>
          <span className="break-all">{destination(rule)}</span>{!rule.is_active && <span>Отключено</span>}
        </div>
        <button className="ui-button ui-button-secondary col-start-2 row-start-1 hover:text-red-600 sm:col-start-3"
          aria-label={`Удалить правило ${rule.domain_or_ip}`} disabled={busy} onClick={() => {
            if (!window.confirm(`Удалить правило «${rule.domain_or_ip}»?`)) return;
            applyRulesMutation.reset();
            createRuleMutation.reset();
            deleteRuleMutation.mutate(rule.id);
          }}><Trash2 size={16}/></button>
      </li>)}</ul>
    </section>
    {failure && <p role="alert" className="text-sm text-red-600">{failure.message}</p>}
    <div className="ui-actionbar">
      <p className="text-sm text-neutral-500" role="status">{changed ? 'Изменения сохранены. Примените их к Xray.' :
        applyRulesMutation.data?.message || 'Применение обновит все правила Xray, включая скрытые фильтром.'}</p>
      <button disabled={busy || isLoading || !!error} onClick={() => {
        createRuleMutation.reset();
        deleteRuleMutation.reset();
        applyRulesMutation.mutate(undefined, { onSuccess: () => setChanged(false) });
      }} className="ui-button ui-button-primary shrink-0">
        <RefreshCw size={16} className={applyRulesMutation.isPending ? 'animate-spin' : ''}/>
        {applyRulesMutation.isPending ? 'Применение…' : 'Применить правила'}
      </button>
    </div>
  </>;
};
