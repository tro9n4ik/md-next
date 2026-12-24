import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { useState, useEffect } from 'react';
import { Search, Moon, Sun, ChevronRight, ChevronLeft } from 'lucide-react';
import { useCurrentUser } from '../contexts/AuthContext';
import Drawer from './ui/Drawer';
import { apiFetch } from '../utils/api';

const names: Record<string, string> = { 'private-networks': 'Приватные сети', general: 'Основные', traffic: 'Трафик', clients: 'Клиенты', nodes: 'Узлы', protocols: 'Протоколы', dns: 'DNS', routing: 'Маршрутизация', warp: 'WARP', bypass: 'Обход БС', diagnostics: 'Диагностика', history: 'История узлов', events: 'Журнал событий', settings: 'Настройки', account: 'Моя учётная запись', help: 'Wiki', wiki: 'Wiki', users: 'Субадминистраторы', telegram: 'Telegram-бот', placeholder: 'Сайт-заглушка', backups: 'Резервные копии', update: 'Обновление панели', migration: 'Переезд на VPS' };
export default function Topbar() {
  const user = useCurrentUser();
  const navigate = useNavigate();
  const cache = useQueryClient();
  const [search, setSearch] = useState<string | null>(null);
  useEffect(() => {
    function shortcut(event: KeyboardEvent) {
      if ((event.ctrlKey || event.metaKey) && event.code === 'KeyK' && !document.querySelector('dialog[open]')) {
        event.preventDefault();
        setSearch('');
      }
    }
    window.addEventListener('keydown', shortcut);
    return () => window.removeEventListener('keydown', shortcut);
  }, []);
  const available = Object.entries({'': 'Обзор', ...names}).filter(([key]) => {
    if (key === 'help') return false;
    if (user.role !== 'admin') return ['clients','nodes','settings','account'].includes(key);
    return key !== 'private-networks' || (user.username === 'admin' && cache.getQueryData<{enabled:boolean}>(['privateNetworksFeature'])?.enabled);
  });
  const sections = available.filter(([,name])=>name.toLowerCase().includes(search?.toLowerCase().trim() ?? ""));
  const destination = (key:string) => ['general','account','users','telegram','placeholder','diagnostics','history','events','backups','update','migration'].includes(key) ? '/settings/'+key : '/'+key;
  const [dark,setDark] = useState(() => localStorage.getItem('theme') !== 'light');
  useEffect(() => {
    document.documentElement.dataset.theme = dark ? 'dark' : 'light';
    localStorage.setItem('theme', dark ? 'dark' : 'light');
  },[dark]);
  const { pathname } = useLocation();
  const segments = pathname.split('/').filter(Boolean);
  const health = useQuery({ queryKey: ['systemHealth'], enabled: user.role === 'admin', queryFn: async () => { const response = await apiFetch('/api/v1/system/health'); if (!response.ok) throw new Error('Статус недоступен'); return response.json() as Promise<{ status: string }> ; }, refetchInterval: 15000 });
  const status = health.isError ? 'unknown' : health.data?.status;
  const [root = '', child] = segments;
  const nested = root === 'settings' && child;
  const category = ['settings','wiki','help'].includes(root) ? 'Система'
    : !root || ['clients','nodes'].includes(root) ? 'Управление' : 'Сеть';
  const shortcuts: Record<string,string[]> = {
    nodes:['history','warp','routing'], protocols:['dns','routing','bypass'],
    dns:['routing','protocols'], routing:['dns','nodes','warp'], warp:['nodes','routing'],
    'private-networks':['clients','diagnostics'], bypass:['protocols','clients'],
    traffic:['clients','nodes'], clients:['nodes','traffic'], wiki:['settings','diagnostics'],
    settings:['diagnostics','events','backups'], diagnostics:['events','history','nodes'],
    backups:['update','migration'], migration:['backups','diagnostics'], update:['backups','events'],
    events:['diagnostics','history'], history:['nodes','events'], users:['clients','account'],
    telegram:['events','general'], general:['telegram','placeholder'], placeholder:['general'],
    account:['settings'],
  };
  const links = (shortcuts[child && root === 'settings' ? child : root] ?? [])
    .filter(key=>available.some(([id])=>id===key));
  return <><header className="app-topbar"><div className="bar-inner">
    <div className="topbar-breadcrumb">
      {nested ? <Link to="/settings"><ChevronLeft size={16}/>Настройки</Link>
        : root === 'traffic' ? <Link to="/"><ChevronLeft size={16}/>Обзор</Link> : <span>{category}</span>}
      <ChevronRight size={14}/><b>{nested ? names[child] : names[root] || 'Обзор'}</b>
    </div>
    <div className="topbar-account">
      <button className="flow-search" aria-label="Найти раздел" onClick={()=>setSearch('')}><Search size={16}/><span>Найти раздел · Ctrl K</span></button>
      {search !== null && <Drawer title="Перейти к разделу" onClose={()=>setSearch(null)}>
        <input autoFocus className="ui-input w-full" type="search" value={search} aria-label="Поиск раздела"
          onKeyDown={event=>{
            if(event.key==='Enter' && sections.length && !event.nativeEvent.isComposing){
              event.preventDefault();
              setSearch(null);
              navigate(destination(sections[0][0]));
            }
          }}
          onChange={event=>setSearch(event.target.value)} placeholder="Название раздела"/>
        {sections.map(([key,name])=><Link className="flow-item" key={key} to={destination(key)} onClick={()=>setSearch(null)}>{name}</Link>)}
        {!sections.length && <p>Раздел не найден</p>}
      </Drawer>}
      {user.role === 'admin' && <Link to="/settings/diagnostics" className="topbar-health">
        <i className={`status-dot ${status === 'error' ? 'status-error' : status === 'warning' ? 'status-warning' : status !== 'ok' ? 'status-unknown' : ''}`} />
        {status === 'ok' ? 'Система работает' : status === 'error' ? 'Есть проблемы' : status === 'warning' ? 'Есть замечания' : status === 'unknown' ? 'Статус недоступен' : 'Проверка системы'}
      </Link>}
      <button className="theme-control" onClick={()=>setDark(!dark)} aria-label={dark?'Светлая тема':'Тёмная тема'}>{dark?<Sun size={18}/>:<Moon size={18}/>}</button>
    </div>
  </div></header>
    {links.length > 0 && <nav className="flow-shortcuts" aria-label="Связанные разделы">
      {links.map(key=><Link key={key} to={destination(key)}>{names[key]}<ChevronRight size={14}/></Link>)}
    </nav>}
  </>;
}
