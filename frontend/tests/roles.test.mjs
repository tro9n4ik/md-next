import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { createRequire } from 'node:module';
import ts from 'typescript';
const require = createRequire(import.meta.url);
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { MemoryRouter, Routes, Route } = require('react-router-dom');
const { QueryClient, QueryClientProvider } = require('@tanstack/react-query');
for (const extension of ['.ts', '.tsx']) {
  require.extensions[extension] = (module, filename) => module._compile(ts.transpileModule(fs.readFileSync(filename, 'utf8'), { compilerOptions: {
    module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true, target: ts.ScriptTarget.ES2022,
  } }).outputText, filename);
}
globalThis.localStorage = { getItem: () => null };
const { AuthContext } = require('../src/contexts/AuthContext.ts');
const Sidebar = require('../src/components/Sidebar.tsx').default;
const ClientsTable = require('../src/components/ClientsTable.tsx').default;
const ClientAccessPage = require('../src/pages/ClientAccessPage.tsx').default;
const ClientExitRoute = require('../src/components/ClientExitRoute.tsx').default;
const UsersPage = require('../src/pages/UsersPage.tsx').default;
const { AccountEditor } = require('../src/pages/UsersPage.tsx');
const UpdatePage = require('../src/pages/UpdatePage.tsx').default;
const MigrationTransfer = require('../src/components/MigrationTransfer.tsx').default;
const WarpPage = require('../src/pages/WarpPage.tsx').default;
const WarpUplinkCard = require('../src/components/WarpUplinkCard.tsx').default;
const SettingsPage = require('../src/pages/SettingsPage.tsx').default;
const AccountPage = require('../src/pages/AccountPage.tsx').default;
const HelpPage = require('../src/pages/HelpPage.tsx').default;
const { wikiArticles, wikiCategories, findWikiArticles } = require('../src/data/wiki.ts');
const { NodesManager } = require('../src/components/NodesManager.tsx');
const Metrics = require('../src/components/Metrics.tsx').default;
const DashboardPage = require('../src/pages/DashboardPage.tsx').default;
const { panelPolling, panelPollNotice } = require('../src/utils/panelPolling.ts');
const subadmin = { id: 2, username: 'issuer', role: 'subadmin', view_all_clients: false, can_issue_subscriptions: true, can_delete_subscriptions: false, can_pause_subscriptions: false };
const admin = { ...subadmin, id: 1, username: 'admin', role: 'admin' };

test('Старая нода остаётся в списке без управления агентом', () => {
  const query = fixture();
  query.setQueryData(['nodes'], [{id: 1, name: 'Существующий узел', host: '192.0.2.1', port: 443, protocol: 'vless', transport: 'mdnt', status: 'healthy', is_enabled: true, ping_ms: 30}]);
  const html = render(NodesManager, admin, query);
  assert.match(html, /Существующий узел/);
  assert.doesNotMatch(html, /KedrLink|Проверить агент|Go-агент/);
  query.clear();
});

test('Сбой опроса сохраняет последние данные и отличается от ответа об офлайне', () => {
  const query = fixture();
  query.setDefaultOptions({ queries: { retryOnMount: false } });
  const nodes = [{ id: 1, name: 'Тестовая нода', host: '192.0.2.10', is_enabled: true, status: 'offline' }];
  query.setQueryData(['nodes'], nodes);
  const offline = render(Metrics, admin, query);
  assert.match(offline, /Тестовая нода/);
  assert.match(offline, /Недоступна/);
  assert.doesNotMatch(offline, /Не удалось обновить/);
  query.getQueryCache().find({ queryKey: ['nodes'] }).setState({ status: 'error', error: new Error('502'), fetchFailureCount: 3 });
  const cached = render(Metrics, admin, query);
  assert.match(cached, /Тестовая нода/);
  assert.match(cached, /Показаны последние полученные данные/);
  assert.match(render(DashboardPage, admin, query), /Показаны последние полученные данные/);
  query.removeQueries({ queryKey: ['nodes'] });
  query.setQueryData(['nodes'], []);
  query.getQueryCache().find({ queryKey: ['nodes'] }).setState({ status: 'error', data: undefined, error: new Error('502'), fetchFailureCount: 3 });
  const failed = render(Metrics, admin, query);
  assert.match(failed, /Не удалось обновить данные панели/);
  assert.doesNotMatch(failed, /Узлов пока нет|>прямой</);
  query.setQueryData(['nodes'], []);
  query.setQueryData(['clusterRoute'], { active_node: null });
  const recovered = render(Metrics, admin, query);
  assert.match(recovered, /Узлов пока нет/);
  assert.match(recovered, />прямой</);
});

test('Повтор опроса ограничен двумя попытками и увеличивает задержку', async (t) => {
  const polling = panelPolling('/api/v1/nodes');
  const signal = new AbortController().signal;
  const fetch = t.mock.method(globalThis, 'fetch', async () => new Response(null, { status: 503 }));
  await assert.rejects(() => polling.queryFn({ signal }), error => {
    assert.equal(polling.retry(0, error), true);
    assert.equal(polling.retry(1, error), true);
    assert.equal(polling.retry(2, error), false);
    return true;
  });
  fetch.mock.mockImplementation(async () => new Response(null, { status: 403 }));
  await assert.rejects(() => polling.queryFn({ signal }), error => !polling.retry(0, error));
  assert.deepEqual([0, 1, 10].map(polling.retryDelay), [1000, 2000, 4000]);
  assert.match(panelPollNotice({ data: [], failureCount: 1, isError: false }), /Повторяем запрос/);
  assert.doesNotMatch(panelPollNotice({ data: [], failureCount: 2, isError: false }), /Не удалось/);
  assert.match(panelPollNotice({ data: [], failureCount: 3, isError: true }), /Не удалось/);
});
function fixture(clientOverrides = {}) {
  const query = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const client = { id: 123, name: 'Issued client', phone: '', email: '', is_active: true, access_allowed: true,
    expires_at: null, profiles: [], connected_protocols: [], monthly_traffic_used: 0, monthly_traffic_limit: 0,
    cdn_monthly_traffic_used: 0, cdn_monthly_traffic_limit: 0, traffic_total: 0, connection_status: 'offline', can_delete: false, can_pause: false, ...clientOverrides };
  query.setQueryData(['clients', '', 'all', 'created', 'desc', '', '', true], [client]);
  query.setQueryData(['clients', '', 'all', 'created', 'desc', '', '', false], [client]);
  query.setQueryData(['clientProfiles', 123], { client, access: [], adblock_enabled: false,
    profiles: [{ id: 456, kind: 'vless_reality_tcp', label: 'Reality TCP', data: 'vless://test-profile', is_enabled: true, key_available: true }],
    subscription_url: 'https://vpn.example/sub/test-subscription' });
  return query;
}
function render(component, user, query = fixture(), location) {
  const path = location ?? (component === ClientAccessPage ? '/clients/123/access' : '/');
  return renderToStaticMarkup(React.createElement(QueryClientProvider, { client: query },
    React.createElement(AuthContext.Provider, { value: user },
      React.createElement(MemoryRouter, { initialEntries: [path] },
        React.createElement(Routes, null, React.createElement(Route, {
          path: component === ClientAccessPage ? '/clients/:id/access' : '*',
          element: React.createElement(component, { onLogout: () => {} }),
        }))))));
}

test('Переезд показывает код ошибки, этап и безопасный журнал VPS', () => {
  const query=fixture();
  query.setQueryData(['migration-job'], {phase:'error',stage:'INSTALL_AWG',error_code:'MIG_INSTALL',exit_code:1,message:'Установка остановлена',source_fenced:false,activation_started:false,
    history:[{stage:'TARGET_APT_UPGRADE',message:'Обновляем ОС перед установкой панели.',at:1700000000},{stage:'INSTALL_AWG',message:'Установка AmneziaWG.',at:1700000010}]});
  query.setQueryData(['migration-packages'],[]);
  const html=render(MigrationTransfer,admin,query);
  assert.match(html,/MIG_INSTALL/);
  assert.match(html,/Установка остановлена/);
  assert.doesNotMatch(html,/role="log"/);
  assert.match(html,/Начать переезд/);
  assert.doesNotMatch(html,/Email администратора|Пароль комплекта|Финальная синхронизация<\/button>/);
  assert.doesNotMatch(html,/Этап запущен/);
  query.clear();
});

test('После потери ответа активации доступна проверка завершения без повторного переключения', () => {
  const query=fixture();
  query.setQueryData(['migration-job'], {phase:'error',stage:'acknowledging',message:'Подтверждение потеряно',activation_started:true,can_reconcile:true,managed:true,target:{host:'8.8.8.8',port:22,fingerprint:'test'}});
  const html=render(MigrationTransfer,admin,query);
  assert.match(html,/Проверить завершение/);
  assert.match(html,/Этап: Подтверждение завершения/);
  assert.doesNotMatch(html,/Начать переезд|>Подтвердить<|>Отменить</);
  query.clear();
});

test('Активация остаётся активным этапом и блокирует повторную проверку', () => {
  const query=fixture();
  query.setQueryData(['migration-job'], {phase:'activating',message:'Активация',activation_started:true,can_reconcile:true});
  const html=render(MigrationTransfer,admin,query);
  assert.match(html,/role="progressbar"/);
  assert.match(html,/disabled=""[^>]*>Проверить завершение/);
  query.clear();
});

test('Перенос показывает ожидание перезагрузки в активной консоли', () => {
  const query=fixture();
  query.setQueryData(['migration-job'], {phase:'rebooting',message:'Ожидаем перезагрузку нового VPS.',history:[{stage:'TARGET_REBOOT_WAIT',message:'Ожидаем перезагрузку нового VPS.',at:1700000010}]});
  query.setQueryData(['migration-packages'],[]);
  const html=render(MigrationTransfer,admin,query);
  assert.match(html,/role="progressbar"/);
  assert.doesNotMatch(html,/migration-console/);
  assert.match(html,/Ожидаем перезагрузку нового VPS/);
  query.clear();
});

function uplinkFixture(overrides = {}) {
  const query = fixture();
  query.setQueryData(['warp-uplink'], {enabled: true, ready: true, paused: false, preparing: false,
    can_prepare: true, node_id: 1, node_name: 'Первая нода', job: {phase: 'ready', installed: true}, check: null, ...overrides});
  return query;
}

function exitFixture(nodeId = null) {
  const node = { id: 1, name: 'Германия', country_code: 'DE', status: 'healthy', is_enabled: true, selectable: true, ping_ms: 55, assigned_clients: 8, following_clients: 12 };
  const second = { ...node, id: 2, name: 'Нидерланды', country_code: 'NL', assigned_clients: 3, following_clients: 0 };
  const route = { mode: nodeId === null ? 'common' : 'node', node_id: nodeId, node: nodeId === 2 ? second : node, status: 'healthy' };
  const query = fixture({ exit_route: route });
  const options = { nodes: [node, second], common: { mode: 'node', node }, common_clients: 12, total_clients: 23 };
  query.setQueryData(['clientExitOptions'], options);
  query.setQueryData(['clientExitRoute', 123], { ...options, route });
  return query;
}

test('Индивидуальный выход объясняет приоритет, протоколы и сохранение ссылки', () => {
  const html = render(() => React.createElement(ClientExitRoute, { clientId: 123, clientName: 'Ирина' }), admin, exitFixture(2));
  for (const phrase of ['Персональный маршрут', 'Нидерланды', 'Закреплено', 'По общему', 'Блокировка рекламы', 'приоритет', 'Telegram MTProto использует общий выход']) assert.ok(html.includes(phrase), phrase);
  assert.match(html, /aria-label="Путь трафика"/);
  assert.doesNotMatch(html, /type="checkbox"/);
});

test('Общий маршрут остаётся исходным, редактирование скрыто от субадминистратора', () => {
  const html = render(ClientAccessPage, admin, exitFixture());
  assert.match(html, /Сейчас: Германия/);
  assert.match(html, /Сохранить маршрут/);
  assert.doesNotMatch(render(ClientAccessPage, subadmin, exitFixture(2)), /Персональный маршрут|Сохранить маршрут/);
});

test('В списке клиентов есть маршрут и фильтр выходов без адресов нод', () => {
  const html = render(ClientsTable, admin, exitFixture(2));
  assert.match(html, /Изменить выход клиента Issued client/);
  assert.match(html, /Фильтр по выходу/);
  assert.match(html, /Своя нода/);
  assert.match(html, /Нидерланды/);
  const limited = render(ClientsTable, subadmin, exitFixture(2), '/?exit=2');
  assert.match(limited, /Issued client/);
  assert.doesNotMatch(limited, /Фильтр по выходу|Изменить выход клиента|Нидерланды|Своя нода/);
});

test('Канал к нодам отделён от пресетов и объясняет маршрут и границы ускорения', () => {
  const html = render(WarpUplinkCard, admin, uplinkFixture());
  assert.match(html, /aria-label="Маршрут при включённом канале WARP"/);
  assert.match(html, /Основной сервер/);
  assert.match(html, /Локальный WARP/);
  assert.match(html, /Первая нода/);
  assert.match(html, /не гарантирует увеличение скорости/);
  assert.match(html, /Отдельно от пресетов сервисов/);
  assert.match(html, /Проверить канал/);
  assert.match(html, /aria-checked="true" aria-label="Канал к нодам через WARP"/);
});

test('Без готового локального подключения канал нельзя включить; доступна подготовка', () => {
  const html = render(WarpUplinkCard, admin, uplinkFixture({enabled: false, ready: false, job: {phase: 'idle', installed: false}}));
  assert.match(html, /aria-checked="false" aria-label="Канал к нодам через WARP" disabled=""/);
  assert.match(html, /Подготовить WARP/);
  assert.match(html, /зарегистрирует WARP через выбранную ноду/);
});

test('Подготовка не запрещает отключить уже включённый канал', () => {
  const html = render(WarpUplinkCard, admin, uplinkFixture({ready: false, preparing: true, job: {phase: 'connecting', message: 'Подключаем WARP'}}));
  const toggle = html.match(/<button[^>]*role="switch"[^>]*>/)[0];
  assert.doesNotMatch(toggle, / disabled=""/);
  assert.match(html, /Подготовка продолжится, даже если закрыть страницу/);
});

test('Прямой выход сохраняет включение канала и показывает ожидание ноды', () => {
  const html = render(WarpUplinkCard, admin, uplinkFixture({paused: true, node_id: null, node_name: 'Нода не выбрана', can_prepare: false}));
  assert.match(html, /Ожидает ноду/);
  assert.match(html, /Настройка канала сохранена/);
  assert.match(html, /Выбрать активную ноду/);
  assert.match(html, /aria-checked="true"/);
});
test('WARP показывает результат Gemini и объясняет границы автоматической смены IP', () => {
  const query = fixture();
  query.setQueryData(['warp-status'], {enabled: true, controls_ready: true, node_id: 1, name: 'Первая нода', ipv4_only: true});
  query.setQueryData(['warp-presets'], {presets: []});
  query.setQueryData(['warp-gemini-monitor'], {enabled: true, node_id: 1, node_name: 'Первая нода', result: {
    status: 'region_blocked', message: 'Gemini явно сообщил, что регион выхода не поддерживается.',
    ip: '104.28.1.2', country: 'DE', warp: 'on', checked_at: 10000,
    rotation_note: 'WARP переподключён; Cloudflare сохранил прежний IP.',
  }});
  const html = render(WarpPage, admin, query);
  assert.match(html, /Автопроверка Gemini/);
  assert.match(html, /Проверить Gemini/);
  assert.match(html, /регион выхода не поддерживается/);
  assert.match(html, /Cloudflare сохранил прежний IP/);
  assert.match(html, /Страна IP по Cloudflare: <b>Германия \(DE\)/);
  assert.match(html, /WARP: подтверждён/);
  assert.match(html, /Региональный отказ Gemini/);
  assert.match(html, /border-red-600/);
  assert.match(html, /Ручная проверка показывает результат и не переподключает WARP/);
  assert.match(html, /не более 3 попыток за 6 часов/);
});
test('Открытая страница Gemini не становится зелёным подтверждением доступа', () => {
  const query = fixture();
  query.setQueryData(['warp-status'], {enabled: true, controls_ready: true, node_id: 1, name: 'Нода NL'});
  query.setQueryData(['warp-presets'], {presets: []});
  query.setQueryData(['warp-gemini-monitor'], {enabled: true, node_id: 1, node_name: 'Нода NL', result: {
    status: 'page_loaded', message: 'Публичная страница открылась.', country: 'DE', warp: 'on', checked_at: 10000,
  }});
  const html = render(WarpPage, admin, query);
  assert.match(html, /Страница Gemini открылась · регион Google не определён/);
  assert.match(html, /Германия \(DE\)/);
  assert.match(html, /border-amber-500/);
  assert.doesNotMatch(html, /border-emerald-600/);
  assert.match(html, /а не регион аккаунта Google/);
});
test('WARP сообщает о приостановке мониторинга при выключенном выходе', () => {
  const query = fixture();
  query.setQueryData(['warp-status'], {enabled: false, controls_ready: false, node_id: 1, name: 'Нода'});
  query.setQueryData(['warp-presets'], {presets: []});
  query.setQueryData(['warp-gemini-monitor'], {enabled: false, node_id: 1, node_name: 'Нода', result: {}});
  const html = render(WarpPage, admin, query);
  assert.match(html, /Пока WARP выключен, автопроверка приостановлена/);
  assert.match(html, /disabled=""[^>]*>Проверить Gemini/);
});

test('Прямой выход показывает паузу WARP и сохраняет выбранный пресет', () => {
  const query = fixture();
  query.setQueryData(['warp-status'], {enabled: false, paused: true, node_id: null, controls_ready: false, name: 'Нода не выбрана'});
  query.setQueryData(['warp-presets'], {presets: [{key: 'gemini', title: 'Gemini', description: 'Сервис', domains: [], state: {total: 1, missing: 0, extra: 0}}]});
  query.setQueryData(['warp-gemini-monitor'], {enabled: true, node_id: null, node_name: '', result: {}});
  const html = render(WarpPage, admin, query);
  assert.match(html, /WARP приостановлен/);
  assert.match(html, /Прямой выход · пресеты WARP временно не применяются/);
  assert.match(html, /Выбран · WARP приостановлен/);
  assert.match(html, /При прямом выходе автопроверка приостановлена вместе с WARP/);
});
test('Неизвестный ответ Gemini не подменяет страну выхода названием ноды', () => {
  const query = fixture();
  query.setQueryData(['warp-status'], {enabled: true, node_id: 1, name: 'Нода NL'});
  query.setQueryData(['warp-presets'], {presets: []});
  query.setQueryData(['warp-gemini-monitor'], {enabled: true, node_id: 1, node_name: 'Нода NL', result: {
    status: 'unknown', message: 'Ответ не получен.',
  }});
  const html = render(WarpPage, admin, query);
  assert.match(html, /Результат проверки не определён/);
  assert.match(html, /Страна IP по Cloudflare: <b>не определена/);
  assert.match(html, /WARP: не проверен/);
  assert.doesNotMatch(html, /Нидерланды/);
});
test('Настройки в меню доступны всем, служебные разделы переехали внутрь', () => {
  const html = render(Sidebar, subadmin);
  assert.match(html, /href="\/clients"/);
  assert.match(html, /href="\/settings\/account"/);
  assert.match(html, /href="\/settings"/);
  assert.match(html, /href="\/nodes"/);
  const full = render(Sidebar, admin);
  for (const path of ['warp', 'routing', 'wiki']) {
    assert.doesNotMatch(html, new RegExp('href="/' + path));
    assert.match(full, new RegExp('href="/' + path));
  }
  for (const path of ['account', 'events', 'diagnostics', 'history', 'help']) assert.doesNotMatch(full, new RegExp(`href="/${path}"`));
});

test('Субадминистратор видит публичные узлы без адресов и управления', () => {
  const query = fixture();
  query.setQueryData(['publicNodes'], [
    { id: 1, name: 'Публичный узел', country: 'NL', status: 'healthy', is_online: true },
    { id: 2, name: 'Резерв', country: null, status: 'offline', is_online: false },
  ]);
  // Private cached results from other screens must never be used by this view.
  query.setQueryData(['nodes'], [{ id: 3, name: 'Служебная запись', host: '192.0.2.99' }]);
  const html = render(NodesManager, subadmin, query);
  assert.match(html, /Публичный узел/);
  assert.match(html, /Скрыт политикой доступа/);
  assert.match(html, /В сети/);
  assert.match(html, /Не в сети/);
  assert.doesNotMatch(html, /192\.0\.2\.99|Служебная запись|Добавить ноду|Сделать активной|Приглашения|Текущий выход/);
  assert.equal(query.getQueryCache().find({ queryKey: ['clusterRoute'] }), undefined);
  assert.equal(query.getQueryCache().find({ queryKey: ['nodeInvites'] }), undefined);
  query.clear();
});

test('Неполные сетевые параметры не ломают отображение узла', () => {
  const query = fixture();
  query.setQueryData(['nodes'], [{ id: 1, name: 'Нода без адреса', host: null, protocol: null, status: 'healthy' }]);
  const html = render(NodesManager, admin, query);
  assert.match(html, /Нода без адреса/);
  assert.match(html, /Скрыт политикой доступа/);
  query.clear();
});
test('Субадминистратор видит только личные настройки, администратор — все разделы', () => {
  for (const location of ['/settings', '/settings/diagnostics', '/settings/account']) {
    const limited = render(SettingsPage, subadmin, fixture(), location);
    const full = render(SettingsPage, admin, fixture(), location);
    assert.match(limited, /href="\/settings\/account"/);
    for (const path of ['users', 'telegram', 'placeholder', 'diagnostics', 'history', 'events', 'backups', 'update', 'migration']) {
      assert.doesNotMatch(limited, new RegExp(`href="/settings/${path}"`));
    }
    const paths = location === '/settings' ? ['users', 'telegram', 'placeholder'] : location === '/settings/diagnostics' ? ['diagnostics', 'history', 'events', 'backups', 'update', 'migration'] : ['account'];
    for (const path of paths) assert.match(full, new RegExp(`href="/settings/${path}"`));
    for (const title of ['Панель', 'Обслуживание', 'Личное']) assert.match(full, new RegExp(`>${title}</a>`));
  }
});
test('Пароль и 2FA в личной учётной записи всегда раскрыты', () => {
  const query = fixture(); query.setQueryData(['me'], {id: 1, username: 'admin', totp_enabled: false});
  const html = render(AccountPage, admin, query);
  assert.match(html, /Текущий пароль/);
  assert.match(html, /Двухфакторная аутентификация/);
  assert.doesNotMatch(html, /<details|<summary/);
});
test('Wiki ищет по всем словам и содержимому, учитывает категории и букву ё', () => {
  assert.ok(findWikiArticles('трафика обхода').some(article => article.id === 'limits'));
  assert.ok(findWikiArticles('учетная').some(article => article.id === 'account'));
  assert.deepEqual(findWikiArticles('слова-которого-нет'), []);
  assert.ok(findWikiArticles('Gemini', 'network').length > 0);
  assert.ok(findWikiArticles('Gemini', 'network').every(article => article.category === 'network'));
  assert.equal(new Set(wikiArticles.map(article => article.id)).size, wikiArticles.length);
  assert.ok(wikiArticles.every(article => wikiCategories.some(category => category.id === article.category)));
  const html = render(HelpPage, admin);
  assert.match(html, /Поиск по Wiki/);
  assert.match(html, /В этой статье/);
  assert.match(html, /article=quickstart/);
});
test('Видимость всех клиентов не даёт кнопок удаления или приостановки', () => {
  for (const view_all_clients of [false, true]) {
    const html = render(ClientsTable, { ...subadmin, view_all_clients });
    assert.match(html, /Добавить/);
    assert.match(html, /Выдать подключение/);
    assert.doesNotMatch(html, /aria-label="Удалить клиента/);
    assert.doesNotMatch(html, /aria-label="Приостановить/);
  }
  const full = render(ClientsTable, admin);
  assert.match(full, /aria-label="Удалить клиента/);
  assert.match(full, /aria-label="Приостановить/);
});
test('Выдача содержит QR и ссылку, без редакторов доступа и перевыпуска', () => {
  const html = render(ClientAccessPage, subadmin);
  assert.match(html, /vless:\/\/test-profile/);
  assert.match(html, /https:\/\/vpn.example\/sub\/test-subscription/);
  assert.match(html, /<svg/);
  for (const forbidden of ['Сохранить доступ', 'Перевыпустить', 'Продлить на 30 дней', 'Сбросить месячный расход']) assert.doesNotMatch(html, new RegExp(forbidden));
  const full = render(ClientAccessPage, admin);
  assert.match(full, /Сохранить доступ/);
  assert.match(full, /Перевыпустить/);
});
test('Список учёток не раскрывает формы; редактор сохраняет все права', () => {
  const query = fixture();
  const account = { ...subadmin, is_active: true, view_all_clients: true, totp_enabled: false };
  query.setQueryData(['subadmins'], [account]);
  const list = render(UsersPage, admin, query);
  assert.match(list, /Настроить issuer/);
  assert.match(list, /Добавить субадминистратора/);
  assert.doesNotMatch(list, /role="switch"|type="password"|<h1|<dialog/);
  const html = render(() => React.createElement(AccountEditor, {account, refresh() {}, onClose() {}}), admin, query);
  assert.doesNotMatch(html, /type="checkbox"/);
  for (const [label, checked] of [['Все клиенты', true], ['Создание и выдача подписок', true], ['Приостановка своих подписок', false], ['Удаление своих подписок', false]]) {
    assert.ok(html.includes(`role="switch" aria-checked="${checked}" aria-label="${label}: issuer"`));
  }
  assert.match(html, /Сбросить пароль/);
});
test('Прогресс обновления виден без раскрытия подробностей', () => {
  const query = fixture();
  query.setQueryData(['panel-update'], {installed: {version: '2.4.18', commit: 'd1d369e'}, can_install: true, job: {phase: 'checking', message: 'Проверяю запуск новой панели'}});
  query.setQueryData(['update-components'], {components: []});
  const html = render(UpdatePage, admin, query);
  assert.match(html, /Обновление выполняется/);
  assert.match(html, /role="status"[^>]*>Проверяю запуск новой панели/);
  assert.doesNotMatch(html, /<details|<summary/);
  assert.match(html, /Компоненты сервера/);
});

test('Приостановка и возобновление требуют права учётки и владения подпиской', () => {
  for (const allowed of [false, true]) {
    const user = { ...subadmin, can_issue_subscriptions: false, can_pause_subscriptions: allowed };
    for (const own of [false, true]) {
      const html = render(ClientsTable, user, fixture({ can_pause: own }));
      if (allowed && own) assert.match(html, /aria-label="Приостановить"/);
      else assert.doesNotMatch(html, /aria-label="Приостановить"/);
    }
  }
  const paused = render(ClientsTable, { ...subadmin, can_pause_subscriptions: true }, fixture({ can_pause: true, is_active: false }));
  assert.match(paused, /aria-label="Возобновить"/);
});

test('Отзыв выдачи скрывает создание и подключения, включая ранее загруженный кэш', () => {
  const restricted = { ...subadmin, can_issue_subscriptions: false };
  const table = render(ClientsTable, restricted);
  assert.doesNotMatch(table, /Добавить|Выдать подключение/);
  assert.match(table, /Issued client/);
  const page = render(ClientAccessPage, restricted);
  assert.match(page, /Выдача подписок запрещена/);
  assert.doesNotMatch(page, /test-profile|test-subscription|<svg.*viewBox="0 0 37 37"/);
});

test('Удаление требует разрешения учётки и права на конкретного клиента', () => {
  for (const can_delete_subscriptions of [false, true]) {
    for (const can_delete of [false, true]) {
      const html = render(ClientsTable, { ...subadmin, can_issue_subscriptions: false, can_delete_subscriptions, view_all_clients: true }, fixture({ can_delete }));
      assert.equal(html.includes('aria-label="Удалить клиента'), can_delete_subscriptions && can_delete);
      assert.doesNotMatch(html, /aria-label="Приостановить/);
    }
  }
});

test('У истории приглашений есть отдельная кнопка очистки и пояснение о сохранении нод', () => {
  for (const filled of [false, true]) {
    const query = fixture();
    query.setQueryData(['nodeInvites'], filled ? [{ id: 1, name: 'Old invite', created_at: '2026-01-01T00:00:00Z', expires_at: '2026-01-02T00:00:00Z', revoked: true }] : []);
    const html = render(NodesManager, admin, query);
    assert.match(html, /Одноразовые приглашения/);
    assert.doesNotMatch(html, /Активные одноразовые приглашения/);
    assert.match(html, /Действующие приглашения и ноды сохраняются/);
    const button = [...html.matchAll(/<button\b[^]*?<\/button>/g)].map(match => match[0]).find(markup => markup.includes('Очистить историю'));
    assert.ok(button, 'Кнопка очистки отображается');
    assert.equal(/disabled=""/.test(button), !filled);
  }
});

test('Ноды показывают текущий выход и запрещают выбор недоступного узла', () => {
  const query = fixture();
  query.setQueryData(['nodes'], [{id: 1, name: 'Основная', host: '203.0.113.1', port: 443, protocol: 'vless', status: 'healthy', is_enabled: true, priority: 0, ping_ms: 45},
    {id: 2, name: 'Недоступная', host: '203.0.113.2', port: 443, protocol: 'vless', status: 'unhealthy', is_enabled: true, priority: 1, ping_ms: 0}]);
  query.setQueryData(['clusterRoute'], {server: {hostname: 'panel', public_ip: '192.0.2.1'}, vpn: {xray: true, awg: false}, active_node: {id: 1, name: 'Основная', ip: '203.0.113.1', ping_ms: 45, status: 'healthy'}, manual_direct: false, failover_mode: 'auto'});
  query.setQueryData(['nodeInvites'], []);
  const html = render(NodesManager, admin, query);
  assert.match(html, /Текущий выход/);
  assert.match(html, /aria-label="Список нод"/);
  assert.doesNotMatch(html, /<table|<details[^>]*\bopen/);
  const buttons = [...html.matchAll(/<button\b[^]*?<\/button>/g)].map(match => match[0]);
  const unavailable = buttons.find(button => button.includes('Сделать активной: Недоступная'));
  assert.ok(unavailable);
  assert.match(unavailable, /disabled=""/);
  assert.ok(buttons.some(button => button.includes('Проверить внешний IP')));
});


test('Google RU показывается отдельно от страны Cloudflare и отказа Gemini', () => {
  const query = fixture();
  query.setQueryData(['warp-status'], {enabled: true, node_id: 1, name: 'Нода NL'});
  query.setQueryData(['warp-presets'], {presets: []});
  query.setQueryData(['warp-gemini-monitor'], {enabled: true, node_id: 1, node_name: 'Нода NL', result: {
    status: 'google_region_ru', message: 'Сигнал региона Google.', country: 'NL', google_country: 'RU', warp: 'on', checked_at: 10000,
  }});
  const html = render(WarpPage, admin, query);
  assert.match(html, /Google определяет выход как РФ/);
  assert.match(html, /Регион по странице входа Google: <b>Россия \(RU\)/);
  assert.match(html, /Страна IP по Cloudflare: <b>Нидерланды \(NL\)/);
  assert.doesNotMatch(html, /Региональный отказ Gemini/);
  assert.doesNotMatch(html, /border-emerald-600/);
});

test('Отсутствующий регион Google не подменяется страной Cloudflare', () => {
  const query = fixture();
  query.setQueryData(['warp-status'], {enabled: true, node_id: 1, name: 'Нода DE'});
  query.setQueryData(['warp-presets'], {presets: []});
  query.setQueryData(['warp-gemini-monitor'], {enabled: true, node_id: 1, node_name: 'Нода DE', result: {
    status: 'page_loaded', message: 'Страница открылась.', country: 'DE', google_country: '', warp: 'on', checked_at: 10000,
  }});
  const html = render(WarpPage, admin, query);
  assert.match(html, /Регион по странице входа Google: <b>не определён/);
  assert.match(html, /Страница Gemini открылась · регион Google не определён/);
  assert.match(html, /Страна IP по Cloudflare: <b>Германия \(DE\)/);
});


test('Определённый регион Google и открытая страница показываются без предупреждения о сбое', () => {
  const query = fixture();
  query.setQueryData(['warp-status'], {enabled: true, node_id: 1, name: 'Нода NL'});
  query.setQueryData(['warp-presets'], {presets: []});
  query.setQueryData(['warp-gemini-monitor'], {enabled: true, node_id: 1, node_name: 'Нода NL', result: {
    status: 'page_loaded', message: 'Доступ к генерации не подтверждён.', country: 'DE', google_country: 'NL', warp: 'on',
  }});
  const html = render(WarpPage, admin, query);
  assert.match(html, /Регион Google: NL · регионального отказа Gemini нет/);
  assert.match(html, /warp-region-checked/);
  assert.doesNotMatch(html, /border-amber-500|border-red-600/);
  assert.match(html, /Доступ к генерации не подтверждён/);
});

test('Флаг страны отображается картинкой, а код выводится один раз', () => {
  const { FlagUrls } = require('../src/contexts/FlagUrls.ts');
  const { default: CountryFlag } = require('../src/components/ui/CountryFlag.tsx');
  const render = code => renderToStaticMarkup(React.createElement(FlagUrls.Provider, { value: { FI: '/fi.svg' } },
    React.createElement(CountryFlag, { code })));
  const html = render(' fi ');
  assert.match(html, /<img src="\/fi.svg"/);
  assert.equal(html.replace(/<[^>]*>/g, ''), 'FI');
  assert.doesNotMatch(render('ZZ'), /<img/);
  assert.match(render(null), /Страна ещё не определена/);
});


test('Диагностика узлов доступна только в разделе администратора', () => {
  const query = fixture();
  assert.match(render(NodesManager, admin, query), /Диагностика, трафик и расписание/);
  assert.doesNotMatch(render(NodesManager, subadmin, query), /Диагностика, трафик и расписание/);
  query.clear();
});

test('Расписание копий показывает результат проверки и не заполняет поле пароля', () => {
  const { BackupSchedule } = require('../src/components/NodeInsights.tsx');
  const query = fixture();
  query.setQueryData(['node-insights'], { backup: { enabled: true, hour: 5, keep: 7, last: { at: 1797900000, ok: true } } });
  const html = render(BackupSchedule, admin, query);
  assert.match(html, /Восстановление проверено/);
  assert.match(html, /type="password"[^>]+value=""/);
  query.clear();
});

test('На главной только трафик за местные сутки', () => {
  const query = fixture();
  const { trafficKey } = require('../src/utils/traffic.ts');
  query.setQueryData(trafficKey, { clients: { today: { total: 3 * 1024 ** 3 }, history_since: '2026-01-01T00:00:00Z',
    partial_today: false, last_30_days: { total: 99 * 1024 ** 3 }, recorded_total: 2.5 * 1024 ** 4 } });
  const html = render(DashboardPage, admin, query);
  assert.match(html, /Трафик за сегодня.*3 ГБ/);
  assert.doesNotMatch(html, /99 ГБ|2,5 ТБ|Трафик сервера/);
  query.clear();
});

test('Журнал объясняет результат проверки, JSON свёрнут', () => {
  const query = fixture();
  query.setQueryData(['event-log', '', 0], [{ id: 8, ts: '2026-12-21T12:00:00', level: 'warning',
    category: 'warp', message: 'Проверка региона Gemini', meta: { node_id: 9, status: 'google_region_ru', automatic: true } }]);
  const html = render(require('../src/pages/EventsPage.tsx').default, admin, query);
  assert.match(html, /Узел №9 · Google определяет регион как Россию · Автоматически/);
  assert.match(html, /<details class="mt-2 text-xs"><summary.*Технические данные.*<pre/);
  query.clear();
});
