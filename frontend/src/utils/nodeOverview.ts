import { useQuery } from '@tanstack/react-query';
import { request } from './operations';

export const base = '/api/v1/node-insights';
export type Slot = {node_id:number; start:string; end:string};
export type Policy = {recover_warp:boolean; smart:boolean; preflight:boolean; warp_ids:number[]; capacity:Record<number,number>; schedule:Slot[]};
export type Warp = {ok:boolean; ip?:string; country?:string; at:number};
export type NodeInfo = {probe?:string; id:number; name:string; country?:string; geo:{country?:string;city?:string;asn?:number;provider?:string}; warp?:Warp};
export type Change = {at:string; previous:number|null; target:number|null; reason:string};
export type Plan = {enabled:boolean;hour:number;keep:number;last?:{at:number;ok:boolean}};
export type Overview = {nodes:NodeInfo[]; policy:Policy; changes:Change[]; mode:string; backup:Plan};

export function useOverview() {
  return useQuery({queryKey:['node-insights'],queryFn:()=>request<Overview>(base),refetchInterval:60000});
}
