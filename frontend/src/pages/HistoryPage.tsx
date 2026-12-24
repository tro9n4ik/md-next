import { Link } from 'react-router-dom';
import CountryFlag from '../components/ui/CountryFlag';
import Drawer from '../components/ui/Drawer';
import PanelCard from '../components/ui/PanelCard';
import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Activity } from 'lucide-react';
import PageLayout from '../components/ui/PageLayout';
import QueryError from '../components/ui/QueryError';
import { request } from '../utils/operations';

type History = { points: { ts: string; healthy: boolean; ping_ms: number; reason: string }[]; sample_count: number; availability: number | null; last_failure: string | null; events: { ts: string; message: string; reason: string | null }[] };
function HistoryCard({id,name,country,hours,open}:{id:number;name:string;country?:string;hours:string;open:()=>void}){
  const {data,error}=useQuery({queryKey:['node-history',String(id),hours], queryFn:()=>request<History>(`/api/v1/operations/history/${id}?hours=${hours}`), refetchInterval:60000});
  const pings=data?.points.filter(p=>p.healthy && p.ping_ms>0)??[];
  const avg=pings.length ? Math.round(pings.reduce((sum,p)=>sum+p.ping_ms,0)/pings.length) : null;
  const points=data?.points??[];
  const failures=points.filter((p,i)=>!p.healthy && (!i || points[i-1].healthy)).length;
  return <PanelCard meter={data?.availability} icon={<CountryFlag code={country}/>} title={name} subtitle={error?'Ошибка загрузки':hours==='168'?'Последние 7 дней':hours==='720'?'Последние 30 дней':hours==='1'?'Последний час':'Последние сутки'}
    facts={[['Доступность',data?.availability==null?'—':data.availability+' %'],['Задержка по замерам',avg==null?'—':avg+' мс'],['Сбоев по графику',points.length?failures:'—']]}>
    <button className="panel-action" onClick={open}>График</button><Link className="ui-button ui-button-secondary" to={'/settings/events?node_id='+id}>Журнал событий</Link>
  </PanelCard>
}

export default function HistoryPage({ embedded = false }: { embedded?: boolean }) {
  const [node, setNode] = useState(''); const [hours, setHours] = useState('168');
  const nodes = useQuery({ queryKey: ['history-nodes'], queryFn: () => request<{ id: number; name: string; country_code?:string }[]>('/api/v1/nodes') });
  const id = node;
  const history = useQuery({ queryKey: ['node-history', id, hours], queryFn: () => request<History>(`/api/v1/operations/history/${id}?hours=${hours}`), enabled: !!id, refetchInterval: 60000 });
  const data = history.data; const max = Math.max(1, ...(data?.points.map(p => p.ping_ms) || []));
  const reasons: Record<string, string> = { vpn_ok: 'VPN работает', port: 'Порт недоступен', egress: 'Нет выхода в интернет', latency: 'Высокая задержка', ok: 'Доступна' };
  return <PageLayout embedded={embedded} title="История узлов" description="Доступность, задержка и причины переключений за последние 30 дней" icon={Activity} actions={<label>Период<select className="ml-3 border p-2" value={hours} onChange={e => setHours(e.target.value)}><option value="1">Час</option><option value="24">Сутки</option><option value="168">Неделя</option><option value="720">30 дней</option></select></label>}>
    <div className="panel-grid">{nodes.data?.map(n=><HistoryCard key={n.id} id={n.id} name={n.name} country={n.country_code} hours={hours} open={()=>setNode(String(n.id))}/>)}</div>
    {nodes.error && <QueryError error={nodes.error} retry={()=>nodes.refetch()}/>}
    {nodes.data?.length===0 && <p>Добавьте узел для записи истории.</p>}
    {id && <Drawer title={nodes.data?.find(n=>String(n.id)===id)?.name || 'История узлов'} onClose={()=>setNode('')}>
    {history.error && <QueryError error={history.error} retry={() => history.refetch()} />}
    {history.isFetching && <p className="text-sm text-neutral-500">Обновляем историю…</p>}
    {!nodes.isLoading && !nodes.error && !id && <p className="ui-empty-state">Добавьте ноду для записи истории.</p>}
    {data && <><section className="ui-card ui-panel"><div className="flex flex-wrap gap-6 text-sm"><p>Доступность: <b>{data.availability === null ? 'Нет данных' : data.availability + '%'}</b></p><p>Проверок: {data.sample_count}</p><p>Последний сбой: {data.last_failure ? new Date(data.last_failure).toLocaleString('ru') : 'Не зафиксирован за период'}</p></div>
      {data.points.length ? <><svg viewBox="0 0 960 200" className="mt-6 h-52 w-full" preserveAspectRatio="none" role="img" aria-label="График задержки; красные отметки показывают сбои"><line x1="0" y1="180" x2="960" y2="180" stroke="currentColor" opacity=".15" /><polyline fill="none" stroke="#059669" strokeWidth="2" points={data.points.map((p, i) => `${i * 960 / Math.max(1, data.points.length - 1)},${180 - p.ping_ms / max * 150}`).join(' ')} />{data.points.map((p, i) => !p.healthy && <rect key={i} x={i * 950 / Math.max(1, data.points.length - 1)} y="185" width="5" height="10" fill="#ef4444"><title>{new Date(p.ts).toLocaleString('ru')} · {reasons[p.reason]}</title></rect>)}</svg><div className="flex justify-between text-xs text-neutral-500"><span>{new Date(data.points[0].ts).toLocaleString('ru')}</span><span>Максимум {max} мс · красный: сбой</span><span>{new Date(data.points.at(-1)!.ts).toLocaleString('ru')}</span></div></> : <p className="mt-5 text-sm text-neutral-500">История начнёт собираться после установки обновления.</p>}
    </section><section className="ui-card ui-panel"><h2 className="ui-card-title mb-4">Сбои и переключения</h2>{data.events.length ? <div className="record-grid">{data.events.map((e, i) => <div key={i} className="record-card text-sm"><p>{e.message}{e.reason ? ` · ${e.reason}` : ''}</p><p className="text-xs text-neutral-500">{new Date(e.ts).toLocaleString('ru')}</p></div>)}</div> : <p className="text-sm text-neutral-500">Событий за период нет</p>}</section></>}
    </Drawer>}
  </PageLayout>;
}
