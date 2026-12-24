import { formatBytes } from '../utils/ru';
import PanelCard from '../components/ui/PanelCard';
import { useState } from 'react';
import { Stethoscope, Download } from 'lucide-react';
import { useMutation, useQuery } from '@tanstack/react-query';
import PageLayout from '../components/ui/PageLayout';
import { request, saveFile } from '../utils/operations';

type Report = { checked_at: string; notice: string; checks: { key: string; name: string; ok: boolean | null; detail: string; elapsed_ms: number | null }[] };
export default function DiagnosticsPage({ embedded = false }: { embedded?: boolean }) {
  const stats=useQuery({queryKey:['systemStats'],queryFn:()=>request<{cpu_percent:number; memory:{used:number;total:number}; disk:{used:number;total:number}}>('/api/v1/system/stats')});
  const health=useQuery({queryKey:['systemHealth'],queryFn:()=>request<{checks:{name:string;status:string}[]}>('/api/v1/system/health')});
  const [report, setReport] = useState<Report | null>(null);
  const run = useMutation({ mutationFn: () => request<Report>('/api/v1/operations/diagnostics', {}), onSuccess: setReport });
  function checkAll(){ void stats.refetch(); void health.refetch(); run.mutate(); }
  const gauges=stats.data;
  const services=health.data?.checks ?? [];
  const checks=report?.checks ?? [];
  return <PageLayout embedded={embedded} title="Диагностика" description="Проверки DNS, выхода через Xray, WARP и CDN" icon={Stethoscope} actions={<button disabled={run.isPending} onClick={checkAll} className="ui-button ui-button-primary">{run.isPending?'Проверяем…':'Запустить проверку'}</button>}>
    <div className="panel-grid">
      <PanelCard icon={<Stethoscope/>} title="Службы" subtitle="Диагностика"
        facts={services.length?services.map(c=>[c.name,c.status==='ok'?'Работает':c.status==='error'?'Ошибка':'Нет данных']):[['Состояние',health.isFetching?'Загрузка…':'Нет данных']]}>
        <button className="panel-action" disabled={health.isFetching} onClick={()=>health.refetch()}>Проверить</button>
      </PanelCard>
      <PanelCard icon={<Stethoscope/>} title="Сервер" subtitle="Диагностика"
        facts={[['Процессор',gauges?Math.round(gauges.cpu_percent)+' %':'—'],['Память',gauges?formatBytes(gauges.memory.used)+' из '+formatBytes(gauges.memory.total):'—'],['Диск',gauges?formatBytes(gauges.disk.used)+' из '+formatBytes(gauges.disk.total):'—']]}>
        <button className="panel-action" disabled={stats.isFetching} onClick={()=>stats.refetch()}>Проверить</button>
      </PanelCard>
      <PanelCard icon={<Stethoscope/>} title="Сеть" subtitle="Диагностика"
        facts={Object.entries({route:'Выход Xray',dns:'DNS',warp:'WARP',cdn:'CDN'}).map(([key,title])=>{
          const check=checks.find(c=>c.key===key);
          return [title,check?.ok==null?'—':check.ok?'Работает':'Ошибка']
        })}>
        <button className="panel-action" disabled={run.isPending} onClick={()=>run.mutate()}>Проверить</button>
      </PanelCard>
    </div>
    {run.error && <p role="alert" className="text-red-700">{run.error.message}</p>}
    {report && <section className="ui-card ui-panel space-y-4"><div className="flex flex-wrap justify-between gap-3"><p className="text-sm text-neutral-500">{new Date(report.checked_at).toLocaleString('ru')}</p><button className="ui-button ui-button-secondary" onClick={() => saveFile(JSON.stringify(report, null, 2), 'md-next-diagnostics.json')}><Download size={16} />Скачать отчёт</button></div>
      <div className="record-grid">{report.checks.map(check => <div key={check.key} className="record-card"><h2 className="font-medium text-neutral-800">{check.ok === null ? '○' : check.ok ? '✓' : '✕'} {check.name}</h2><p className="mt-1 text-sm text-neutral-600">{check.detail}</p>{check.elapsed_ms !== null && <span className="text-xs text-neutral-500">{check.elapsed_ms} мс</span>}</div>)}</div>
      <p className="text-sm text-amber-700">{report.notice}</p>
    </section>}
  </PageLayout>;
}
