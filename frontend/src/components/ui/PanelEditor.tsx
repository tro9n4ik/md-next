import { useState, type ComponentProps, type ReactNode } from 'react';
import PanelCard from './PanelCard';
import Drawer from './Drawer';

type Props = Omit<ComponentProps<typeof PanelCard>, 'onConfigure'> & {
  busy?: boolean;
  actions?: ReactNode;
  onDismiss?: () => void;
};

export default function PanelEditor({children, actions, busy, onDismiss, ...card}: Props) {
  const [open, setOpen] = useState(false);
  return <>
    <PanelCard {...card} onConfigure={() => setOpen(true)}>{actions}</PanelCard>
    <Drawer open={open} title={card.title} busy={busy} onClose={() => {
      onDismiss?.();
      setOpen(false);
    }}>{children}</Drawer>
  </>;
}
