// DB-IP иногда возвращает только английское название. Код страны исключает совпадения одноимённых городов.
const cities = new Map([
  ['RU:barnaul', 'Барнаул'], ['RU:gornoaltaysk', 'Горно-Алтайск'], ['RU:gornoaltaisk', 'Горно-Алтайск'],
  ['RU:kemerovo', 'Кемерово'], ['RU:moscow', 'Москва'], ['RU:moskva', 'Москва'],
  ['RU:novosibirsk', 'Новосибирск'], ['RU:novosilikatnyy', 'Новосиликатный'],
  ['RU:omsk', 'Омск'], ['RU:pavlovsk', 'Павловск'], ['RU:uznezya', 'Узнезя'], ['RU:zavyalovo', 'Завьялово'],
  ['RU:saintpetersburg', 'Санкт-Петербург'], ['RU:stpetersburg', 'Санкт-Петербург'],
  ['RU:yekaterinburg', 'Екатеринбург'], ['RU:ekaterinburg', 'Екатеринбург'], ['RU:kazan', 'Казань'],
  ['RU:nizhnynovgorod', 'Нижний Новгород'], ['RU:nizhniynovgorod', 'Нижний Новгород'],
  ['RU:krasnoyarsk', 'Красноярск'], ['RU:chelyabinsk', 'Челябинск'], ['RU:samara', 'Самара'],
  ['RU:ufa', 'Уфа'], ['RU:rostovondon', 'Ростов-на-Дону'], ['RU:rostovnadonu', 'Ростов-на-Дону'],
  ['RU:krasnodar', 'Краснодар'], ['RU:perm', 'Пермь'], ['RU:voronezh', 'Воронеж'],
  ['RU:volgograd', 'Волгоград'], ['RU:tomsk', 'Томск'], ['RU:novokuznetsk', 'Новокузнецк'],
  ['RU:biysk', 'Бийск'], ['RU:rubtsovsk', 'Рубцовск'], ['RU:tyumen', 'Тюмень'], ['RU:irkutsk', 'Иркутск'],
  ['RU:sochi', 'Сочи'], ['RU:vladivostok', 'Владивосток'], ['RU:khabarovsk', 'Хабаровск'],
  ['FI:helsinki', 'Хельсинки'], ['DE:frankfurtammain', 'Франкфурт-на-Майне'], ['DE:berlin', 'Берлин'],
  ['NL:amsterdam', 'Амстердам'], ['PL:warsaw', 'Варшава'], ['KZ:almaty', 'Алматы'], ['BY:minsk', 'Минск'],
]);

export function cityName(location?: {country?: string; city?: string} | null) {
  if (!location?.city || !location.country) return location?.city;
  const key = location.city.toLowerCase().replace(/[ .'’ʼ-]/g, '');
  return cities.get(location.country.toUpperCase() + ':' + key) ?? location.city;
}

const regions = new Intl.DisplayNames(['ru'], {type: 'region', fallback: 'none'});

export function countryName(code?: string) {
  return code && /^[a-z]{2}$/i.test(code) ? regions.of(code.toUpperCase()) ?? code : code;
}
