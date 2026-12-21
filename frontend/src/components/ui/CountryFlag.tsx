import { useContext } from 'react';
import { FlagUrls } from '../../contexts/FlagUrls';

export default function CountryFlag({ code }: { code?: string | null }) {
  const flags = useContext(FlagUrls);
  const country = code?.trim().toUpperCase();
  if (!country || !/^[A-Z]{2}$/.test(country)) return <span title="Страна ещё не определена" aria-label="Страна ещё не определена">🌐</span>;

  const flag = flags[country];
  return <span className="inline-flex shrink-0 items-center gap-1.5 rounded-md bg-neutral-100 px-1.5 py-0.5 text-xs font-medium" title={`Страна выхода: ${country}`} aria-label={`Страна выхода: ${country}`}>
    {flag && <img src={flag} alt="" width={20} height={15} className="rounded-sm ring-1 ring-black/10" />}
    <span>{country}</span>
  </span>;
}
