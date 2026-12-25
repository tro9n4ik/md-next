import { ArrowDownLeft, ArrowUpRight, ChevronDown, Gauge, RefreshCw } from 'lucide-react';
import { formatChannelSpeed } from '../utils/channelSpeed';
import { note, type Controls, type Result } from '../utils/useNodeSpeed';

const date = (at:number) => new Date(at*1000).toLocaleString('ru-RU',{dateStyle:'short',timeStyle:'short'});

export function SpeedControls({speed}:{speed:Controls}) {
  return <section className="panel-box mb-4" aria-label="Замеры скорости">
    <div className="flex flex-wrap items-center gap-3">
      <Gauge size={18}/><strong className="mr-auto">Скорость между панелью и узлами</strong>
      <label className="flex flex-wrap items-center gap-2 text-sm">Ежедневно, UTC
        <select className="ui-input !w-auto" disabled={!speed.data||speed.saving} value={speed.data?.hour??''}
          onChange={e=>speed.setHour(e.target.value===''?null:Number(e.target.value))}>
          <option value="">Выключено</option>
          {Array.from({length:24},(_,h)=><option key={h} value={h}>{String(h).padStart(2,'0')}:00</option>)}
        </select>
      </label>
      <button type="button" className="ui-button ui-button-secondary" disabled={speed.busy} onClick={()=>speed.start()}>
        {speed.pending.length?'Осталось узлов · '+speed.pending.length:'Проверить все'}
      </button>
    </div>
    <details className="mt-2 text-sm">
      <summary className="cursor-pointer">Как подготовить серверы</summary>
      <p>С версии 3.0.5 установщик добавляет iperf3 на новую панель и новые узлы. Служба узла слушает только 127.0.0.1:40003. Открывать порт в интернете не нужно.</p>
      <p>При обновлении с версии 3.0.5 и более ранних версий панель устанавливает клиент в фоне. Если он не появился, выполните первую команду от root из каталога MD-Next. На старые узлы скопируйте scripts/node-speed.sh и выполните вторую команду. Скрипт сохранит копию старой конфигурации перед изменением правила и перезапустит Xray на узле. Возможен короткий разрыв VPN. Повторная регистрация не нужна.</p>
      <pre className="whitespace-pre-wrap break-all">bash scripts/node-speed.sh panel{'\n'}bash node-speed.sh node</pre>
      <p>Измеряется TCP через Xray. Задержка, джиттер и потери — по пяти отдельным ICMP-запросам. {note}</p>
    </details>
    {speed.error && <p role="alert">{speed.error.message}</p>}
  </section>;
}

export function SpeedCard({id,speed,enabled}:{id:number;speed:Controls;enabled:boolean}) {
  const history=speed.data?.history[id]??[];
  const latest=history.at(-1);
  const results=history.filter((h):h is Result=>'to_node' in h);
  const peak=Math.max(1,...results.flatMap(h=>[h.to_node,h.to_panel]));
  const position=speed.pending.indexOf(id);
  const quality = (value?:number, unit='мс') => value==null?'—':value.toLocaleString('ru-RU',{maximumFractionDigits:1})+' '+unit;
  return <section className="node-test" aria-label="Замер скорости">
    <div className="node-test-head">
      <div><strong>Скорость TCP</strong><small>Xray{latest && ' · '+date(latest.at)}</small></div>
      <button type="button" className="panel-action" disabled={!enabled||speed.busy} onClick={()=>speed.start(id)}>
        <RefreshCw size={15} aria-hidden="true"/>
        {position===0?'Идёт замер…':position>0?'В очереди':latest?'Повторить':'Проверить скорость'}
      </button>
    </div>
    {latest && ('error' in latest ? <p role="status">{latest.error}</p> : <>
      <div className="node-rates">
        <div><span><ArrowUpRight size={17}/>Панель → узел</span><strong>{formatChannelSpeed(latest.to_node)}</strong></div>
        <div><span><ArrowDownLeft size={17}/>Узел → панель</span><strong>{formatChannelSpeed(latest.to_panel)}</strong></div>
      </div>
      <dl className="node-quality" title="По пяти ICMP-запросам во время последнего теста">
        <div><dt>Пинг</dt><dd>{quality(latest.rtt)}</dd></div>
        <div><dt>Джиттер</dt><dd>{quality(latest.jitter)}</dd></div>
        <div><dt>Потери</dt><dd>{quality(latest.loss,'%')}</dd></div>
      </dl>
      {latest.warning && <p>Скорость упала более чем на 30% с прошлого замера.</p>}
    </>)}
    {history.length>0 && <details>
      <summary>История замеров · {history.length}<ChevronDown size={16}/></summary>
      <div className="max-h-56 overflow-y-auto">
        {[...history].reverse().map(h=><div key={h.at} className="py-2">
          <small className="block mb-1">{date(h.at)}</small>
          {'error' in h?h.error:([['К узлу',h.to_node],['К панели',h.to_panel]] as const).map(([label,value],i)=>
            <div key={label}>{label} · {formatChannelSpeed(value)}
              <div className={i?'h-1 bg-sky-500':'h-1 bg-emerald-500'} style={{width:value/peak*100+'%'}}/>
            </div>)}
        </div>)}
      </div>
    </details>}
  </section>;
}
