import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useConfirm } from '../contexts/ConfirmationContext';
import { request } from '../utils/operations';
import { base } from '../utils/nodeOverview';

export type Result = {at:number; to_node:number; to_panel:number; rtt?:number; jitter?:number; loss?:number; warning:boolean};
type RecordItem = Result | {at:number; error:string};
type Status = {pending:number[]; hour:number|null; history:Record<number, RecordItem[]>};
const endpoint = base+'/speed';
const queryKey = ['node-speed'];
export const note = 'Тест займёт канал на 3 секунды в каждую сторону. На скорости 1 Гбит/с это около 750 МБ на узел. VPN может временно замедлиться.';
export function useNodeSpeed() {
  const confirm = useConfirm();
  const client = useQueryClient();
  const status = useQuery({queryKey,queryFn:()=>request<Status>(endpoint),
    refetchInterval:q=>q.state.data?.pending.length ? 2000 : 30000});
  const run = useMutation({
    mutationFn:(id?:number)=>request<{pending:number[]}>(endpoint+(id?'?node_id='+id:''),{}),
    onSuccess:({pending})=>client.setQueryData<Status>(queryKey,old=>old && {...old,pending}),
    onSettled:()=>client.invalidateQueries({queryKey})
  });
  const schedule = useMutation({
    mutationFn:(hour:number|null)=>request(endpoint,{hour},'PUT'),
    onSuccess:()=>client.invalidateQueries({queryKey})
  });
  async function start(id?:number) {
    if(await confirm({title:id?'Проверить скорость узла?':'Проверить все включённые узлы по очереди?',description:note,confirmText:'Запустить',tone:'warning'})) run.mutate(id);
  }
  async function setHour(hour:number|null) {
    if(hour===null || await confirm({title:'Проверять все узлы ежедневно?',description:note,confirmText:'Включить',tone:'warning'})) schedule.mutate(hour);
  }
  const pending=status.data?.pending??[];
  return {start,setHour,pending,data:status.data,busy:!status.data||run.isPending||!!pending.length,
    saving:schedule.isPending,error:status.error||run.error||schedule.error};
}

export type Controls = ReturnType<typeof useNodeSpeed>;

export function recentSpeed(history:RecordItem[]) {
  return history.findLast((h):h is Result=>'to_node' in h && h.at>=Date.now()/1000-7*86400);
}
