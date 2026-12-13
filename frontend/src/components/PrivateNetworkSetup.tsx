import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { request } from '../utils/operations';

type Parameters = { name: string; agent_address: string; resource_name: string; local_address: string; local_port: number; scheme: 'http' | 'https' };
type Status = { phase: 'idle' | 'working' | 'ready' | 'configured' | 'error'; message: string; stage?: string; error_code?: string; parameters?: Parameters };
const endpoint = '/api/v1/private-networks/setup';
const steps = ['preflight', 'download', 'credentials', 'permissions', 'services', 'ready'];

export default function PrivateNetworkSetup() {
  const cache = useQueryClient();
  const [draft, setDraft] = useState<Parameters>({ name: 'Домашняя сеть', agent_address: '', resource_name: 'Synology DSM', local_address: '', local_port: 5000, scheme: 'http' });
  const query = useQuery({ queryKey: ['privateNetworkSetup'], queryFn: () => request<Status>(endpoint), refetchInterval: q => q.state.data?.phase === 'working' ? 2000 : 5000 });
  const start = useMutation({
    mutationFn: () => request<Status>(endpoint, query.data?.parameters || draft),
    onSuccess: result => { cache.setQueryData(['privateNetworkSetup'], result); cache.invalidateQueries({ queryKey: ['privateNetworks'] }); },
  });
  const status = query.data;
  const saved = status?.parameters;
  const value = saved || draft;
  const busy = status?.phase === 'working' || start.isPending;
  return <section className="ui-card ui-panel space-y-5">
    <div><h2 className="font-semibold">Подключить домашний агент</h2><p className="mt-2 text-sm text-neutral-500">Панель подготовит сервер и персональный конфиг. Затем импортируйте его в контейнер на Synology/XPEnology x86-64. Настройка существующей сети сохраняется.</p></div>
    <p className="rounded-xl bg-amber-50 p-3 text-sm text-amber-800">Экспериментальный модуль. Агент 0.4 и новее автоматически продлевает сертификат через обновлённую панель. На VPS и в firewall провайдера должны быть доступны TCP-порты 17000 и 17443. Порт 443 нужен агенту для продления.</p>
    {status && <div role="status" className="space-y-2"><p className="text-sm">{status.message}</p>{status.phase === 'working' && <progress className="h-2 w-full accent-emerald-500" max={steps.length} value={Math.max(1, steps.indexOf(status.stage || '') + 1)} aria-label="Подготовка приватной сети" />}{status.error_code && <p className="text-xs text-red-600">{status.error_code}</p>}</div>}
    {(query.error || start.error) && <p role="alert" className="text-sm text-red-600">{(start.error || query.error)?.message}</p>}
    {status && !['ready', 'configured'].includes(status.phase) && <form className="space-y-4" onSubmit={e => { e.preventDefault(); start.mutate(); }}>
      <fieldset disabled={busy || !!saved} className="grid gap-4 sm:grid-cols-2">
        <label className="text-sm font-medium">Название сети<input required maxLength={80} className="ui-input mt-2 w-full" value={value.name} onChange={e => setDraft({ ...draft, name: e.target.value })} /></label>
        <label className="text-sm font-medium">Локальный IP агента (NAS)<input required className="ui-input mt-2 w-full" placeholder="192.168.1.102" value={value.agent_address} onChange={e => setDraft({ ...draft, agent_address: e.target.value })} /></label>
        <label className="text-sm font-medium">Первое устройство<input required maxLength={80} className="ui-input mt-2 w-full" value={value.resource_name} onChange={e => setDraft({ ...draft, resource_name: e.target.value })} /></label>
        <label className="text-sm font-medium">Локальный IP устройства<input required className="ui-input mt-2 w-full" placeholder="192.168.1.102" value={value.local_address} onChange={e => setDraft({ ...draft, local_address: e.target.value })} /></label>
        <label className="text-sm font-medium">Порт устройства<input required type="number" min={1} max={65535} className="ui-input mt-2 w-full" value={value.local_port} onChange={e => setDraft({ ...draft, local_port: Number(e.target.value) })} /></label>
        <label className="text-sm font-medium">Протокол<select className="ui-input mt-2 w-full" value={value.scheme} onChange={e => setDraft({ ...draft, scheme: e.target.value as 'http' | 'https' })}><option value="http">HTTP</option><option value="https">HTTPS</option></select></label>
      </fieldset>
      <p className="text-xs text-neutral-500">Доступ клиентам изначально закрыт. После импорта конфига назначьте клиентов на вкладке «Доступ». Повторная попытка использует сохранённые параметры и ключи.</p>
      <button className="ui-button ui-button-primary" disabled={busy || !!query.error} type="submit">{busy ? 'Подготавливаем сервер…' : saved ? 'Продолжить подготовку' : 'Подготовить сервер'}</button>
    </form>}
  </section>;
}
