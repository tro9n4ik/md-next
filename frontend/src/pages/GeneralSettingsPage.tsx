import { PanelsTopLeft, Settings } from 'lucide-react';
import { Link } from 'react-router-dom';
import PanelCard from '../components/ui/PanelCard';
import PrivateNetworksSettings from '../components/PrivateNetworksSettings';
export default function GeneralSettingsPage() {
  return <section className="settings-general"><h1>Основные</h1>
    <div className="panel-grid">
      <PanelCard icon={<Settings/>} title="Панель управления" subtitle="Язык и часовой пояс устройства"
        facts={[['Часовой пояс', Intl.DateTimeFormat().resolvedOptions().timeZone],['Язык','Русский']]}>
        <Link className="panel-action" to="/settings/account">Учётная запись</Link>
      </PanelCard>
      <PanelCard icon={<PanelsTopLeft/>} title="Страница пользователя"
        facts={[[ 'Подписка', 'Название в приложении' ], [ 'Рекомендации', <Link key="recommendations" to="/settings/recommendations">Редактировать ссылки</Link> ]]}>
        <Link className="panel-action" to="/settings/subscription">Редактировать страницу</Link>
      </PanelCard>
    <PrivateNetworksSettings />
    </div>
  </section>;
}
