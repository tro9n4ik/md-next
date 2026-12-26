import React, { useState } from 'react';
import { apiFetch } from '../utils/api';
import { ArrowLeft, ArrowRight, Eye, EyeOff, Moon, Sun } from 'lucide-react';

import '../styles/entry.css';

interface LoginModalProps {
  onLoginSuccess: (token: string) => void;
}

export const LoginModal: React.FC<LoginModalProps> = ({ onLoginSuccess }) => {
  const [dark,setDark] = useState(()=>localStorage.getItem('theme') !== 'light');
  const [visible,setVisible] = useState(false);
  const [capsLock,setCapsLock] = useState(false);
  const caps = (event:React.KeyboardEvent<HTMLInputElement>) => setCapsLock(event.getModifierState('CapsLock'));
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [totpCode, setTotpCode] = useState('');
  const [isTotpRequired, setIsTotpRequired] = useState(false);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError('');
    setLoading(true);

    try {
      const res = await apiFetch('/api/v1/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          username,
          password,
          totp_code: totpCode || null,
        }),
      });

      const data = await res.json();

      if (!res.ok) {
        throw new Error(data.detail || 'Ошибка авторизации');
      }

      if (data.totp_required) {
        setVisible(false);
        setIsTotpRequired(true);
        setLoading(false);
        return;
      }

      if (data.access_token) {
        localStorage.setItem('token', data.access_token);
        onLoginSuccess(data.access_token);
      }
    } catch (err: any) {
      setError(err.message || 'Ошибка соединения с сервером');
    } finally {
      setLoading(false);
    }
  };

  return <main className="entry" data-mode={dark ? 'dark' : 'light'}>
    <aside className="entry-art" aria-hidden="true">
      <div className="entry-brand"><img src="/favicon.svg?v=md-next-3" width="38" height="38" alt="" /> MD-Next</div>
      <svg viewBox="0 0 640 620" fill="none" className="entry-network">
        <defs>
          <pattern id="dots" width="24" height="24" patternUnits="userSpaceOnUse"><circle cx="12" cy="12" r="1" fill="#91ebcd" opacity=".23"/></pattern>
          <linearGradient id="wire"><stop stopColor="#10b78a"/><stop offset=".5" stopColor="#b5ffe4"/><stop offset="1" stopColor="#21cf9d"/></linearGradient>
        </defs>
        <rect width="640" height="620" fill="url(#dots)"/>
        {Array.from({length:26},(_,j)=><path key={j} stroke="#48d6a7" strokeOpacity=".22" strokeWidth=".9"
          d={`M-30 ${260+j*10} C145 ${140+j*12} 164 ${506+j*4} 322 ${372+j*5} S514 ${155+j*13} 680 ${225+j*7}`}/>)}
        <g stroke="#64d8b2" strokeOpacity=".22">
          <circle cx="320" cy="306" r="202"/><circle cx="320" cy="306" r="252" strokeDasharray="3 8"/>
          <path d="M0 204H640M0 396H640M204 0V620M436 0V620" strokeDasharray="4 7"/>
        </g>
        <path d="M204 396V204L320 324 436 204V396" stroke="url(#wire)" strokeWidth="7" strokeLinejoin="round"/>
        {[[204,396],[204,204],[320,324],[436,204],[436,396]].map(([cx,cy],i)=><g key={i}>
          <circle cx={cx} cy={cy} r="17" stroke="#62e5bb" opacity=".55"/>
          <circle cx={cx} cy={cy} r="8" fill="#a2ffe0" stroke="#103934" strokeWidth="3"/>
        </g>)}
      </svg>
      <div className="entry-caption">Управление VPN-инфраструктурой</div>
    </aside>
    <section className="entry-main">
      <div className="entry-bar"><div className="entry-brand"><img src="/favicon.svg?v=md-next-3" width="38" height="38" alt="" /> MD-Next</div>
        <button type="button" className="entry-icon" onClick={()=>{localStorage.setItem('theme',dark?'light':'dark');setDark(!dark)}} aria-label={dark?'Светлая тема':'Тёмная тема'}>{dark?<Sun/>:<Moon/>}</button>
      </div>
      <form className="entry-form" onSubmit={handleSubmit} aria-busy={loading}>
        <h1>{isTotpRequired?'Подтверждение входа':'Вход в панель'}</h1>
        {isTotpRequired ? <>
          <p>Введите шестизначный код из приложения для аутентификации.</p>
          <label htmlFor="entry-code">Код подтверждения</label>
          <input id="entry-code" key="code" autoFocus autoComplete="one-time-code" inputMode="numeric" pattern="[0-9]{6}" required
            disabled={loading} value={totpCode} onChange={e=>{setTotpCode(e.target.value.replace(/\D/g,'').slice(0,6));setError('')}} placeholder="000000"/>
        </> : <>
          <label htmlFor="entry-user">Логин</label>
          <input id="entry-user" autoComplete="username" autoCapitalize="none" spellCheck={false} required disabled={loading}
            value={username} onChange={e=>{setUsername(e.target.value);setError('')}} placeholder="Имя пользователя"/>
          <label htmlFor="entry-password">Пароль</label>
          <div className="entry-secret">
            <input id="entry-password" type={visible?'text':'password'} autoComplete="current-password" required disabled={loading}
              onKeyDown={caps} onKeyUp={caps} onBlur={()=>setCapsLock(false)}
              value={password} onChange={e=>{setPassword(e.target.value);setError('')}} placeholder="Введите пароль"/>
            <button type="button" className="entry-icon" aria-label={visible?'Скрыть пароль':'Показать пароль'} onClick={()=>setVisible(!visible)}>{visible?<EyeOff/>:<Eye/>}</button>
          </div>
          {capsLock && <p role="status">Включён Caps Lock</p>}
        </>}
        {error && <p role="alert">{error}</p>}
        <button type="submit" className="entry-submit" disabled={loading}>{loading?'Проверяем…':isTotpRequired?'Подтвердить':'Войти'}<ArrowRight size={18}/></button>
        {isTotpRequired && <button className="entry-back" type="button" disabled={loading} onClick={()=>{setTotpCode('');setIsTotpRequired(false);setError('');setVisible(false)}}><ArrowLeft size={16}/>К логину и паролю</button>}
      </form>
    </section>
  </main>;
};
