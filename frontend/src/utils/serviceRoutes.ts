import { useQuery } from '@tanstack/react-query';
import { apiFetch } from './api';

export type Routes = Record<string,string>;
export type State = { routes: Routes; warp: boolean; services: { key:string; title:string; domains:string[] }[] };
export const url = '/api/v1/routing/services';
export const queryKey = ['serviceRoutes'];
export function useServiceRoutes() {
  return useQuery<State>({queryKey, queryFn:async () => {
    const response = await apiFetch(url);
    if (!response.ok) throw new Error('Не удалось загрузить маршруты сервисов');
    return response.json();
  }});
}
