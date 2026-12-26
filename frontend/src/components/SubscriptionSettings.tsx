import { Settings2 } from 'lucide-react';
import PanelEditor from '../components/ui/PanelEditor';
import { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { apiFetch } from '../utils/api';
import { Check, Radio, Save, Smartphone } from 'lucide-react';

type Advice = { text: string; links: { label: string; url: string }[] };
const emptyAdvice: Advice = { text: '', links: [] };

export default function SubscriptionSettings() {
  const cache = useQueryClient();
  const [draft, setDraft] = useState<string | null>(null);
  const [edited, setEdited] = useState<Advice | null>(null);
  const [notice, setNotice] = useState('');
  const settings = useQuery<{ name: string; advice?: Advice }>({ queryKey: ['subscription-settings'], queryFn: async () => {
    const response = await apiFetch('/api/v1/settings/subscription');
    if (!response.ok) throw new Error('Не удалось загрузить название подписки');
    return response.json();
  } });
  const name = draft ?? settings.data?.name ?? 'MD-NEXT';
  const saved = settings.data?.advice ?? emptyAdvice;
  const advice = edited ?? saved;
  const dirty = name !== (settings.data?.name ?? 'MD-NEXT') || JSON.stringify(advice) !== JSON.stringify(saved);
  function change(value: Advice) { setEdited(value); setNotice(''); }
  function updateLink(index: number, patch: Partial<Advice['links'][number]>) {
    change({...advice, links: advice.links.map((link,i)=>i === index ? {...link,...patch} : link)});
  }
  const save = useMutation({ mutationFn: async () => {
    const response = await apiFetch('/api/v1/settings/subscription', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: name.trim(), advice }) }, 'subscription-settings-form');
    if (!response.ok) throw new Error(response.status === 422 ? 'Проверьте названия и HTTPS-ссылки без логина и пароля.' : 'Не удалось сохранить настройки подписки');
    return response.json();
  }, onSuccess: data => { cache.setQueryData(['subscription-settings'], data); setDraft(null); setEdited(null); setNotice('Сохранено. Изменения видны после обновления личной страницы.'); }, onError: (error: Error) => setNotice(error.message) });
  return <PanelEditor title="Подписки" subtitle="Основные" icon={<Settings2/>} busy={save.isPending}
    facts={[['Название в приложении',settings.data?.name || '—'], ['Состояние',settings.isError?'Недоступно':settings.isLoading?'Загрузка…':dirty?'Есть изменения':'Сохранено']]}>
    <form id="subscription-settings-form" className="ui-card settings-subscription" onSubmit={event => { event.preventDefault(); if (dirty) save.mutate(); }}>
    <div className="settings-subscription-content"><div className="settings-subscription-editor">
      <span className="settings-section-label">ПОДПИСКИ</span><h3>Название в приложении</h3>
      <p>Это имя увидят клиенты после добавления подписки в VPN-приложение.</p>
      <label htmlFor="subscription-name">Название подписки</label>
      <input id="subscription-name" aria-describedby="subscription-name-hint" maxLength={25} required value={name} disabled={settings.isLoading || settings.isError || save.isPending} onChange={event => { setDraft(event.target.value); setNotice(''); }} />
      <div id="subscription-name-hint" className="settings-input-hint"><span>До 25 символов</span><span>{name.length}/25</span></div>
    </div><aside className="settings-subscription-preview" aria-label="Предпросмотр названия подписки"><span><Smartphone size={15} />Так увидят клиенты</span><div className="settings-preview-profile"><span className="settings-profile-icon"><Radio size={22} /></span><div><b>{settings.isLoading ? 'Загрузка…' : settings.isError ? 'Нет данных' : name.trim() || 'Название подписки'}</b><small>VPN-подписка</small></div></div><p>Новое имя появится после обновления подписки в приложении.</p></aside></div>
    <fieldset className="advice-editor" disabled={!settings.isSuccess || save.isPending}>
      <legend>Рекомендации администратора</legend>
      <p>Появятся вверху личной страницы у всех клиентов. Чтобы скрыть блок, удалите текст и ссылки.</p>
      <textarea aria-label="Текст рекомендации" maxLength={500} rows={3} value={advice.text}
        placeholder="Например, какие приложения установить и где найти инструкцию"
        onChange={e=>change({...advice,text:e.target.value})}/>
      {advice.links.map((link,i)=><div key={i} className="advice-link">
        <input aria-label={`Название ссылки ${i+1}`} placeholder="Название кнопки" required maxLength={48} value={link.label} onChange={e=>updateLink(i,{label:e.target.value})}/>
        <input aria-label={`Адрес ссылки ${i+1}`} placeholder="https://github.com/…" type="url" pattern="https://.+" title="Введите адрес с https://" required maxLength={2083} value={link.url} onChange={e=>updateLink(i,{url:e.target.value})}/>
        <button type="button" className="ui-button ui-button-secondary" onClick={()=>change({...advice,links:advice.links.filter((_,n)=>n!==i)})}>Удалить</button>
      </div>)}
      {advice.links.length < 3 && <button className="ui-button ui-button-secondary" type="button" onClick={()=>change({...advice,links:[...advice.links,{label:'',url:''}]})}>Добавить ссылку · {advice.links.length}/3</button>}
      {(advice.text.trim() || advice.links.length>0) && <div className="advice-preview">
        <strong>Так увидят клиенты</strong>
        <p>{advice.text}</p>
        {advice.links.map((link,i)=>link.label && <span key={i}>{link.label} ↗</span>)}
      </div>}
    </fieldset>
    <footer className="settings-save-bar"><span>{dirty ? 'Есть несохранённые изменения' : <><Check size={15} />{settings.isSuccess ? 'Настройки актуальны' : 'Настройки подписки'}</>}</span><button type="submit" className="ui-button ui-button-primary" disabled={settings.isLoading || settings.isError || save.isPending || !name.trim() || !dirty}><Save size={16} />{save.isPending ? 'Сохранение…' : 'Сохранить'}</button></footer>
    {settings.isError && <p role="alert" className="settings-form-notice">Не удалось загрузить настройки. <button type="button" className="underline" onClick={() => settings.refetch()}>Повторить</button></p>}
    {notice && <p role="status" className="settings-form-notice">{notice}</p>}
  </form></PanelEditor>;
}
