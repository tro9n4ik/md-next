import { Settings } from 'lucide-react';
import { Link } from 'react-router-dom';
import PanelCard from '../components/ui/PanelCard';
import SubscriptionSettings from '../components/SubscriptionSettings';
import PrivateNetworksSettings from '../components/PrivateNetworksSettings';
export default function GeneralSettingsPage() {
  return <section className="settings-general"><h1>Основные</h1>
    <div className="panel-grid">
      <PanelCard icon={<Settings/>} title="Панель управления" subtitle="Основные"
        facts={[['Часовой пояс', Intl.DateTimeFormat().resolvedOptions().timeZone],['Язык','Русский']]}>
        <Link className="panel-action" to="/settings/account">Учётная запись</Link>
      </PanelCard>
      <SubscriptionSettings />
    <PrivateNetworksSettings />
    </div>
  </section>;
}
