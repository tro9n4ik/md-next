import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiFetch } from '../utils/api';
import { useConfirm } from '../contexts/ConfirmationContext';
import { type Routes, type State, useServiceRoutes, queryKey, url } from '../utils/serviceRoutes';

type NodeOption = { id:number; name:string; is_enabled:boolean };

export function useWarpRoutes(onApplied:()=>void) {
  const confirm = useConfirm();
  const client = useQueryClient();
  const query = useServiceRoutes();
  const nodes = useQuery<NodeOption[]>({
    queryKey: ['nodes'],
    queryFn: async () => {
      const response = await apiFetch('/api/v1/nodes');
      if (!response.ok) throw new Error('Не удалось загрузить список узлов');
      const data = await response.json();
      return Array.isArray(data) ? data : data.nodes || [];
    },
  });
  const save = useMutation({
    mutationFn:async (body:{previous:Routes; changes:Routes}) => {
      const res = await apiFetch(url,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
      const result = await res.json();
      if (!res.ok) throw new Error(typeof result.detail === 'string' ? result.detail : 'Не удалось сохранить маршруты');
      return result as State;
    },
    onSuccess:data => {
      client.setQueryData(queryKey,data);
      onApplied();
    },
  });
  const options = [
    {id:'auto', name:'По общим правилам', disabled:false},
    {id:'warp', name:'WARP активного узла', disabled:!query.data?.warp},
    {id:'direct', name:'Напрямую с сервера', disabled:false},
    ...(nodes.data ?? []).map(n=>({id:'node-'+n.id, name:'Узел · '+n.name, disabled:!n.is_enabled})),
  ];
  async function change(key:string, title:string, value:string) {
    const option = options.find(o=>o.id===value);
    if (!query.data || !option || option.disabled || save.isPending) return;
    if (await confirm({title:'Изменить выход для сервиса?', tone:'warning', confirmText:'Применить',
      description:title+' → '+option.name+'. Применятся также сохранённые правила. Соединения могут ненадолго прерваться.'})) {
      save.mutate({previous:query.data.routes, changes:{[key]:value}});
    }
  }
  return {query, nodes, options, change, save};
}
