import PanelCard from '../components/ui/PanelCard';
import Drawer from '../components/ui/Drawer';
import Switch from '../components/ui/Switch';
import React from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, Globe2, Loader2, Save, ShieldCheck } from 'lucide-react';
import PageLayout from '../components/ui/PageLayout';
import { apiFetch } from '../utils/api';

type DnsSettings = {
  remote_type: 'DoH' | 'DoU';
  remote_domain: string;
  remote_ip: string;
  domestic_type: 'DoH' | 'DoU';
  domestic_domain: string;
  domestic_ip: string;
  domain_strategy: 'AsIs' | 'IPIfNonMatch' | 'IPOnDemand';
  fake_dns: boolean;
};

const card = 'ui-card ui-panel';
const input = 'mt-1 w-full rounded-xl border border-neutral-200 bg-white px-3 py-2.5 text-sm text-neutral-800 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/10';
const label = 'block min-w-0 text-sm font-medium';

const DnsPage: React.FC = () => {
  const queryClient = useQueryClient();
  const [draft, setDraft] = React.useState<DnsSettings | null>(null);
  const [notice, setNotice] = React.useState<{ error: boolean; text: string } | null>(null);
  const query = useQuery({
    queryKey: ['dnsSettings'],
    queryFn: async () => {
      const response = await apiFetch('/api/v1/settings/dns');
      if (!response.ok) throw new Error('Не удалось загрузить настройки DNS');
      const result = await response.json() as DnsSettings;
      return result;
    },
  });
  const settings = draft ?? query.data;
  const dirty = draft && (Object.keys(draft) as (keyof DnsSettings)[]).some(key => draft[key] !== query.data?.[key]);
  const scope = React.useId();
  React.useEffect(() => {
    const notify = (value: boolean) => window.dispatchEvent(new CustomEvent('ui:unsaved-change', { detail: {scope, dirty: value} }));
    notify(Boolean(dirty));
    return () => { notify(false); };
  }, [scope, dirty]);
  const save = useMutation({
    mutationFn: async () => {
      const response = await apiFetch('/api/v1/settings/dns', {
        method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(settings),
      });
      if (!response.ok) {
        const result = await response.json().catch(() => ({}));
        throw new Error(result.detail || 'Не удалось сохранить настройки DNS');
      }
      return response.json() as Promise<DnsSettings>;
    },
    onSuccess: result => {
      queryClient.setQueryData(['dnsSettings'], result);
      setDraft(null);
      setNotice({ error: false, text: 'Настройки сохранены. Happ получит профиль DNS при следующем обновлении подписки.' });

    },
    onError: (error: Error) => setNotice({ error: true, text: error.message }),
  });

  const [editing, setEditing] = React.useState<'remote'|'domestic'|'domains' | null>(null);
  if (!settings) return <div className={card}>
    {query.isError ? <p role="alert">{query.error.message} <button className="underline" onClick={() => query.refetch()}>Повторить</button></p> : 'Загрузка настроек DNS…'}
  </div>;
  const update = <K extends keyof DnsSettings>(key: K, value: DnsSettings[K]) => {
    setNotice(null);
    setDraft({ ...settings, [key]: value });
  };
  const dnsFields = (typeKey: 'remote_type' | 'domestic_type', domainKey: 'remote_domain' | 'domestic_domain', ipKey: 'remote_ip' | 'domestic_ip') => (
    <div className="grid gap-4">
      <label className={label}>Протокол
        <select className={input} value={settings[typeKey]} onChange={event => update(typeKey, event.target.value as 'DoH' | 'DoU')}>
          <option value="DoH">DoH — DNS по HTTPS</option><option value="DoU">DoU — DNS по UDP</option>
        </select>
      </label>
      {settings[typeKey] === 'DoH' && <label className={label}>Адрес DoH
        <input className={input} value={settings[domainKey]} onChange={event => update(domainKey, event.target.value)} placeholder="https://cloudflare-dns.com/dns-query" />
      </label>}
      <label className={label}>IP DNS-сервера
        <input className={input} value={settings[ipKey]} onChange={event => update(ipKey, event.target.value)} placeholder="1.1.1.1" />
      </label>
    </div>
  );

  return <PageLayout title="DNS" description="Настройки для профиля Happ. Изменения вступят в силу после обновления подписки." icon={Globe2} actions={(<div className="flex flex-wrap gap-2">
      {dirty && <button className="ui-button ui-button-secondary" disabled={save.isPending} onClick={() => { setDraft(null); setNotice(null); }}>Отменить</button>}
      <button disabled={save.isPending || !dirty} onClick={() => { setNotice(null); save.mutate(); }} className="ui-button ui-button-primary shrink-0">
        {save.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : notice && !notice.error ? <Check className="h-4 w-4" /> : <Save className="h-4 w-4" />}
        {save.isPending ? 'Сохранение…' : 'Сохранить DNS'}
      </button>
      </div>)}>
    <div className="panel-grid">
      {(['remote','domestic'] as const).map(key => {
        const remote = key === 'remote';
        const type = settings[`${key}_type`];
        return <PanelCard key={key} icon={remote ? <Globe2/> : <ShieldCheck/>}
          title={remote?'Удалённый DNS':'Локальный DNS'}
          subtitle={remote?'Для трафика через прокси':'Для прямых подключений'}
          facts={[['Протокол',type],['IP сервера',settings[`${key}_ip`]],...(type==='DoH'?[['Адрес DoH',settings[`${key}_domain`]] as [string,string]]:[])]}
          onConfigure={save.isPending ? undefined : ()=>setEditing(key)}/>;
      })}
      <PanelCard icon={<Globe2/>} title="Обработка доменов" subtitle="Правила разрешения имён"
        facts={[['Стратегия',settings.domain_strategy],['Fake DNS',settings.fake_dns?'Включён':'Выключен']]}
        onConfigure={save.isPending ? undefined : ()=>setEditing('domains')}/>
    </div>
    {editing && <Drawer title={editing==='remote'?'Удалённый DNS':editing==='domestic'?'Локальный DNS':'Обработка доменов'} onClose={()=>setEditing(null)}>
      {editing==='domains' ? (
      <div className="grid gap-4">
        <label className={label}>Стратегия доменов
          <select className={input} value={settings.domain_strategy} onChange={event => update('domain_strategy', event.target.value as DnsSettings['domain_strategy'])}>
            <option value="AsIs">AsIs — передавать домен без разрешения</option>
            <option value="IPIfNonMatch">IPIfNonMatch — разрешать, если нет совпадения с правилом</option>
            <option value="IPOnDemand">IPOnDemand — разрешать при проверке правил</option>
          </select>
        </label>
        <label className="flex cursor-pointer items-start gap-3 rounded-xl border border-[var(--line)] bg-[var(--soft)] p-4">
          <Switch label="Fake DNS" checked={settings.fake_dns} onChange={checked => update('fake_dns', checked)} />
          <span><span className="block text-sm font-semibold text-[var(--ink)]">Fake DNS</span><span className="mt-1 block text-[13px] leading-5 text-[color:color-mix(in_srgb,var(--muted)_72%,var(--ink))]">Подменять адреса виртуальными, чтобы запросы обрабатывались Xray.</span></span>
        </label>
      </div>
      ) : editing==='remote' ? dnsFields('remote_type','remote_domain','remote_ip') : dnsFields('domestic_type','domestic_domain','domestic_ip')}
      <div className="subscription-save mt-5"><button className="ui-button ui-button-primary" onClick={()=>setEditing(null)}>Готово</button></div>
      <p className="mt-3 text-sm">После настройки нажмите «Сохранить DNS» на странице.</p>
    </Drawer>}
    {notice && <div className={`rounded-xl border px-4 py-3 text-sm ${notice.error ? 'border-red-200 bg-red-50 text-red-700' : 'border-emerald-200 bg-emerald-50 text-emerald-800'}`}>{notice.text}</div>}
    <div className={dirty ? "ui-actionbar" : "sr-only"}>
      <p className="text-[13px] leading-5 text-[color:color-mix(in_srgb,var(--muted)_72%,var(--ink))]">{dirty ? 'Есть несохранённые изменения' : 'Настройки DNS не меняют ссылки VLESS.'}</p>
    </div>
  </PageLayout>;
};

export default DnsPage;
