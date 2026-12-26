const statusText: Record<string, string> = {
  ok: 'В порядке', warning: 'Есть замечания', error: 'Ошибка',
  disabled: 'Отключено', not_configured: 'Не настроено',
  online: 'Онлайн', healthy: 'В порядке', unhealthy: 'Недоступна',
  unavailable: 'Недоступна',
  connected: 'Работает',
  disconnected: 'Отключено',
  offline: 'Недоступна',
  degraded: 'Есть проблемы',
  running: 'Работает', inactive: 'Отключено', failed: 'Ошибка',
  proxy: 'Прокси', warp: 'WARP',
  direct: 'Напрямую', block: 'Блокировать',
  connecting: 'Подключается', unknown: 'Неизвестно',
};

export const translateStatus = (value?: string | null): string => {
  if (!value) return 'Неизвестно';
  const normalized = value.toLowerCase();
  return statusText[normalized] || value;
};

export const formatNumber = (value: number, maximumFractionDigits = 0): string =>
  value.toLocaleString('ru-RU', { maximumFractionDigits });

export const formatBytes = (bytes: number): string => {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 Б';
  const units = ['Б', 'КБ', 'МБ', 'ГБ', 'ТБ'];
  const index = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1);
  return `${(bytes / 1024 ** index).toLocaleString('ru-RU', { maximumFractionDigits: 1 })} ${units[index]}`;
};

export const formatSpeed = (bytesPerSecond: number): string => {
  if (bytesPerSecond < 1024) return `${formatNumber(bytesPerSecond)} Б/с`;
  if (bytesPerSecond < 1024 ** 2) return `${(bytesPerSecond / 1024).toLocaleString('ru-RU', { maximumFractionDigits: 1 })} КБ/с`;
  return `${(bytesPerSecond / 1024 ** 2).toLocaleString('ru-RU', { maximumFractionDigits: 1 })} МБ/с`;
};

// Старые версии API возвращают время журнала в UTC без суффикса.
export const eventTime = (ts: string): Date =>
  new Date(/Z$|[+-]\d{2}:?\d{2}$/i.test(ts) ? ts : ts + 'Z');

export const formatDateTime = (value: string | Date): string =>
  new Date(value).toLocaleString('ru-RU');

const categoryText: Record<string, string> = {
  auth: 'Вход', security: 'Безопасность', client: 'Клиенты', profile: 'Профили',
  traffic: 'Трафик', node: 'Узлы', node_invite: 'Приглашения узлов', cluster: 'Кластер',
  xray: 'Xray', awg: 'AmneziaWG', mtproto: 'Telegram MTProto', warp: 'WARP', telegram: 'Telegram', service: 'Сервис',
};
export const translateCategory = (category: string): string => categoryText[category] || category;

const profileText: Record<string, string> = {
  vless_reality_tcp: 'VLESS Reality TCP', vless_xhttp_reality: 'VLESS XHTTP Reality',
  vless_xhttp_tls: 'VLESS XHTTP TLS', hysteria2: 'Hysteria 2', awg: 'AmneziaWG', mtproto: 'Telegram MTProto',
};
export const translateProfile = (kind: string): string => profileText[kind] || kind;
