import { Link } from 'react-router-dom';
import { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { apiFetch } from '../utils/api';
import { Check, Radio, Save, Smartphone } from 'lucide-react';

type Advice = { text: string; links: { label: string; url: string }[] };
const emptyAdvice: Advice = { text: '', links: [] };

export default function SubscriptionSettings({ recommendations = false }: { recommendations?: boolean }) {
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
  const dirty = recommendations ? JSON.stringify(advice) !== JSON.stringify(saved) : name !== settings.data?.name && settings.isSuccess;
  function change(value: Advice) { setEdited(value); setNotice(''); }
  function updateLink(index: number, patch: Partial<Advice['links'][number]>) {
    change({...advice, links: advice.links.map((link,i)=>i === index ? {...link,...patch} : link)});
  }
  const save = useMutation({ mutationFn: async () => {
    const response = await apiFetch('/api/v1/settings/subscription', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(recommendations ? { advice } : { name: name.trim() }) }, 'subscription-settings-form');
    if (!response.ok) throw new Error(response.status === 422 ? 'Проверьте названия и HTTPS-ссылки без логина и пароля.' : 'Не удалось сохранить настройки подписки');
    return response.json();
  }, onSuccess: data => { cache.setQueryData(['subscription-settings'], data); setDraft(null); setEdited(null); setNotice('Сохранено. Изменения видны после обновления личной страницы.'); }, onError: (error: Error) => setNotice(error.message) });
  return <section className="personal-editor">
    <h1>{recommendations ? 'Рекомендации администратора' : 'Страница пользователя'}</h1>
    <p>Изменения применяются ко всем клиентам. Личные ссылки и параметры подключения сохраняются.</p>
    <form id="subscription-settings-form" className="settings-subscription" data-editable onSubmit={event => { event.preventDefault(); if (dirty) save.mutate(); }}>
    <div className="personal-fields">
    {recommendations ? <fieldset className="advice-editor" disabled={!settings.isSuccess || save.isPending}>
      <legend>Текст и кнопки</legend>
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
    </fieldset> : <div className="settings-subscription-editor">
      <h3>Название в приложении</h3>
      <p>Это имя увидят клиенты после добавления подписки в VPN-приложение.</p>
      <label htmlFor="subscription-name">Название подписки</label>
      <input id="subscription-name" aria-describedby="subscription-name-hint" maxLength={25} required value={name} disabled={settings.isLoading || settings.isError || save.isPending} onChange={event => { setDraft(event.target.value); setNotice(''); }} />
      <div id="subscription-name-hint" className="settings-input-hint"><span>До 25 символов</span><span>{name.length}/25</span></div>
    </div>}
    <Link className="panel-action" to={recommendations ? '/settings/subscription' : '/settings/recommendations'}>
      {recommendations ? 'Настроить название подписки' : 'Редактировать рекомендации администратора'}
    </Link>
    </div>
    <aside className="personal-preview" aria-label="Предпросмотр страницы пользователя">
      <h2><Smartphone size={17}/> Предпросмотр</h2>
      <div className="preview-sheet">
        <strong><img src="/assets/md-next-mark.svg" width="26" height="26" alt=""/>{name.trim() || 'Название подписки'}</strong>
        {(advice.text.trim() || advice.links.some(link=>link.label.trim())) && <div className="advice-preview">
          <strong>Рекомендации администратора</strong>
          <p>{advice.text.trim()}</p>
          {advice.links.map((link,i)=>link.label.trim() && <span key={i}>{link.label} ↗</span>)}
        </div>}
        <div className="preview-client"><Radio size={18}/><div>Ваша подписка<b>Пример клиента</b></div></div>
      </div>
      <small>Данные клиента показаны для примера. Кнопки в предпросмотре не открывают ссылки.</small>
    </aside>
    <footer className="settings-save-bar"><span>{dirty ? 'Есть несохранённые изменения' : <><Check size={15} />{settings.isSuccess ? 'Настройки актуальны' : 'Настройки подписки'}</>}</span><button type="submit" className="ui-button ui-button-primary" disabled={settings.isLoading || settings.isError || save.isPending || !name.trim() || !dirty}><Save size={16} />{save.isPending ? 'Сохранение…' : 'Сохранить'}</button></footer>
    {settings.isError && <p role="alert" className="settings-form-notice">Не удалось загрузить настройки. <button type="button" className="underline" onClick={() => settings.refetch()}>Повторить</button></p>}
    {notice && <p role="status" className="settings-form-notice">{notice}</p>}
  </form></section>;
}
