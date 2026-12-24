export const trafficTimezone = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
export const trafficUrl = `/api/v1/system/traffic?tz=${encodeURIComponent(trafficTimezone)}`;
export const trafficKey = ['systemTraffic', trafficTimezone];
type Total = { total: number };
export type TrafficSummary = { today: Total; last_30_days: Total; all_time: Total; timezone: string; clients: { has_today?: boolean; today: Total; last_30_days: Total; recorded_total: number; history_since: string | null; partial_today: boolean; partial_30_days: boolean } };
