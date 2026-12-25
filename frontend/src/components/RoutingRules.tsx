import { ServiceRoutes } from './ServiceRoutes';
import Drawer from '../components/ui/Drawer';
import PanelCard from './ui/PanelCard';
import Switch from './ui/Switch';
import { Route, SlidersHorizontal } from 'lucide-react';
import { useConfirm } from '../contexts/ConfirmationContext';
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
  const confirm = useConfirm();
  const queryClient = useQueryClient();
  const [domainOrIp, setDomainOrIp] = useState('');
  const [action, setAction] = useState('proxy');
  const [targetNodeId, setTargetNodeId] = useState<number | ''>('');
  const [description, setDescription] = useState('');

  const [search, setSearch] = useState('');
  const [filter, setFilter] = useState('');
  const [editing, setEditing] = useState(false);
  const [original,setOriginal] = useState<RoutingRule>();
  function edit(rule?: RoutingRule) {
    saveRuleMutation.reset();
    setOriginal(rule);
    setDomainOrIp(rule?.domain_or_ip ?? '');
    setDescription(rule?.description ?? '');
    setAction(rule?.action ?? 'proxy');
    setTargetNodeId(rule?.target_node_id ?? '');
    setEditing(true);
  }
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

  const saveRuleMutation = useMutation({
    mutationFn: async (payload: Omit<RoutingRule, 'id'>) => {
      const res = await apiFetch(original ? '/api/v1/routing/rules/'+original.id : '/api/v1/routing/rules', {
        method: original ? 'PUT' : 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      if (!res.ok) { const data = await res.json().catch(() => ({})); throw new Error(data.detail || 'Не удалось сохранить правило'); }
      return res.json();
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['routing_rules'] });
      setDomainOrIp('');
      setDescription('');
      setTargetNodeId('');
      setEditing(false);
      if (!original) { setSearch(''); setFilter(''); }
      setChanged(true);
    }
  });

  const toggleRule = useMutation({
    mutationFn: async ({id, active}:{id:number; active:boolean}) => {
      const res = await apiFetch('/api/v1/routing/rules/'+id, {
        method:'PATCH', headers:{'Content-Type':'application/json'}, body:JSON.stringify({is_active:active})
      });
      if (!res.ok) {
        const data = await res.json().catch(()=>({}));
        throw new Error(typeof data.detail==='string' ? data.detail : 'Не удалось переключить правило');
      }
    },
    onSuccess: () => {
      setChanged(true);
      return queryClient.invalidateQueries({queryKey:['routing_rules']});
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
    saveRuleMutation.mutate({
      domain_or_ip: domainOrIp.trim(),
      action,
      target_node_id: action === 'proxy' && targetNodeId !== '' ? Number(targetNodeId) : null,
      description,
      is_active: original?.is_active ?? true
    });
  };


  const busy = toggleRule.isPending || saveRuleMutation.isPending || deleteRuleMutation.isPending || applyRulesMutation.isPending;
  const names = new Map(nodes.map(node => [node.id, node.name]));
  const destination = (r: RoutingRule) => r.action === 'proxy' && r.target_node_id
    ? names.get(r.target_node_id) || `Узел №${r.target_node_id}` : '';
  const shown = rules.filter(r => (!filter || filter === r.action) &&
    [r.domain_or_ip, r.description, destination(r)].join(' ').toLowerCase().includes(search.trim().toLowerCase()));
  const failure = toggleRule.error || saveRuleMutation.error || deleteRuleMutation.error || applyRulesMutation.error;
  return <>
    <section className="space-y-5 routing-board">
      <div className="board-heading"><h1>Маршрутизация</h1><div className="page-actions">
        <button className="ui-button ui-button-primary" disabled={busy} onClick={()=>edit()}><Plus size={16}/>Добавить правило</button>
      <button disabled={busy || isLoading || !!error} onClick={() => {
        saveRuleMutation.reset();
        deleteRuleMutation.reset();
        applyRulesMutation.mutate(undefined, { onSuccess: () => setChanged(false) });
      }} className="ui-button ui-button-primary shrink-0">
        <RefreshCw size={16} className={applyRulesMutation.isPending ? 'animate-spin' : ''}/>
        {applyRulesMutation.isPending ? 'Применение…' : 'Применить правила'}
      </button>
      </div></div>
      <ServiceRoutes nodes={nodes} disabled={busy || !!nodeError} onApplied={()=>setChanged(false)} />
      {editing && <Drawer title={original?.domain_or_ip || "Добавить правило"} busy={busy} onClose={()=>setEditing(false)}><form onSubmit={handleSubmit} className="grid grid-cols-1 md:grid-cols-2 gap-4 p-4 rounded-xl border border-[var(--line)]">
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
            disabled={busy || !domainOrIp.trim() || (action==='proxy' && targetNodeId==='')}
            className="ui-button ui-button-primary w-full"
          >
            <Plus className="w-4 h-4" />
            <span>Сохранить правило</span>
          </button>
        </div>
      </form>
      {original && <button type="button" className="ui-button ui-button-secondary" disabled={busy} onClick={()=>setOriginal(undefined)}>Создать похожее</button>}
      {saveRuleMutation.error && <p role="alert">{saveRuleMutation.error.message}</p>}</Drawer>
}
      {nodeError && <p role="alert">Не удалось загрузить узлы. <button onClick={() => reloadNodes()}>Повторить</button></p>}
      <div className="board-filters"><label><Search size={16}/><input aria-label="Поиск правил" type="search" value={search} onChange={e=>setSearch(e.target.value)} placeholder="Поиск по разделу"/></label>
        <div>{Object.entries({'':'Все',...actions}).map(([key,title])=><button key={key} aria-pressed={filter===key} onClick={()=>setFilter(key)}>{title}</button>)}</div>
      </div>
      {error && <p role="alert">Не удалось загрузить правила. <button onClick={() => refetch()}>Повторить</button></p>}
      {isLoading && <p role="status">Загрузка правил…</p>}
      {!error && !isLoading && !shown.length && <p className="py-6 text-center text-sm text-neutral-500">
        {rules.length ? <>Совпадений нет. <button className="underline" onClick={() => { setSearch(''); setFilter(''); }}>Сбросить фильтры</button></> : 'Правила маршрутизации не заданы'}
      </p>}
      <div className="panel-grid">{shown.map(rule => <PanelCard key={rule.id} title={rule.domain_or_ip} icon={<Route/>}
        subtitle={rule.is_active ? 'Включено' : 'Выключено'}
        control={<Switch label={rule.domain_or_ip} checked={rule.is_active} disabled={busy}
          onChange={active=>toggleRule.mutate({id:rule.id,active})}/>}
        facts={[['Действие',actions[rule.action] || rule.action],...(rule.action==='proxy'?[['Узел выхода',destination(rule)||'Автовыбор'] as [string,string]]:[]),['Описание',rule.description]]}>
        <button className="panel-action" disabled={busy} onClick={()=>edit(rule)}><SlidersHorizontal size={16}/>Настроить</button>
        <button className="ui-button ui-button-secondary" aria-label={`Удалить правило ${rule.domain_or_ip}`} disabled={busy}
          onClick={async () => {
            if (!await confirm({title:'Удалить правило?',description:rule.domain_or_ip,confirmText:'Удалить',tone:'danger'})) return;
            deleteRuleMutation.mutate(rule.id);
          }}><Trash2 size={16}/></button>
      </PanelCard>)}</div>
    </section>
    {failure && <p role="alert" className="text-sm text-red-600">{failure.message}</p>}
    <div className={changed || applyRulesMutation.data ? "ui-actionbar":"sr-only"}>
      <p className="text-sm text-neutral-500" role="status">{changed ? 'Изменения сохранены. Примените их к Xray.' :
        applyRulesMutation.data?.message || 'Применение обновит все правила Xray, включая скрытые фильтром.'}</p>

    </div>
  </>;
};
