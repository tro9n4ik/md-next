import { useState } from 'react';
import { Activity, Archive, Megaphone, PanelsTopLeft, Globe, RefreshCw, Send, Settings2, ShieldCheck, Stethoscope, ScrollText, Users, ChevronRight } from 'lucide-react';
import { Link, Outlet, useLocation } from 'react-router-dom';
import PageLayout from '../components/ui/PageLayout';
import { useCurrentUser } from '../contexts/AuthContext';
const hints: Record<string,string> = {
  general:'Панель и приватные сети', subscription:'Название подписки и предпросмотр', recommendations:'Текст и ссылки на странице подписки', users:'Роли и права доступа', telegram:'Управление ботом и уведомлениями',
  placeholder:'Страница для посетителей домена', diagnostics:'Состояние служб и проверки', history:'Сбои и доступность узлов',
  events:'Действия и ошибки по времени', backups:'Расписание, создание и восстановление',
  update:'Версия и установка обновлений', migration:'Перенос на другой сервер', account:'Личные настройки и безопасность',
};
const groups = [
  { title: 'Панель', admin: true, sections: [
  { path: '/settings/general', title: 'Основные', icon: Settings2, end: true },
  { path: '/settings/subscription', title: 'Страница пользователя', icon: PanelsTopLeft },
  { path: '/settings/recommendations', title: 'Рекомендации администратора', icon: Megaphone },
  { path: '/settings/users', title: 'Субадминистраторы', icon: Users },
  { path: '/settings/telegram', title: 'Telegram-бот', icon: Send },
  { path: '/settings/placeholder', title: 'Сайт-заглушка', icon: Globe },
  ] },
  { title: 'Обслуживание', admin: true, sections: [
    { path: '/settings/diagnostics', title: 'Диагностика', icon: Stethoscope },
    { path: '/settings/history', title: 'История узлов', icon: Activity },
    { path: '/settings/events', title: 'Журнал событий', icon: ScrollText },
    { path: '/settings/backups', title: 'Резервные копии', icon: Archive },
    { path: '/settings/update', title: 'Обновление панели', icon: RefreshCw },
    { path: '/settings/migration', title: 'Переезд на VPS', icon: Globe },
  ] },
  { title: 'Личное', admin: false, sections: [
    { path: '/settings/account', title: 'Моя учётная запись', icon: ShieldCheck },
  ] },
];

export default function SettingsPage() {
  const isAdmin = useCurrentUser().role === 'admin';
  const [search,setSearch] = useState('');
  const visibleGroups = groups.filter(group => isAdmin || !group.admin).map(group=>({
    ...group, sections:group.sections.filter(item=>
      [group.title,item.title,hints[item.path.split('/').pop()!]].join(' ').toLowerCase().includes(search.trim().toLowerCase()))
  })).filter(group=>group.sections.length);
  const {pathname} = useLocation();
  if (pathname.replace(/\/$/,'') !== '/settings') return <div className="page-layout settings-body"><Outlet /></div>;
  return <PageLayout title="Настройки" description="" icon={Settings2}>
    {isAdmin && <div className="filter-line">
      <input className="ui-input" value={search} onChange={event=>setSearch(event.target.value)} type="search" aria-label="Поиск настроек" placeholder="Найти настройку по названию или задаче"/>
      {search && <button className="panel-action" onClick={()=>setSearch('')}>Сбросить</button>}
    </div>}
    {!visibleGroups.length && <p role="status">Настройки не найдены</p>}
    <nav className="settings-directory" aria-label="Разделы настроек">
      {visibleGroups.map(group => <section key={group.title}>
        <h2>{group.title}</h2>
        <div className="panel-grid">
          {group.sections.map(({path,title,icon:Icon}) =>
            <Link key={path} to={path}><span className="panel-symbol"><Icon size={20}/></span><span className="section-name">{title}<small>{hints[path.split("/").pop()!]}</small></span><ChevronRight size={17}/></Link>)}
        </div>
      </section>)}
    </nav>
  </PageLayout>;
}
