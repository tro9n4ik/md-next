import PanelCard from '../components/ui/PanelCard';
import Drawer from '../components/ui/Drawer';
import { useConfirm } from '../contexts/ConfirmationContext';
import { useState } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';
import { Send, Copy, Download, RefreshCw, Network, ShieldCheck, Globe, Cable, Cloud, Shield, KeyRound, Braces, Code, CheckCircle2, CirclePause, CircleAlert, CircleHelp } from 'lucide-react';
import { request } from '../utils/operations';
import PageLayout from '../components/ui/PageLayout';

type Changes = {version:string;title:string;sections:{title:string;items:string[]}[]};
function ChangesList({changes}:{changes:Changes[]}){return <div className="space-y-4">{changes.map((release,i)=><section key={i}><h4 className="font-semibold text-sm">{release.version && `Версия ${release.version} · `}{release.title}</h4>{release.sections.map((section,j)=><div key={j} className="mt-3"><p className="text-xs font-medium text-neutral-500">{section.title}</p><ul className="mt-1 list-disc space-y-1 pl-5 text-sm text-neutral-600">{section.items.map((item,k)=><li key={k}>{item}</li>)}</ul></div>)}</section>)}</div>}
type Job = { phase: string; message: string; commit?: string; backup?: string; finished_at?: number; failure?: {code: string; title: string; hint: string; stage: string} };
type Status = { changes?:Changes[]; installed: { version: string; commit: string }; job: Job; can_install: boolean };
type Candidate = { changes?:Changes[];changelog_url?:string; commit: string; summary: string; available: boolean; ready: boolean; signature_verified: boolean; published_at: string; relation: string; identity_notice?: string };
type Component = { key: string; name: string; version: string | null; status: string; description: string };
const componentStates: Record<string, string> = { running: 'Работает', stopped: 'Остановлен', failed: 'Ошибка службы', starting: 'Запускается', stopping: 'Останавливается', installed: 'Установлен', not_installed: 'Не установлен', unknown: 'Статус недоступен' };
const componentIcons = { mtproto: Send, xray: Network, adguard: ShieldCheck, nginx: Globe, awg: Cable, warp: Cloud, fail2ban: Shield, certbot: KeyRound, node: Braces, python: Code };
const busyPhases = ['queued', 'preparing', 'backup', 'installing', 'checking', 'rolling_back'];

export default function UpdatePage() {
  const confirm = useConfirm();
  const [candidate, setCandidate] = useState<Candidate | null>(null);
  const [notice, setNotice] = useState('');
  const [startedHere, setStartedHere] = useState(false);
  const status = useQuery<Status>({ queryKey: ['panel-update'], queryFn: () => request('/api/v1/system/updates'), refetchInterval: query => busyPhases.includes(query.state.data?.job.phase || '') ? 3000 : 15000, retry: 1 });
  const components = useQuery<{ components: Component[] }>({ queryKey: ['update-components'], queryFn: () => request('/api/v1/system/updates/components'), staleTime: 60000, retry: 1, refetchOnWindowFocus: false });
  const busy = busyPhases.includes(status.data?.job.phase || '');
  const check = useMutation({ mutationFn: () => request<Candidate>('/api/v1/system/updates/check', {}), onSuccess: data => { setCandidate(data); setNotice(''); }, onError: error => { setCandidate(null); setNotice(error.message); } });
  const install = useMutation({ mutationFn: () => request<Job>('/api/v1/system/updates/install', { commit: candidate?.commit, confirm: true }), onSuccess: () => { setStartedHere(true); setCandidate(null); setNotice(''); status.refetch(); }, onError: error => setNotice(error.message) });
  const [open,setOpen]=useState(false);
  return <PageLayout embedded title="Обновление панели" description="Проверка сборок и состояние установленных компонентов" icon={RefreshCw} actions={<button className="ui-button ui-button-primary" disabled={busy || check.isPending || install.isPending} onClick={()=>{setOpen(true);check.mutate();}}><RefreshCw size={16}/>Проверить обновления</button>}>
    <div className="panel-grid"><PanelCard title="Версия панели" subtitle="Обновление панели" icon={<RefreshCw/>}
      facts={[['Установлена',status.data?.installed.version],['Сборка',status.data?.installed.commit?.slice(0,7)],['Проверка',busy?'Идёт обновление':candidate?.available?'Есть обновление':candidate?.relation==='identical'?'Актуальная версия':'—']]}
      onConfigure={()=>setOpen(true)}/></div>
    <Drawer open={open} title="Обновление панели" onClose={()=>setOpen(false)}>
    <section className="ui-card ui-panel space-y-4">
      <h3 className="ui-card-title">Установленная сборка</h3>
      <p className="text-sm text-neutral-600">Установлена версия {status.data?.installed.version || '…'}{status.data?.installed.commit && <> · <code>{status.data.installed.commit.slice(0, 7)}</code></>}.</p>
      {status.data?.job.failure && !busy && <section role="alert" className="rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-900"><div className="flex items-start gap-3"><CircleAlert size={20} className="mt-0.5 shrink-0" /><div><h3 className="font-semibold">Обновление не удалось: {status.data.job.failure.title.toLocaleLowerCase('ru-RU')}</h3><p className="mt-1 text-xs">Этап: {status.data.job.failure.stage}</p><p className="mt-3 leading-6">{status.data.job.failure.hint}</p><p className="mt-2 leading-6">{status.data.job.message}</p></div></div></section>}
      <button className="ui-button ui-button-secondary" disabled={busy || check.isPending || install.isPending} onClick={() => check.mutate()}><RefreshCw size={16} />{check.isPending ? 'Проверяем…' : 'Проверить обновления'}</button>
      {candidate && <div className="rounded-xl bg-neutral-50 p-4 space-y-2"><p className="font-medium">{candidate.available ? 'Доступна новая сборка' : candidate.relation === 'identical' ? 'Установлена актуальная сборка' : candidate.relation === 'behind' ? 'Установленная сборка новее main' : candidate.relation === 'diverged' ? 'Установленная сборка находится в другой ветке' : 'Не удалось определить установленную сборку'} · {candidate.commit.slice(0, 7)}</p><p className="text-sm text-neutral-600">{candidate.summary}</p>{candidate.identity_notice && <p className="text-sm text-neutral-600">{candidate.identity_notice}</p>}{candidate.available && !candidate.ready && <p className="text-sm text-amber-700">{candidate.signature_verified ? 'Сборка ещё не прошла все проверки. Обновление станет доступно после их завершения.' : 'Подпись этой сборки не подтверждена GitHub. Установка заблокирована.'}</p>}</div>}
      {candidate?.available && <section className="border-t border-neutral-200 pt-4 space-y-3"><h3 className="font-semibold">Что изменится после обновления</h3>{candidate.changes?.length ? <ChangesList changes={candidate.changes}/> : <p className="text-sm text-neutral-500">Подробный список изменений для этой сборки не опубликован.</p>}{candidate.changelog_url && <a className="text-sm text-emerald-600" href={candidate.changelog_url} target="_blank" rel="noreferrer">Полная история изменений на GitHub</a>}</section>}
      {!candidate?.available && !!status.data?.changes?.length && <details className="border-t border-neutral-200 pt-4"><summary className="cursor-pointer text-sm font-medium">Изменения установленной версии</summary><div className="mt-4"><ChangesList changes={status.data.changes}/></div></details>}
      <section className="border-t border-neutral-200 pt-4 text-sm text-neutral-500"><h3 className="font-medium">Как проходит обновление</h3>
      <p className="mt-3 leading-6">Сначала будут подготовлены зависимости и интерфейс, затем сохранены файлы панели, база, .env и конфигурации VPN. Если миграция или запуск новой панели завершатся ошибкой, предыдущее состояние восстановится автоматически. Копия остаётся на сервере; сохраните важные данные также на другом устройстве.</p></section>
      <p className="text-xs text-neutral-500">Перед установкой будет создана резервная копия. Панель кратковременно перезапустится.</p>
      <button className="ui-button ui-button-primary" disabled={busy || install.isPending || !status.data?.can_install || !candidate?.available || !candidate.ready} onClick={async () => { if (await confirm({ title: 'Обновить панель?', description: 'Будет создана резервная копия. Панель кратковременно перезапустится; при ошибке будет выполнен откат.', confirmText: 'Обновить панель', tone: 'warning' })) install.mutate(); }}><Download size={16} />{busy || install.isPending ? 'Обновление выполняется…' : 'Обновить панель'}</button>
      {status.data && !status.data.can_install && <p className="text-sm text-neutral-500">Установка обновлений доступна на серверной панели.</p>}
      {(notice || busy || startedHere) && <div role="status" aria-live="polite" className="text-sm text-neutral-600">{notice || status.data?.job.message}</div>}
      {status.error && <p className="text-sm text-amber-700">{busy ? 'Ожидаем возвращения панели после перезапуска…' : status.error.message}</p>}
      {status.data && !busy && !startedHere && status.data.job.phase !== 'idle' && <section className="border-t border-neutral-200 pt-4 text-sm text-neutral-500"><h3 className="font-medium">Предыдущее обновление{status.data.job.finished_at ? ' · ' + new Date(status.data.job.finished_at * 1000).toLocaleString('ru-RU') : ''}</h3><p className="mt-2">{status.data.job.message}</p>{status.data.job.backup && <code className="break-all">{status.data.job.backup}</code>}</section>}
      {(busy || startedHere) && status.data?.job.backup && <div className="rounded-xl bg-neutral-50 p-3 text-sm"><p className="text-neutral-600">Резервная копия обновления</p><code className="break-all">{status.data.job.backup}</code><button aria-label="Скопировать путь копии" className="ui-button ui-button-secondary mt-2" onClick={() => navigator.clipboard.writeText(status.data!.job.backup!).then(() => setNotice('Путь копии скопирован.')).catch(() => setNotice('Скопируйте путь вручную.'))}><Copy size={15} />Скопировать путь</button></div>}
      {startedHere && status.data?.job.phase === 'success' && <button className="ui-button ui-button-secondary" onClick={() => window.location.reload()}>Открыть обновлённую панель</button>}
    </section>
    <section className="ui-card ui-panel">
      <h3 className="ui-card-title">Компоненты сервера{components.isError && <span className="ml-3 text-xs text-amber-700">Статусы недоступны</span>}</h3>
      <div className="mt-5 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm font-medium">Состояние сервисов</p>
        <button className="ui-button ui-button-secondary" disabled={components.isFetching} onClick={() => components.refetch()}><RefreshCw size={16} />{components.isFetching ? 'Проверяем…' : 'Обновить статусы'}</button>
      </div>
      <p className="text-xs text-neutral-500">Версии и состояние сервисов панели. Отдельные ноды здесь не проверяются.</p>
      {components.isPending && <p role="status" className="text-sm text-neutral-500">Получаем версии сервисов…</p>}
      {components.error && <p role="alert" className="text-sm text-amber-700">Не удалось получить статусы. Повторите проверку.</p>}
      <div className="overflow-x-auto">
        <ul className="record-grid">
          {components.data?.components.map(component => {
            const Icon = componentIcons[component.key as keyof typeof componentIcons] || Code;
            const healthy = ['running', 'installed'].includes(component.status);
            const warning = ['failed', 'unknown'].includes(component.status);
            const StatusIcon = healthy ? CheckCircle2 : warning ? CircleAlert : component.status === 'not_installed' ? CircleHelp : CirclePause;
            const label = componentStates[component.status] || 'Статус недоступен';
            return <li key={component.key} className="record-card flex items-center gap-3" title={component.description}>
              <Icon size={20} aria-hidden="true" className="shrink-0 text-neutral-500" />
              <span className="min-w-0 flex-1 truncate text-sm font-medium">{component.name}</span>
              <code className="max-w-[40%] break-all text-xs text-neutral-600">{component.version || (component.status === 'not_installed' ? '—' : 'Версия неизвестна')}</code>
              <span role="img" aria-label={label} title={label} className={healthy ? 'shrink-0 text-emerald-700' : warning ? 'shrink-0 text-amber-700' : 'shrink-0 text-neutral-500'}><StatusIcon size={19} aria-hidden="true" /></span>
            </li>;
          })}
        </ul>
      </div>
      {components.dataUpdatedAt > 0 && <p className="text-xs text-neutral-500">Последняя проверка: {new Date(components.dataUpdatedAt).toLocaleTimeString('ru-RU')}</p>}
      </div>
    </section>
    </Drawer>
  </PageLayout>;
}
