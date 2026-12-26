import React, { useState } from 'react';
import { NavLink } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { LayoutDashboard, Users, Server, Route, Settings, LogOut, Menu, X, Cloud, Radio, Network, ShieldCheck, PanelLeftClose, PanelLeftOpen, BookOpen } from 'lucide-react';
import { useCurrentUser } from '../contexts/AuthContext';
import { apiFetch } from '../utils/api';

interface SystemInfo {
  hostname: string;
  version: string;
}
interface SidebarProps {
  onLogout: () => void;
}

const Sidebar: React.FC<SidebarProps> = ({ onLogout }) => {
  const user = useCurrentUser();
  const isAdmin = user.role === "admin";
  const feature=useQuery({queryKey:['privateNetworksFeature'],enabled:isAdmin&&user.username==='admin',queryFn:async()=>{const r=await apiFetch('/api/v1/private-networks/feature');if(!r.ok)throw new Error('Не удалось получить состояние модуля');return r.json() as Promise<{enabled:boolean}>;}});
  const [mobileOpen, setMobileOpen] = useState(false);
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem('sidebar-collapsed') === 'true');
  const toggleCollapsed = () => setCollapsed(value => { localStorage.setItem('sidebar-collapsed', String(!value)); return !value; });

  const { data: sysInfo } = useQuery<SystemInfo>({
    queryKey: ['systemInfo'], enabled: isAdmin,
    queryFn: async () => {
      const res = await apiFetch('/api/v1/system/info');
      if (!res.ok) return { hostname: 'md-next-master', version: '' };
      return res.json();
    }
  });
  const menuItems = [
    { icon: LayoutDashboard, label: 'Обзор', to: '/' },
    { icon: Users, label: 'Клиенты', to: '/clients' },
    { icon: Server, label: 'Узлы', to: '/nodes' },
    { icon: Radio, label: 'Протоколы', to: '/protocols' },
    { icon: Network, label: 'DNS', to: '/dns' },
    ...(isAdmin && user.username === 'admin' && feature.data?.enabled ? [{ icon: ShieldCheck, label: 'Приватные сети', to: '/private-networks' }] : []),
    { icon: Route, label: 'Маршрутизация', to: '/routing' },
    { icon: Cloud, label: 'WARP', to: '/warp' },
    { icon: ShieldCheck, label: 'Обход БС', to: '/bypass' },
    { icon: Settings, label: 'Настройки', to: '/settings' },
    { icon: BookOpen, label: 'Wiki', to: '/wiki' },
  ].filter(item => isAdmin || item.to === '/clients' || item.to === '/nodes' || item.to === '/settings');

  const sidebarContent = (
    <div className={`app-sidebar flex flex-col h-full text-white w-60 transition-[width] ${collapsed ? 'lg:w-20 sidebar-collapsed' : ''}`}>
      <div className="sidebar-brand">
        <img className={collapsed ? 'brand-letter' : 'brand-wordmark'}
          src={collapsed ? '/assets/md-next-mark.svg' : '/assets/md-next-logo.svg'} alt="MD-Next"
          title={isAdmin ? [sysInfo?.hostname,sysInfo?.version].filter(Boolean).join(' · ') : user.username} />
        {isAdmin && sysInfo?.version && <span className={`sidebar-version ${collapsed ? 'lg:hidden' : ''}`}>v{sysInfo.version.replace(/^v/i, '')}</span>}
        <button onClick={toggleCollapsed} aria-label={collapsed ? 'Развернуть меню' : 'Свернуть меню'} aria-expanded={!collapsed} className="hidden lg:flex">
          {collapsed ? <PanelLeftOpen size={16}/> : <PanelLeftClose size={16}/>}
        </button>
      </div>
      <nav aria-label="Основная навигация" className="sidebar-scroll flex-1 p-3 space-y-1 overflow-y-auto">
        {menuItems.map((item) => (
          <React.Fragment key={item.to}>
          {['/', '/protocols', '/settings'].includes(item.to) && <div className={`sidebar-group-label ${collapsed ? 'lg:hidden' : ''}`}>{item.to === '/' ? 'Управление' : item.to === '/protocols' ? 'Сеть' : 'Система'}</div>}
          <NavLink
            key={item.to}
            to={item.to}
            end={item.to === '/'}
            title={item.label}
            aria-label={item.label}
            onClick={() => setMobileOpen(false)}
            className={({ isActive }) =>
              `flex items-center gap-3 px-3 py-2.5 rounded-xl transition-all text-sm font-medium ${collapsed ? 'lg:justify-center lg:gap-0' : ''} ${
                isActive
                  ? 'sidebar-item-active text-white'
                  : 'text-neutral-300 hover:bg-white/5 hover:text-white'
              }`
            }
          >
            <item.icon className="w-5 h-5 shrink-0" />
            <span className={collapsed ? 'lg:hidden' : ''}>{item.label}</span>
          </NavLink>
          </React.Fragment>
        ))}
      </nav>

      <div className="sidebar-footer">
        <NavLink to="/settings/account" title={user.username} onClick={() => setMobileOpen(false)} className="sidebar-account sidebar-footer-row"><span className="account-avatar">{user.username.charAt(0).toUpperCase()}</span><span className="sidebar-footer-label"><b>{user.username}</b><small>{isAdmin ? 'Администратор' : 'Субадминистратор'}</small></span></NavLink>
        <button
          onClick={onLogout}
          title="Выйти"
          aria-label="Выйти"
          className="sidebar-footer-row sidebar-footer-action"
        >
          <span className="sidebar-footer-icon"><LogOut size={18} /></span>

        </button>
      </div>
    </div>
  );

  return (
    <>
      <div className="lg:hidden fixed top-4 left-4 z-40">
        <button
          onClick={() => setMobileOpen(!mobileOpen)}
          aria-label={mobileOpen ? 'Закрыть меню' : 'Открыть меню'}
          aria-expanded={mobileOpen}
          className="p-2 bg-[#122b29] text-white rounded-xl shadow-lg border border-white/10"
        >
          {mobileOpen ? <X className="w-6 h-6" /> : <Menu className="w-6 h-6" />}
        </button>
      </div>

      {mobileOpen && (
        <div
          className="lg:hidden fixed inset-0 bg-neutral-900/60 backdrop-blur-sm z-30"
          onClick={() => setMobileOpen(false)}
        >
          <div className="h-full w-60" onClick={(e) => e.stopPropagation()}>
            {sidebarContent}
          </div>
        </div>
      )}

      <div className="hidden lg:block shrink-0 sticky top-0 h-dvh">
        {sidebarContent}
      </div>
    </>
  );
};

export default Sidebar;
