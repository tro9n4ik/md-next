import { useWarpRoutes } from '../components/ServiceRoutes';
import { useConfirm } from '../contexts/ConfirmationContext';
import Drawer from '../components/ui/Drawer';
import { base, useOverview } from '../utils/nodeOverview';
import { request as nodeRequest } from '../utils/operations';
import { WarpNodes, type Result } from '../components/NodeInsights';
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { Cloud, Loader2, Sparkles, ArrowRight, RefreshCw, Globe, Server, ShieldCheck, Network, ChevronRight, Activity, CircleHelp, Gamepad2, Bot, PlayCircle } from 'lucide-react';
import Switch from '../components/ui/Switch';
import WarpUplinkCard from '../components/WarpUplinkCard';
import { apiFetch } from '../utils/api';
interface WarpPreset { key: string; title: string; description: string; domains: string[]; state: {total: number; missing: number; extra: number} }
interface GeminiMonitorState {
  enabled: boolean; node_id: number | null; node_name: string;
  result: {status?: string; message?: string; checked_at?: number; ip?: string; country?: string; warp?: string; google_country?: string; google_country_source?: string; google_region_message?: string; gemini_status?: string; rotation_note?: string};
}
async function request(path: string, method = 'GET', body?: unknown) {
  const res = await apiFetch('/api/v1/warp/' + path, {method, ...(body ? {headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)} : {})});
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || 'Не удалось выполнить запрос');
  return data;
}
export default function WarpPage() {
  const client = useQueryClient();
  const confirm = useConfirm();
  const [rotation, setRotation] = useState<{target:string; oldIp:string; newIp:string; changed:boolean} | null>(null);
  const [selectedOnly,setSelectedOnly] = useState(false);
  const [notice, setNotice] = useState('');
  const [testResult, setTestResult] = useState<{target: string; trace: {ip: string; country: string; warp: string}} | null>(null);
  const status = useQuery<{enabled: boolean; paused?: boolean; ipv4_only: boolean; controls_ready: boolean; node_id: number | null; name: string; instruction?: string}>({queryKey: ['warp-status'], queryFn: () => request('status'), refetchInterval: 15000});
  const routes = useWarpRoutes(() => {
    setNotice('Выход для сервиса изменён');
    void client.invalidateQueries({queryKey: ['routing_rules']});
    void client.invalidateQueries({queryKey: ['warp-gemini-monitor']});
  });
  const serviceRoutes = routes.query;
  const presets = useQuery<{presets: WarpPreset[]}>({queryKey: ['warp-presets'], queryFn: () => request('presets')});
  const gemini = useQuery<GeminiMonitorState>({queryKey: ['warp-gemini-monitor'], queryFn: () => request('gemini/monitor'), refetchInterval: 15000});
  const refresh = () => { void serviceRoutes.refetch(); client.invalidateQueries({queryKey: ['warp-status']}); client.invalidateQueries({queryKey: ['warp-presets']}); client.invalidateQueries({queryKey: ['warp-gemini-monitor']}); client.invalidateQueries({queryKey: ['warp-uplink']}); client.invalidateQueries({queryKey: ['routing_rules']}); };
  const target = `${status.data?.node_id}:${status.data?.ipv4_only}:${status.data?.enabled}`;
  const exitResult = testResult?.target === target ? testResult.trace : null;
  const toggle = useMutation({mutationFn: (enabled: boolean) => request('usage', 'PUT', {usage: enabled ? 'rules' : 'off'}), onSuccess: () => {setNotice('Настройки сохранены'); setTestResult(null); refresh();}, onError: (error: Error) => setNotice(error.message)});
  const presetMutation = useMutation({mutationFn: ({key, action}: {key: string; action: string}) => request('presets/' + action, 'POST', {key}), onSuccess: (_,change) => {setNotice((presets.data?.presets.find(p=>p.key===change.key)?.title || 'Пресет') + (change.action==='apply'?' · выбран':' · отключён')); refresh();}, onError: (error: Error) => setNotice(error.message)});
  const test = useMutation({mutationFn: async () => {setTestResult(null); const trace = await request('test', 'POST'); return {target, trace};}, onSuccess: data => {setTestResult(data); setNotice('');}, onError: (error: Error) => setNotice(error.message)});
  const ipv4 = useMutation({mutationFn: (ipv4_only: boolean) => request('ipv4', 'PUT', {ipv4_only}), onSuccess: () => {setNotice('Режим адресов сохранён для всех нод'); setTestResult(null); refresh();}, onError: (error: Error) => setNotice(error.message)});
  const rotate = useMutation({
    mutationFn: async (expected: string) => {
      const current = await status.refetch();
      if (current.isError || !current.data?.controls_ready || !current.data.node_id || expected !== `${current.data.node_id}:${current.data.ipv4_only}:${current.data.enabled}`)
        throw new Error('Узел изменился или недоступен. Проверьте выход и повторите действие.');
      return request('rotate-ip', 'POST');
    },
    onMutate:()=>{region.reset();setNotice('');setTestResult(null);setRotation(null);},
    onSuccess:(data,expected)=>{
      setRotation({target:expected,oldIp:data.old_ip,newIp:data.new_ip,changed:data.changed});
      refresh();
      void client.invalidateQueries({queryKey:['node-insights']});
    },
    onError:(error:Error)=>setNotice(error.message),
  });
  const geminiToggle = useMutation({mutationFn: (enabled: boolean) => request('gemini/monitor', 'PUT', {enabled}), onSuccess: data => {client.setQueryData(['warp-gemini-monitor'], data); setNotice('Автопроверка Gemini ' + (data.enabled ? 'включена' : 'выключена'));}, onError: (error: Error) => setNotice(error.message)});
  const geminiCheck = useMutation({mutationFn: () => request('gemini/check', 'POST'), onSuccess: async () => {setNotice(''); await client.invalidateQueries({queryKey: ['warp-gemini-monitor']});}, onError: (error: Error) => setNotice(error.message)});
  const preference = serviceRoutes.data?.youtube_ru;
  const preferred = preference != null;
  const regionalNode = routes.nodes.data?.find(n=>n.id===preference?.node_id);
  const preferRussia = useMutation({
    mutationFn: (enabled:boolean) => request('youtube/preference','PUT',{enabled}),
    onSettled: async () => { await serviceRoutes.refetch(); },
  });
  const region = useMutation({
    mutationFn: async () => {
      const data = await request('youtube/region', 'POST');
      if (data.node_id !== status.data?.node_id) throw new Error('Активный узел изменился. Повторите проверку.');
      return { target, checkedAt:Date.now(), code:data.google_country as string | null };
    },
  });
  const busy = preferRussia.isPending || routes.save.isPending || region.isPending || toggle.isPending || presetMutation.isPending || test.isPending || ipv4.isPending || rotate.isPending || geminiToggle.isPending || geminiCheck.isPending;
  const assigned = serviceRoutes.data?.routes;
  const usesWarp = (preset:WarpPreset) => preset.key==='youtube' && preferred ? !!preference?.node_id && !!serviceRoutes.data?.warp : assigned?.[preset.key] ? assigned[preset.key]==='warp' : preset.state.total > 0;
  const youtube = serviceRoutes.data?.services.find(service=>service.key==='youtube');
  const allPresets: WarpPreset[] = presets.data?.presets.slice() ?? [];
  if (youtube) allPresets.unshift({...youtube, description:'', state:{total:0,missing:0,extra:0}});
  const enabledCount = allPresets.filter(usesWarp).length;
  const result = gemini.data?.result;
  const countryCode = result?.country?.toUpperCase();
  const countryName = countryCode && /^[A-Z]{2}$/.test(countryCode)
    ? new Intl.DisplayNames(['ru'], {type: 'region'}).of(countryCode) : undefined;
  const googleCode = result?.google_country?.toUpperCase();
  const googleName = googleCode && /^[A-Z]{2}$/.test(googleCode) ? new Intl.DisplayNames(['ru'], {type: 'region'}).of(googleCode) : undefined;
  const regionChecked = result?.status === 'page_loaded' && !!googleName && googleCode !== 'RU' && ['on', 'plus'].includes(result?.warp || '');
  const resultTitle = result?.status === 'google_region_ru' ? 'Google определяет выход как РФ' : result?.status === 'region_blocked' ? 'Региональный отказ Gemini'
    : result?.status === 'page_loaded' ? regionChecked ? `Регион Google: ${googleCode} · регионального отказа Gemini нет` : 'Страница Gemini открылась · регион Google не определён' : 'Результат проверки не определён';
  const resultBorder = result?.status === 'region_blocked' ? 'border-red-600' : regionChecked ? 'warp-region-checked' : 'border-amber-500';
  const overview=useOverview();
  const checkAll=useMutation({mutationFn:async()=>{
    const results:Record<number,Result>={};
    const failed:string[]=[];
    // На сервере диагностика узлов выполняется последовательно.
    for(const node of overview.data?.nodes ?? []){
      try { results[node.id]=await nodeRequest<Result>(base+'/'+node.id+'/check',{},'POST'); }
      catch { failed.push(node.name); }
    }
    return {results,failed};
  }});
  const [presetFilter, setPresetFilter] = useState('');
  const services = allPresets.filter(preset =>
    (!selectedOnly || usesWarp(preset)) &&
    [preset.title,...preset.domains].join(' ').toLowerCase().includes(presetFilter.trim().toLowerCase()));
  const lastChange = rotation?.target === target ? rotation : null;
  const cached = overview.data?.nodes.find(node=>node.id === status.data?.node_id)?.warp;
  const cachedIp = cached?.ok && !rotate.isPending && !rotate.isError ? cached.ip : null;
  const address = exitResult?.ip || lastChange?.newIp || cachedIp;
  const canRotate = !!status.data?.node_id && status.data.controls_ready && !status.isError;
  const changeIp = async () => {
    if (!canRotate || busy || checkAll.isPending) return;
    if (await confirm({title:'Сменить IP WARP?', tone:'warning', confirmText:'Переподключить',
      description:`Узел «${status.data?.name}». Соединения через WARP могут прерваться. Cloudflare может сохранить прежний IP. Регистрация останется прежней.`})) rotate.mutate(target);
  };

  const [tools,setTools]=useState(false);
  return <div className="page-layout warp-page">
    <header className="dashboard-heading"><div><div className="dashboard-eyebrow">ОТДЕЛЬНЫЙ ВЫХОД ДЛЯ ВАШИХ СЕРВИСОВ</div><h1>WARP</h1></div><div className="page-actions"><button className="ui-button ui-button-secondary" onClick={()=>setTools(true)}>Дополнительно</button><button className="ui-button ui-button-primary" disabled={busy || checkAll.isPending || !overview.data?.nodes.length} onClick={()=>{setTestResult(null);refresh();checkAll.mutate()}}><RefreshCw size={16}/>{checkAll.isPending?'Проверяем…':'Проверить все'}</button></div></header>

    {!!checkAll.data?.failed.length && <p role="status">Не удалось проверить узлы {checkAll.data.failed.join(', ')}</p>}


    <section data-autosave className="ui-card warp-hero">
      <div className="warp-hero-heading"><div className="warp-hero-identity"><span className="warp-cloud-icon"><Cloud size={30} strokeWidth={1.6} /></span><div><div className="warp-brand-label">CLOUDFLARE WARP</div><h2>{status.isError ? 'Состояние недоступно' : status.isPending ? 'Загрузка WARP…' : status.data?.paused ? 'WARP приостановлен' : status.data?.enabled ? 'WARP включён' : 'WARP выключен'}</h2><p>{status.data?.paused ? 'Прямой выход · пресеты WARP временно не применяются' : status.data?.enabled ? 'Выбранные сервисы используют отдельный выход' : status.data ? 'Включите WARP, чтобы применить выбранные сервисы' : 'Получаем настройки подключения'}</p></div></div><div className="warp-main-toggle"><span>{status.isError || !status.data ? 'Нет данных' : status.data.paused ? 'Приостановлен' : status.data.enabled ? 'Включён' : 'Выключен'}</span><Switch label="Включить WARP" checked={!!status.data?.enabled} disabled={busy || !status.data?.node_id || status.isError} onChange={value => toggle.mutate(value)} /></div></div>
      <div className="warp-overview">
        <div className="warp-overview-item"><span className="warp-detail-icon"><Server size={18} /></span><div><span>Активная нода</span><b>{status.data?.name || 'Не выбрана'}</b></div><Link to="/nodes" aria-label="Управление нодами"><ArrowRight size={17} /></Link></div>
        <div className="warp-overview-item"><span className="warp-detail-icon"><Network size={18} /></span><div><span>Режим адресов</span><b>{status.data ? status.data.ipv4_only ? 'Только IPv4' : 'IPv4 и IPv6' : '—'}</b></div></div>
        <div className="warp-overview-item"><span className="warp-detail-icon"><Sparkles size={18} /></span><div><span>Выбрано сервисов</span><b>{presets.data ? `${enabledCount} из ${allPresets.length}` : '—'}</b></div></div>
      </div>
      {status.data?.instruction && <p className="warp-inline-notice">{status.data.instruction}</p>}
      {status.isError && <p role="alert" className="warp-inline-error">Не удалось загрузить состояние WARP. <button onClick={() => status.refetch()}>Повторить</button></p>}
    </section>

    {!tools && notice && <p role="status" className="warp-notice">{notice}</p>}



    <div className="warp-main-grid">
      <section data-autosave className="ui-card warp-services">
        <div className="warp-section-heading"><span className="warp-section-icon"><Sparkles size={20} /></span><div><h2>Пресеты WARP</h2><p>Выберите выход для каждого сервиса. WARP следует за активным узлом.</p></div></div>
        {presets.isError && <p role="alert" className="warp-inline-error">Не удалось загрузить пресеты. <button onClick={() => presets.refetch()}>Повторить</button></p>}
        {(serviceRoutes.isError || routes.nodes.isError || routes.save.isError) && <p role="alert" className="warp-inline-error">
          {routes.save.error?.message || 'Не удалось загрузить выходы сервисов.'} <button onClick={()=>{routes.save.reset();void serviceRoutes.refetch();void routes.nodes.refetch();}}>Обновить</button>
        </p>}
        {assigned?.gemini && assigned.gemini!=='warp' && <p className="warp-ip-note">Gemini идёт в обход WARP. Автопроверка Gemini приостановлена.</p>}
        {presets.data && <div className="filter-line">
            <input type="search" className="ui-input" value={presetFilter} onChange={event=>setPresetFilter(event.target.value)} aria-label="Поиск сервисов WARP" placeholder="Сервис или домен"/>
            <button type="button" className="ui-button ui-button-secondary" aria-pressed={selectedOnly} onClick={()=>setSelectedOnly(!selectedOnly)}>Выбранные · {enabledCount}</button>
          </div>}
          {presets.isLoading ? <p className="warp-loading"><Loader2 size={18} className="animate-spin" />Загружаем сервисы…</p> : <div className="warp-preset-grid">
            {!!presets.data?.presets.length && !services.length && <p role="status">Ничего не найдено. <button className="warp-text-link" onClick={()=>{setSelectedOnly(false);setPresetFilter('')}}>Сбросить фильтры</button></p>}
            {services.map(preset => {
            const applied = usesWarp(preset);
            const fixed = assigned?.[preset.key];
            const isYoutube = preset.key === 'youtube';
            const selected = routes.options.find(o=>o.id===fixed);
            const Icon = isYoutube ? PlayCircle : preset.key === 'hill-climb-racing-2' ? Gamepad2 : preset.key === 'gemini' ? Sparkles : preset.key === 'claude' ? Bot : preset.key === 'chatgpt' ? Bot : Globe;
            return <article key={preset.key} className={`warp-preset-card ${applied ? 'warp-preset-selected' : ''}`}>
              <div className="warp-preset-top">
                <span className={`warp-preset-icon warp-preset-icon-${preset.key}`}><Icon size={22} strokeWidth={1.7} /></span>
                <h3>{preset.title}</h3>
                 {isYoutube && <><span className="text-sm">Предпочитать РФ</span>
                  <Switch label="YouTube · Предпочитать РФ" checked={preferred}
                    disabled={busy || serviceRoutes.isError || (!preferred && !serviceRoutes.data?.warp)}
                    onChange={async enabled=>{
                      if (await confirm({title:enabled?'Предпочитать регион РФ?':'Вернуть прежний выход YouTube?',
                        description:(enabled?'Лента и API пойдут через доступный WARP с регионом RU. Если его нет, используется активный узел. Видео остаётся на активном узле. ':'')+'Соединения могут ненадолго прерваться.',
                        confirmText:'Применить',tone:'warning'})) preferRussia.mutate(enabled);
                    }} /></>}
                {!fixed && !isYoutube && <Switch label={preset.title} checked={applied}
                  disabled={busy || presets.isFetching || !assigned || serviceRoutes.isError}
                  onChange={enabled => presetMutation.mutate({key:preset.key, action:enabled?'apply':'remove'})} />}
              </div>
              {isYoutube && preferRussia.isPending && <p role="status">Обновляем выход YouTube…</p>}
              {isYoutube && preferRussia.isError && <p role="alert">{preferRussia.error.message}</p>}
              {isYoutube && preferred ? <div className="warp-preset-state">
                <p>{!serviceRoutes.data?.warp ? 'WARP приостановлен' : regionalNode
                  ? 'Лента · RU через '+regionalNode.name+(preference?.port===40000?' · IPv4':'')
                  : 'Выход RU не найден. Лента через активный узел'}</p>
                <p>Видео · {status.data?.node_id ? status.data.name : 'По правилам резервирования'}</p>
                <p>Проверяем регион YouTube каждую минуту. Рекомендации зависят и от аккаунта.</p>
              </div> : <details className="warp-preset-details">
                <summary>Выход · {selected?.name || (fixed ? 'Узел недоступен' : 'По общим правилам')} <ChevronRight size={14}/></summary>
                <select aria-label={'Выход · '+preset.title} value={fixed || 'auto'} disabled={busy || !assigned || serviceRoutes.isError || routes.nodes.isLoading}
                onChange={e=>void routes.change(preset.key,preset.title,e.target.value)}>
                {fixed && !selected && <option value={fixed} disabled>Узел недоступен</option>}
                {routes.options.map(o=><option key={o.id} value={o.id} disabled={o.disabled}>{o.name}</option>)}
                </select>
                {preset.key==='gemini' && <p>Маршрут затрагивает и общие домены Google, включая вход в аккаунт.</p>}
              </details>}
              {!(isYoutube && preferred) && fixed && (!selected || selected.disabled) && <p role="alert">Выход недоступен. Трафик сервиса блокируется.</p>}
              {!isYoutube && !fixed && applied && <p className="warp-preset-state">{status.data?.paused ? 'Выбран · WARP приостановлен' : status.data?.enabled ? 'Выбран для WARP' : 'Выбран · WARP выключен'}</p>}
              {isYoutube && !preferred && <div className="warp-preset-state">
                <button type="button" className="warp-text-link" disabled={busy || !status.data?.node_id || status.isError}
                  onClick={()=>region.mutate()}>{region.isPending?'Проверяем…':'Проверить регион Google через WARP'}</button>
                {region.isError && <p role="alert">{region.error.message}</p>}
                {region.data?.target===target && <p role="status">{status.data?.name} · Google · {region.data.code || 'Регион не определён'} · {new Date(region.data.checkedAt).toLocaleTimeString('ru-RU')}</p>}
                {!serviceRoutes.data?.warp && <p>Для включения выберите активный узел и включите WARP.</p>}
                <p>Для российского контента ищите выход RU. Рекомендации зависят и от настроек YouTube.</p>
              </div>}
              <details className="warp-preset-details"><summary>Домены · {preset.domains.length} <ChevronRight size={13} /></summary><p>{preset.description}</p><div className="warp-domain-list">{preset.domains.map(domain => <span key={domain}>{domain}</span>)}</div></details>
              {!isYoutube && !fixed && applied && preset.state.missing > 0 && <p className="warp-preset-warning">Набор правил неполный. Выключите и включите пресет для обновления.</p>}
            </article>;
          })}
        </div>}
        {!presets.isLoading && !presets.isError && presets.data?.presets.length === 0 && <p className="warp-empty">Список сервисов пока пуст.</p>}
        <div className="warp-autosave-note"><ShieldCheck size={15} /><span>Личные маршруты и запреты имеют приоритет. Если выбранный узел или закреплённый WARP отключён, трафик сервиса блокируется.</span></div>
      </section>

      <section data-autosave className="ui-card warp-connection">
        <div className="warp-section-heading"><span className="warp-section-icon"><Network size={20}/></span><div><h2>IP выхода WARP</h2><p>{status.data?.name || 'Активный узел не выбран'}</p></div></div>
        <div className="warp-address"><span>{exitResult ? 'Результат проверки' : lastChange ? 'После переподключения' : 'Последний известный IP'}</span>
          <b>{address || 'Нет данных'}</b>
          <p>{exitResult ? 'Страна по Cloudflare: '+(exitResult.country || '—') : 'Проверьте IPv4, чтобы уточнить адрес'}</p>
        </div>
        <div className="warp-ip-actions">
          <button type="button" className="ui-button ui-button-primary" disabled={busy || checkAll.isPending || !canRotate} onClick={changeIp}><RefreshCw size={16} className={rotate.isPending?'animate-spin':''}/>{rotate.isPending?'Переподключение…':'Сменить IP'}</button>
        <button className="ui-button ui-button-secondary warp-check-button" disabled={busy || checkAll.isPending || !status.data?.node_id} onClick={() => test.mutate()}>{test.isPending ? <><Loader2 size={15} className="animate-spin" />Проверяем…</> : <><Activity size={15} />Проверить IPv4</>}</button>
        </div>
        {lastChange && <div role="status" className="warp-change-result">
          <strong>{lastChange.changed?'IP изменён':'Cloudflare сохранил прежний IP'}</strong>
          <div>Было · {lastChange.oldIp || '—'}</div><div>Стало · {lastChange.newIp || '—'}</div>
        </div>}
        <p className="warp-ip-note">Переподключение затронет только активный узел. Получение другого адреса не гарантируется.</p>
        {exitResult && <p role="status" className={`warp-exit-result ${exitResult.warp === 'on' || exitResult.warp === 'plus' ? 'warp-exit-confirmed' : ''}`}>WARP: {exitResult.warp === 'on' || exitResult.warp === 'plus' ? 'подтверждён' : exitResult.warp === 'off' ? 'выключен на проверочном выходе' : 'не проверен'}</p>}
        <div className="warp-connection-option"><div><h3>Только IPv4</h3><p>На всех нодах, включая резервные</p></div><Switch label="Только IPv4" checked={!!status.data?.ipv4_only} disabled={busy || !status.data?.controls_ready} onChange={value => ipv4.mutate(value)} /></div>

        {status.data?.node_id && !status.data.controls_ready && <p className="warp-inline-notice">Для смены IP и режима адресов установите служебный обработчик WARP на ноде.</p>}
        <Link to="/nodes" className="warp-text-link">Управление нодами <ArrowRight size={15} /></Link>
      </section>
    </div>
    <WarpNodes batch={checkAll.data?.results} checking={checkAll.isPending} activeId={status.data?.node_id} disabled={busy || !canRotate} onRotate={()=>rotate.mutate(target)}/>
    <Drawer open={tools} title="Канал WARP и автопроверка Gemini" busy={busy} onClose={()=>setTools(false)}>
    <WarpUplinkCard disabled={busy} onChanged={() => {setTestResult(null); refresh();}} />
    {notice && <p role="status" className="warp-notice">{notice}</p>}
    <section data-autosave className="ui-card warp-gemini">
      <div className="warp-section-heading"><span className="warp-section-icon warp-gemini-icon"><Sparkles size={21} /></span><div><h2>Автопроверка Gemini</h2><p>{gemini.isError ? 'Нет данных' : !gemini.data ? 'Загрузка…' : gemini.data.enabled ? status.data?.enabled ? 'Каждые 5 минут' : 'Ожидает включения WARP' : 'Только вручную'}</p></div><div className="warp-gemini-actions"><button className="ui-button ui-button-secondary" disabled={busy || !status.data?.enabled || !status.data?.node_id} onClick={() => geminiCheck.mutate()}>{geminiCheck.isPending ? 'Проверяем Gemini…' : 'Проверить Gemini'}</button><Switch label="Автопроверка Gemini" checked={!!gemini.data?.enabled} disabled={busy || !gemini.data || (!gemini.data.enabled && !status.data?.controls_ready)} onChange={enabled => geminiToggle.mutate(enabled)} /></div></div>
      {status.data && !status.data.enabled && <p className="warp-inline-notice">{status.data.paused ? 'При прямом выходе автопроверка приостановлена вместе с WARP.' : 'Пока WARP выключен, автопроверка приостановлена.'}</p>}
      {gemini.isError && <p role="alert" className="warp-inline-error">Не удалось загрузить состояние автопроверки Gemini. <button onClick={() => gemini.refetch()}>Повторить</button></p>}
        {gemini.data?.result.message ? <div role="status" className={`warp-gemini-result border-l-2 ${resultBorder}`}>
          <div className="warp-result-summary"><p className="warp-result-title">{resultTitle}</p>{gemini.data.result.checked_at && <span className="warp-result-caption">{new Date(gemini.data.result.checked_at * 1000).toLocaleString('ru-RU')} · {gemini.data.node_name}</span>}</div>
          <details className="warp-result-details"><summary>Подробности результата <ChevronRight size={14} /></summary>
          <p>{gemini.data.result.message}</p>
          <p>Регион по странице входа Google: <b>{googleName ? `${googleName} (${googleCode})` : 'не определён'}</b></p>
          {result?.google_region_message && <p className="warp-result-caption">{result.google_region_message}</p>}
          <p>Страна IP по Cloudflare: <b>{countryName ? `${countryName} (${countryCode})` : 'не определена'}</b></p>
          {result?.ip && <p>IP выхода: {result.ip}</p>}
          <p>WARP: {result?.warp === 'on' || result?.warp === 'plus' ? 'подтверждён' : result?.warp === 'off' ? 'выключен на проверочном выходе' : 'не проверен'}</p>
          <p className="warp-result-caption">Это страна IP по данным Cloudflare, а не регион аккаунта Google. Доступ к генерации проверяется в Gemini под вашим аккаунтом.</p>
          {gemini.data.result.rotation_note && <p>{gemini.data.result.rotation_note}</p>}
          </details>
        </div> : <p className="warp-gemini-no-result">Результатов пока нет. Запустите проверку вручную или включите автоматическую.</p>}
      <details className="warp-monitor-details"><summary><CircleHelp size={16} />Как работает проверка<ChevronRight size={16} /></summary>
        <p>После двух региональных отказов Gemini подряд или двух сигналов RU от страницы входа Google переподключаю WARP. Между попытками — не менее 30 минут, не более 3 попыток за 6 часов для каждой ноды. Соединения через WARP могут прерваться; новый IP не гарантируется.</p>
        <p>Для трафика Gemini включите соответствующий пресет. CAPTCHA, отсутствие поля региона и ошибки сети сами по себе не вызывают смену IP. Поле региона Google — недокументированный сигнал выхода, а не регион аккаунта Google. Проверка без аккаунта Google не подтверждает доступ к генерации и не определяет страну аккаунта.</p>
        <p>Ручная проверка показывает результат и не переподключает WARP.</p>
      </details>
    </section>
    </Drawer>
  </div>;
}
