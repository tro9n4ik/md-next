import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import TrafficHistory from '../components/TrafficHistory';
import { request } from '../utils/operations';
import { formatBytes } from '../utils/ru';

type Usage = { id: number; name: string; monthly_traffic_used: number };

export default function TrafficPage() {
  const clients = useQuery({queryKey: ['traffic-clients'], queryFn: () =>
    request<Usage[]>('/api/v1/clients'),
    select: rows => [...rows].sort((a,b) => b.monthly_traffic_used - a.monthly_traffic_used), refetchInterval: 30000});
  return <div className="page-layout page-content">
    <h1>Трафик</h1>
    <TrafficHistory compact />
    <section className="ui-card ui-panel">
      <h2 className="ui-card-title">Расход клиентов за месяц</h2>
      {clients.isPending && <p>Загрузка…</p>}
      {clients.isError && <p role="alert">Не удалось загрузить расход клиентов</p>}
      {!clients.data?.length && clients.isSuccess && <p>Пока нет клиентов</p>}
      {clients.data?.map(c => <Link className="panel-pair" key={c.id} to={`/clients/${c.id}/access`}>
        <span>{c.name}</span><strong>{formatBytes(c.monthly_traffic_used)}</strong>
      </Link>)}
    </section>
  </div>;
}
