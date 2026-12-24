import type { ReactNode } from 'react';
import { SlidersHorizontal } from 'lucide-react';

type Props = {
  icon: ReactNode;
  title: string;
  subtitle?: string;
  control?: ReactNode;
  facts: [string, ReactNode][];
  children?: ReactNode;
  meter?: number | null;
  onConfigure?: () => void;
};

export default function PanelCard({icon,title,subtitle,control,facts,children,onConfigure,meter}: Props) {
  return <article className="panel-box">
    <div className="panel-top">
      <span className="panel-symbol">{icon}</span>
      <div><h3>{title}</h3>{subtitle && <small>{subtitle}</small>}</div>
      {control}
    </div>
    <dl>{facts.map(([key,value]) => <div key={key} className="panel-pair">
      <dt>{key}</dt><dd>{value || (value === 0 ? 0 : '—')}</dd>
    </div>)}</dl>
    {meter != null && <div className="channel-load"><span>Доступность</span><span>{meter} %</span><div><i style={{width:Math.max(0,Math.min(meter,100))+'%'}}/></div></div>}
    {(children || onConfigure) && <footer>
      {onConfigure && <button type="button" className="panel-action" aria-label={'Настроить '+title} onClick={onConfigure}><SlidersHorizontal size={17}/>Настроить</button>}
      {children}
    </footer>}
  </article>;
}
