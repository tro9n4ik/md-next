import SubscriptionSettings from '../components/SubscriptionSettings';
import PrivateNetworksSettings from '../components/PrivateNetworksSettings';
export default function GeneralSettingsPage() {
  return <section className="settings-general">
    <SubscriptionSettings />
    <PrivateNetworksSettings />
  </section>;
}
