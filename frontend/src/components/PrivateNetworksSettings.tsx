import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { Network } from 'lucide-react';
import { useCurrentUser } from '../contexts/AuthContext';
import { request } from '../utils/operations';
import Switch from './ui/Switch';
type Feature={enabled:boolean;configured:boolean;compatibility:string};
export default function PrivateNetworksSettings(){
  const user=useCurrentUser();const owner=user.role==='admin'&&user.username==='admin';const cache=useQueryClient();
  const query=useQuery({queryKey:['privateNetworksFeature'],enabled:owner,queryFn:()=>request<Feature>('/api/v1/private-networks/feature')});
  const update=useMutation({mutationFn:(enabled:boolean)=>request<Feature>('/api/v1/private-networks/feature',{enabled},'PUT'),onSuccess:data=>{cache.setQueryData(['privateNetworksFeature'],data);cache.invalidateQueries({queryKey:['privateNetworks']});}});
  if(!owner)return null;
  return <section className="ui-card ui-panel space-y-3"><div className="flex items-center justify-between gap-4"><div><h2 className="ui-card-title flex items-center gap-2"><Network size={18}/>Приватные сети</h2><p className="mt-1 text-sm text-neutral-500">Доступ к домашним устройствам через VPN. По умолчанию выключено.</p></div><Switch label="Включить приватные сети" checked={!!query.data?.enabled} disabled={!query.data||update.isPending} onChange={value=>update.mutate(value)}/></div><p className="text-xs text-neutral-500">Экспериментально: агент протестирован только на Synology/XPEnology, DSM 7.2.2, x86-64. Другие системы не проверены.</p>{query.data?.enabled&&<Link className="ui-button ui-button-secondary" to="/private-networks">Открыть приватные сети</Link>}{(query.error||update.error)&&<p role="alert" className="text-sm text-red-600">{(query.error||update.error)?.message}</p>}</section>;
}
