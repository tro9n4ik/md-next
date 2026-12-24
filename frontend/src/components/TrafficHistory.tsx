import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { trafficTimezone } from '../utils/traffic';
import { formatBytes } from '../utils/ru';
import { request } from '../utils/operations';

type Point = { date:string; total:number|null };
const periods = { day:'Дни', week:'Недели', month:'Месяцы' };

export default function TrafficHistory({ compact = false } = {}) {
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
  return <section className="ui-card ui-panel history-plot">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h2 className="font-semibold">Трафик клиентов</h2>
      <div className="flex gap-1">{Object.entries(periods).map(([key,title])=>
        <button key={key} aria-pressed={period===key} className={'ui-button '+(period===key?'ui-button-primary':'ui-button-secondary')}
          onClick={()=>{setPeriod(key);select('');}}>{title}</button>)}</div>
    </div>
    {query.isError ? <p role="alert">История трафика недоступна</p> : !current ? <p>{query.isLoading ? 'Загрузка…' : 'Нет замеров'}</p> : <>
      <p className="my-3 text-sm" aria-live="polite"><strong>{current.total==null?'Нет замеров':formatBytes(current.total)}</strong> · {compact && period==='day' ? new Date(current.date+'T00:00:00').toLocaleDateString('ru',{day:'numeric',month:'short'}) : label(current).split(' · ')[0]}</p>
      <div className="chart-scroll" ref={element=>{ if(element && !selected) element.scrollLeft=element.scrollWidth; }}><div className="flow-chart" style={{minWidth:points.length*25}}>
        <div className="flow-axis" aria-hidden="true">
          <span>{formatBytes(peak)}</span><span>{formatBytes(peak/2)}</span><span>0</span>
        </div>
        <svg viewBox="0 0 900 160" preserveAspectRatio="none" aria-hidden="true">
          <defs><linearGradient id="flow-fill" gradientUnits="userSpaceOnUse" x1="0" x2="0" y1="0" y2="160">
            <stop stopColor="#55ddaf" stopOpacity=".5"/><stop offset="1" stopColor="#55ddaf" stopOpacity="0"/>
          </linearGradient></defs>
          {[12,81,150].map(y=><path key={y} d={`M0 ${y}h900`} stroke="#ffffff30" strokeDasharray="5 6"/>)}
          {points.map((point,index)=>{
            if (point.total == null) return null;
            const step = 900 / points.length;
            const x = step * (index + .5);
            const y = 150 - 138 * point.total / peak;
            const next = points[index+1]?.total;
            const end = next == null ? y : 150 - 138 * next / peak;
            const line = `M${x} ${y} C${x+step/2} ${y} ${x+step/2} ${end} ${x+step} ${end}`;
            return <g key={point.date}>
              {next != null && <><path d={line+' V160 H'+x+' Z'} fill="url(#flow-fill)"/>
                <path d={line} stroke="#55ddaf" strokeWidth="3" fill="none"/></>}
              <circle cx={x} cy={y} r={current===point ? 6 : 2} fill={current===point ? 'white' : '#55ddaf'}/>
            </g>;
          })}
        </svg>
        {points.map(p=><button key={p.date} title={label(p)} aria-label={label(p)} aria-pressed={current===p}
          onClick={()=>select(p.date)} onMouseEnter={()=>select(p.date)} onFocus={()=>select(p.date)}>
          {period==='month'?p.date.slice(5,7):p.date.slice(8)}
        </button>)}
      </div></div>
      <p className={compact ? "sr-only" : "mt-2 text-xs text-[var(--muted)]"}>По накопленным замерам · {trafficTimezone} · {period==='week'?'Подписаны числа понедельников':period==='month'?'Номер месяца':'День месяца'}</p>
    </>}
  </section>;
}
