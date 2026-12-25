type Sample = { up?: number | null; down?: number | null; seconds?: number | null };

// Как в сборщике метрик, для дуплексного канала берём большее из двух направлений.
export function channelMbps(sample?: Sample) {
  if (sample?.up == null || sample.down == null || !sample.seconds || sample.seconds < 0) return null;
  return Math.max(sample.up, sample.down) * 8 / sample.seconds / 1_000_000;
}

export function measuredLoad(sample: Sample | undefined, measured: {to_node:number;to_panel:number}) {
  if (sample?.up == null || sample.down == null || !sample.seconds || sample.seconds < 0 ||
      measured.to_node <= 0 || measured.to_panel <= 0) return null;
  return Math.max(sample.up / measured.to_node, sample.down / measured.to_panel) * 8 / sample.seconds / 10_000;
}

export function formatLoad(percent: number) {
  if (percent > 0 && percent < 0.1) return '< 0,1 %';
  return percent.toLocaleString('ru-RU', { maximumFractionDigits: 1 }) + ' %';
}

export function formatChannelSpeed(mbps: number) {
  const scale = mbps >= 1000 ? 1000 : mbps >= 1 || mbps === 0 ? 1 : mbps >= 0.001 ? 0.001 : 0.000001;
  const unit = scale === 1000 ? 'Гбит/с' : scale === 1 ? 'Мбит/с' : scale === 0.001 ? 'кбит/с' : 'бит/с';
  return (mbps / scale).toLocaleString('ru-RU', { maximumFractionDigits: 2 }) + ' ' + unit;
}
