import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Route, PlayCircle, Sparkles, Bot, Gamepad2, Globe2 } from 'lucide-react';
import { apiFetch } from '../utils/api';
import { useConfirm } from '../contexts/ConfirmationContext';

import { type Routes, type State, useServiceRoutes, queryKey, url } from '../utils/serviceRoutes';

type NodeOption = { id:number; name:string; is_enabled:boolean };
const icons = { youtube:PlayCircle, gemini:Sparkles, chatgpt:Bot, claude:Bot, 'hill-climb-racing-2':Gamepad2 };

export function ServiceRoutes({nodes, disabled, onApplied}: {nodes:NodeOption[]; disabled:boolean; onApplied:()=>void}) {
  const confirm = useConfirm();
  const client = useQueryClient();
  const query = useServiceRoutes();
  const [draft,setDraft] = useState<{previous:Routes; changes:Routes}>();
  const save = useMutation({
    mutationFn:async (body:NonNullable<typeof draft>) => {
      const res = await apiFetch(url,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
      const result = await res.json();
      if (!res.ok) throw new Error(typeof result.detail === 'string' ? result.detail : 'Не удалось сохранить маршруты');
      return result as State;
    },
    onSuccess:data => {
      client.setQueryData(queryKey,data);
      setDraft(undefined);
      onApplied();
    },
  });
  const state = query.data;
  if (query.isError) return <p role="alert">Маршруты сервисов недоступны. <button onClick={()=>query.refetch()}>Повторить</button></p>;
  if (!state) return <p>Загружаю маршруты сервисов…</p>;
  const previous = draft?.previous ?? state.routes;
  const labels:Routes = {auto:'Авто · по правилам',direct:'Напрямую с сервера',warp:'WARP'};
  nodes.forEach(n=>{labels['node-'+n.id]='Узел · '+n.name;});
  const change = (key:string,value:string) => {
    save.reset();
    const changes = {...draft?.changes};
    if (value === (previous[key] || 'auto')) delete changes[key];
    else changes[key]=value;
    setDraft(Object.keys(changes).length ? {previous,changes} : undefined);
  };
  return <section className="ui-card ui-panel service-routes">
    <h2 className="flex items-center gap-2 font-semibold"><Route size={19}/>Маршруты сервисов</h2>
    <p>Авто использует обычные правила. Выбранный узел остаётся за сервисом при смене активной ноды. Приоритет у запретов и личных маршрутов клиентов.</p>
    <div className="service-grid">{state.services.map(({key,title,domains})=>{
      const Icon=icons[key as keyof typeof icons] || Globe2;
      const value=draft?.changes[key] || previous[key] || 'auto';
      const unavailable=value==='warp' ? !state.warp : value.startsWith('node-') && !nodes.some(n=>'node-'+n.id===value && n.is_enabled);
      return <div key={key} className="service-tile">
        <label><span><Icon size={18}/>{title}</span>
          <select className="ui-input" value={value} disabled={disabled || save.isPending} onChange={e=>change(key,e.target.value)}>
            {!labels[value] && <option disabled value={value}>Узел удалён</option>}
            {Object.entries(labels).map(([id,name])=><option key={id} value={id} disabled={id==='warp' ? !state.warp : nodes.some(n=>'node-'+n.id===id && !n.is_enabled)}>{name}</option>)}
          </select>
        </label>
        {unavailable && <p role="alert">Выход недоступен. Трафик сервиса блокируется.</p>}
        <details><summary>Домены · {domains.length}</summary>{domains.join(' · ')}</details>
      </div>;
    })}</div>
    <p>Gemini использует общие домены Google, включая вход в аккаунт. Выход не гарантирует регион. При отключении назначенного узла или WARP трафик сервиса блокируется.</p>
    {save.isError && <p role="alert">{save.error.message}</p>}
    {save.isSuccess && <p role="status">Маршруты применены</p>}
    {draft && <div className="page-actions">
      <button className="ui-button ui-button-secondary" disabled={save.isPending} onClick={()=>{setDraft(undefined);save.reset();void query.refetch();}}>Отменить</button>
      <button className="ui-button ui-button-primary" disabled={disabled || save.isPending} onClick={async()=>{
        const list=state.services.filter(s=>draft.changes[s.key]).map(s=>s.title+' → '+labels[draft.changes[s.key]]).join(', ');
        if(await confirm({title:'Применить маршруты?',description:list+'. Применятся также сохранённые правила. Соединения могут ненадолго прерваться.',confirmText:'Применить',tone:'warning'})) save.mutate(draft);
      }}>{save.isPending?'Применение…':'Применить маршруты'}</button>
    </div>}
  </section>;
}
