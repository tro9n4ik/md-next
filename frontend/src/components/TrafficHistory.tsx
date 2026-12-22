import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { trafficTimezone } from '../utils/traffic';
import { formatBytes } from '../utils/ru';
import { request } from '../utils/operations';

type Point = { date:string; total:number|null };
const periods = { day:'Дни', week:'Недели', month:'Месяцы' };

export default function TrafficHistory() {
  const [period, setPeriod] = useState('day');
  const [selected, select] = useState('');
  const query = useQuery({
    queryKey:['traffic-history', trafficTimezone, period],
    queryFn:()=>request<Point[]>(`/api/v1/system/traffic/history?tz=${encodeURIComponent(trafficTimezone)}&period=${period}`),
    refetchInterval:60000,
  });
  const points = query.data ?? [];
  const peak = Math.max(1,...points.map(d=>d.total ?? 0));
  const label = (p:Point) => {
    const start = new Date(p.date+'T12:00:00');
    const date = start.toLocaleDateString('ru', {day:period==='month'?undefined:'numeric', month:'long',year:'numeric'});
    return (period==='week'?'Неделя с ':'') + date + ' · ' + (p.total == null?'Нет замеров':formatBytes(p.total));
  };
  const current = points.find(p=>p.date===selected) ?? points[points.length-1];
  return <section className="ui-card ui-panel mb-5">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h2 className="font-semibold">История трафика</h2>
      <div className="flex gap-1">{Object.entries(periods).map(([key,title])=>
        <button key={key} aria-pressed={period===key} className={'ui-button '+(period===key?'ui-button-primary':'ui-button-secondary')}
          onClick={()=>{setPeriod(key);select('');}}>{title}</button>)}</div>
    </div>
    {query.isError ? <p role="alert">История трафика недоступна</p> : !current ? <p>Загрузка…</p> : <>
      <p className="my-3 text-sm" aria-live="polite">{label(current)}</p>
      <div className="flex gap-1">{points.map(p=>
        <button key={p.date} title={label(p)} aria-label={label(p)} aria-pressed={current===p}
          className="min-w-0 flex-1 text-[10px]" onClick={()=>select(p.date)} onFocus={()=>select(p.date)}>
          <span className="flex h-32 items-end justify-center border-b border-[var(--line)]">
            <span className={'w-3/4 rounded-t '+(current===p?'bg-emerald-700':'bg-emerald-400')}
              style={{height:p.total==null?0:Math.max(1,p.total/peak*100)+'%'}}/>
          </span>
          <span className="block pt-2">{period==='month'?p.date.slice(5,7):p.date.slice(8)}</span>
        </button>)}</div>
      <p className="mt-2 text-xs text-[var(--muted)]">По накопленным замерам · {trafficTimezone} · {period==='week'?'Подписаны числа понедельников':period==='month'?'Номер месяца':'День месяца'}</p>
    </>}
  </section>;
}
