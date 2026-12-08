/** Real UI + offline API fixtures. Never connects to a panel or node. */
const fs = require('node:fs');
const path = require('node:path');
const http = require('node:http');
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const root = path.resolve(__dirname, '../..');
const version = fs.readFileSync(path.join(root, 'backend/VERSION'), 'utf8').trim();
const dist = path.join(root, 'frontend/dist');
const assets = path.join(root, 'docs/assets');
const GiB = 1024 ** 3;
const epoch = Date.parse('2026-12-08T07:30:00Z');
let demoFeature=false;
const releaseNotes=JSON.parse(fs.readFileSync(path.join(root,'release-notes.json'),'utf8')).releases;
const iso = offset => new Date(epoch + offset).toISOString();
const groups = [
  {id:1,name:'Семья',color:'emerald',count:2},
  {id:2,name:'Работа',color:'blue',count:2},
  {id:3,name:'Друзья',color:'violet',count:1},
];
const clients = ['Александр','Мария','Рабочий ноутбук','Команда','Дмитрий','Тестовый клиент'].map((name,i) => {
  const group = groups[Math.floor(i / 2)] || null;
  return {id:i+1,name,email:`demo${i+1}@example.com`,phone:'',is_active:i!==5,
    traffic_total:(i+1)*23.4*GiB,traffic_up:(i+1)*2.4*GiB,traffic_down:(i+1)*21*GiB,traffic_limit:0,
    expires_at:iso((i===1?2:20+i)*86400000),monthly_traffic_limit:200*GiB,
    monthly_traffic_used:(i+1)*12.8*GiB,cdn_monthly_traffic_limit:25*GiB,cdn_monthly_traffic_used:(i+1)*1.2*GiB,
    cdn_quota_exhausted:false,access_allowed:i!==5,blocked_reason:i===5?'disabled':null,
    traffic_period_end:iso(20*86400000),connection_status:i<3?'online':'offline',
    connected_protocols:i<3?[i===2?'awg':'vless_reality_tcp']:[],last_seen_at:iso(-(i+1)*180000),
    can_delete:true,can_pause:true,can_change_group:true,group_id:group?.id||null,group,
    profiles:['vless_reality_tcp','vless_xhttp_reality','hysteria2','awg'].map((kind,k)=>({id:i*10+k+1,kind,is_enabled:true})),
  };
});
// Correct group totals: the last client deliberately has no group.
clients[5].group=null; clients[5].group_id=null;
const nodes = [
  {id:1,name:'Нидерланды',host:'198.51.100.10',port:24443,country_code:'NL',ping_ms:44},
  {id:2,name:'Польша',host:'203.0.113.20',port:443,country_code:'PL',ping_ms:52},
  {id:3,name:'Германия',host:'192.0.2.30',port:24443,country_code:'DE',ping_ms:61},
].map((node,priority)=>({...node,protocol:'vless',priority,is_active:true,is_enabled:true,status:'healthy'}));
const health={status:'ok',checks:['Xray','Nginx','AmneziaWG','Telegram-бот'].map((name,i)=>({key:`service${i}`,name,status:'ok',description:'Демонстрационное состояние службы'}))};
const protocol={profiles:['vless_reality_tcp','vless_xhttp_reality','vless_xhttp_tls','hysteria2','awg'].map(kind=>({kind,enabled:true})),ports:{vless_xhttp_reality:2053,hysteria2:443},paths:{vless_xhttp_reality:'/',vless_xhttp_tls:'/demo-xhttp'},reality:{server_address:'panel.example.test',target:'www.example.com:443',server_name:'www.example.com',fingerprint:'firefox',short_id:'abcd1234',public_key:'A'.repeat(43),private_key_set:true,flow:'xtls-rprx-vision'},modes:{vless_xhttp_reality:'auto',vless_xhttp_tls:'auto'}};
const presets=[
  ['gemini','Gemini и Google AI Studio',['google.com','googleapis.com','googleusercontent.com','gstatic.com','gemini.app.google'],true],
  ['chatgpt','ChatGPT и OpenAI',['openai.com','chatgpt.com','oaistatic.com','oaiusercontent.com','oai.com','sora.com'],true],
  ['claude','Claude (Anthropic)',['anthropic.com','claude.ai','claudeusercontent.com'],false],
  ['ai-services','Perplexity, Copilot и Grok',['perplexity.ai','copilot.microsoft.com','githubcopilot.com','x.ai','grok.com'],false],
  ['hill-climb-racing-2','Hill Climb Racing 2',['fingersoft.com','fingersoft.net','playhcr.com'],true],
].map(([key,title,domains,selected])=>({key,title,domains,description:'Выбранные домены используют выход WARP активной ноды.',state:{total:selected?domains.length:0,missing:0,extra:0}}));
const failures=[];let statsTick=0;
function fixture(url,method) {
  if(url.pathname==='/api/status')return {state:'online',message:'Подключён к основному серверу',server:'https://panel.example.test:17443/v1/config',expires:'2026-12-15T07:30:00Z',resources:3,version:'0.3.0-dev',csrf:'demo-only',targets:[{address:'192.168.1.10',port:5000},{address:'192.168.1.20',port:8123},{address:'192.168.1.1',port:80}],pending:[]};
  if(url.pathname==='/api/v1/private-networks/feature')return {enabled:demoFeature,configured:true,compatibility:'Агент протестирован только на Synology/XPEnology'};
  if(url.pathname==='/api/v1/private-networks')return {enabled:true,available:true,revision:1,agent:{name:'Домашняя сеть',online:true,last_seen:epoch/1000,version:'0.3.0-dev',ui_url:'http://192.168.1.10:18080',expires_at:'2026-12-15T07:30:00Z',recovery_available:true},resources:[{id:1,name:'Synology DSM',domain:'nas.private.example.test',address:'198.18.255.1',port:5000,scheme:'http',enabled:true,pending_approval:false,client_ids:[1,2]},{id:2,name:'Home Assistant',domain:'ha.private.example.test',address:'198.18.255.2',port:8123,scheme:'http',enabled:true,pending_approval:false,client_ids:[1]},{id:3,name:'Роутер',domain:'router.private.example.test',address:'198.18.255.3',port:80,scheme:'http',enabled:true,pending_approval:false,client_ids:[1]}],clients:clients.map(c=>({id:c.id,name:c.name,eligible:true}))};
  if(url.pathname==='/api/v1/system/updates')return {installed:{version:'2.5.14',commit:'a'.repeat(40)},job:{phase:'idle'},can_install:true,changes:[]};
  if(url.pathname==='/api/v1/system/updates/check')return {commit:'b'.repeat(40),summary:'Добавил приватные сети и раздельный учёт трафика',available:true,ready:true,signature_verified:true,published_at:iso(0),relation:'ahead',changes:releaseNotes,changelog_url:'https://github.com/tro9n4ik/md-next/blob/main/CHANGELOG.md'};
  if(url.pathname==='/api/v1/system/updates/components')return {components:[{key:'xray',name:'Xray-core',version:'26.10.31',status:'running',description:'Работает'},{key:'nginx',name:'Nginx',version:'1.28.3',status:'running',description:'Работает'}]};

  const p=url.pathname;
  if(p==='/api/v1/auth/me')return {id:1,username:'admin',role:'admin',is_active:true,totp_enabled:true,view_all_clients:true,can_issue_subscriptions:true,can_delete_subscriptions:true,can_pause_subscriptions:true};
  if(p==='/api/v1/system/info')return {hostname:'md-next-demo',version};
  if(p==='/api/v1/system/health')return health;
  if(p==='/api/v1/system/stats'){
    const wave=[.55,.7,.62,.9,.78,.58,.73,.95,.67,.81,.76,.9];
    const scale=wave[statsTick++%wave.length];
    return {cpu_percent:7.4,memory:{used:650*1024**2,total:2*GiB},disk:{used:7.3*GiB,total:40*GiB},uptime:9*86400+5*3600,net_speed:{rx_bytes_per_sec:scale*900*1024,tx_bytes_per_sec:scale*540*1024}};
  }
  if(p==='/api/v1/system/traffic')return {last_30_days:{total:984*GiB},today:{total:36.8*GiB},all_time:{total:1820*GiB},timezone:'Asia/Krasnoyarsk',clients:{today:{total:18.4*GiB},last_30_days:{total:492*GiB},recorded_total:910*GiB,history_since:'2026-11-01T00:00:00Z',partial_today:false,partial_30_days:false}};
  if(p==='/api/v1/clients/exit-options')return {nodes:nodes.map(n=>({...n,selectable:true,assigned_clients:0})),common:{mode:'node',node:nodes[0]},common_clients:6,total_clients:6};
  if(p==='/api/v1/settings/subscription')return {name:'MD-Next Demo'};
  if(p==='/api/v1/warp/uplink')return {enabled:false,ready:true,paused:false,preparing:false,can_prepare:true,node_id:1,node_name:'Нидерланды',job:{phase:'idle',message:'Локальный WARP подготовлен'},check:null};
  if(p==='/api/v1/clients')return clients.map(c=>({...c,exit_route:{mode:'common',node_id:null,node:nodes[0],status:'healthy'}}));
  if(p==='/api/v1/clients/1/profiles'){
    const profiles=[['vless_reality_tcp','VLESS Reality TCP'],['vless_xhttp_reality','VLESS XHTTP Reality'],['vless_xhttp_tls','VLESS XHTTP TLS'],['hysteria2','Hysteria 2'],['awg','AmneziaWG'],['mtproto','Telegram MTProto'],['cdn','Обход БС']].map(([kind,label],i)=>({id:i+1,kind,label,is_enabled:kind!=='awg',key_available:true,data:'https://panel.example.test/demo-profile'}));
    return {client:clients[0],profiles,access:profiles.map(profile=>({...profile,available:true})),adblock_enabled:false,subscription_url:'https://panel.example.test/sub/demo'};
  }
  if(p==='/api/v1/clients/1/exit-route')return {route:{mode:'common',node_id:null,node:nodes[0],status:'healthy'},common:{mode:'node',node:nodes[0]},nodes:nodes.map(n=>({...n,selectable:true,assigned_clients:2,following_clients:1}))};
  if(p==='/api/v1/clients/1/subscription-routes')return {enabled:true,node_ids:[1,2],nodes:nodes.map(n=>({...n,selectable:true})),route:{mode:'common',node_id:null,status:'healthy'}};
  if(p==='/api/v1/client-groups')return {groups,total:clients.length,ungrouped_count:1};
  if(p==='/api/v1/events')return [
    ['Клиент добавлен','clients'],['Проверка нод завершена','nodes'],['Правила WARP сохранены','warp'],['Резервная копия создана','backup'],
  ].map(([message,category],i)=>({id:4-i,ts:iso(-i*120000),level:'info',category:({clients:'client',nodes:'node',backup:'system'})[category]||category,message}));
  if(p==='/api/v1/nodes')return nodes;
  if(p==='/api/v1/cluster/route')return {server:{hostname:'md-next-demo',public_ip:'192.0.2.10'},vpn:{xray:true,awg:true},active_node:{...nodes[0],ip:nodes[0].host},manual_direct:false,next_candidate:{...nodes[1],ip:nodes[1].host},failover_mode:'auto',fallback_action:'direct'};
  if(p==='/api/v1/cluster/failover')return {mode:'auto',ping_threshold_ms:300,failure_count:3,interval_s:15,failback:true,failback_stable_checks:3,cooldown_s:30,fallback_action:'direct'};
  if(p==='/api/v1/nodes/invites')return [];
  if(p==='/api/v1/warp/status')return {enabled:true,controls_ready:true,node_id:1,name:'Нидерланды',ipv4_only:true};
  if(p==='/api/v1/warp/test'&&method==='POST')return {ip:'198.51.100.40',country:'NL',warp:'on'};
  if(p==='/api/v1/warp/presets')return {presets};
  if(p==='/api/v1/warp/gemini/monitor')return {enabled:true,node_id:1,node_name:'Нидерланды',result:{status:'page_loaded',message:'Страница Gemini открылась. Доступ к генерации и страна аккаунта не проверены.',google_country:'DE',google_country_source:'google_signin_region',google_region_status:'detected',google_region_message:'Регион по полю страницы входа Google, не страна аккаунта.',country:'NL',ip:'198.51.100.40',warp:'on',checked_at:epoch/1000}};
  if(p==='/api/v1/settings/protocols')return protocol;
  if(p==='/api/v1/settings/protocols/sni/check'&&method==='POST')return {checked_at:iso(0),note:'Демонстрационные результаты проверки.',results:[{domain:'www.example.com',target:'www.example.com:443',eligible:true,ip:'203.0.113.50',tls_version:'TLSv1.3',alpn:'h2',latency_ms:29,http_status:200,reason:'Прошёл базовую проверку'},{domain:'redirect.example.com',target:'redirect.example.com:443',eligible:false,http_status:301,reason:'Сайт перенаправляет запрос; выберите конечный домен'}]};
  if(p==='/api/v1/users')return [{id:2,username:'operator',is_active:true,view_all_clients:false,totp_enabled:true,can_issue_subscriptions:true,can_delete_subscriptions:false,can_pause_subscriptions:true},{id:3,username:'support',is_active:true,view_all_clients:true,totp_enabled:true,can_issue_subscriptions:true,can_delete_subscriptions:false,can_pause_subscriptions:false}];
  if(p==='/api/v1/settings/telegram')return {token_set:true,token_masked:'скрыт',admin_id:'123456789',proxy_url:'',notify_node_down:true,notify_failover:true,notify_quota:true,bot_status:'running',bot_error:null,use_node:true,node_id:1};
  if(p==='/api/v1/operations/templates')return [{id:'demo_month',name:'Месяц · 200 ГБ',period:'month',monthly_traffic_limit:200*GiB}];
  throw new Error(`Missing fixture: ${method} ${p}`);
}
(async()=>{
  const server=http.createServer((req,res)=>{
    const pathname=new URL(req.url,'http://localhost').pathname;
    if(pathname==='/agent-demo'){res.setHeader('Content-Type','text/html; charset=utf-8');res.end(fs.readFileSync(path.join(root,'experimental/private-network-agent/web.html'),'utf8').replaceAll('{{nonce}}','demo'));return;}
    const filename=path.resolve(dist,'.'+(pathname==='/'?'/index.html':pathname));
    if(!filename.startsWith(dist+path.sep)){res.writeHead(403).end();return;}
    try{res.setHeader('Content-Type',filename.endsWith('.js')?'text/javascript':filename.endsWith('.css')?'text/css':filename.endsWith('.svg')?'image/svg+xml':'text/html');res.end(fs.readFileSync(filename));}catch{res.writeHead(404).end();}
  });
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  const base=`http://127.0.0.1:${server.address().port}`;
  const runtime=process.env.CHROMIUM_RUNTIME_DIR;
  const browser=await chromium.launch({headless:true,...(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE?{executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE}:{}),args:['--no-sandbox','--disable-dev-shm-usage'],env:{...process.env,...(runtime?{LD_LIBRARY_PATH:runtime,FONTCONFIG_PATH:path.join(runtime,'fonts')}:{})}});
  const captures={};
  try{
    const context=await browser.newContext({viewport:{width:1920,height:1080},deviceScaleFactor:1,timezoneId:'Asia/Krasnoyarsk',locale:'ru-RU',colorScheme:'light'});
    await context.addInitScript(()=>{localStorage.setItem('token','demo-only');localStorage.setItem('theme','light');localStorage.setItem('sidebar-collapsed','false');});
    await context.route('**/*',async route=>{
      const url=new URL(route.request().url());
      if(url.origin!==base){failures.push('External request blocked: '+url.origin);return route.abort();}
      if(!url.pathname.startsWith('/api/'))return route.continue();
      try{await route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(fixture(url,route.request().method()))});}catch(error){failures.push(error.message);await route.fulfill({status:501,contentType:'application/json',body:'{"detail":"Missing demo fixture"}'});}
    });
    const page=await context.newPage();page.on('pageerror',error=>failures.push(error.message));
    await page.clock.install({time:new Date(epoch)});
    async function open(route){await page.goto(base+'/#'+route);await page.getByRole('heading',{level:1}).waitFor();await page.waitForLoadState('networkidle');await page.evaluate(()=>document.fonts.ready);}
    async function capture(name,route,{drawer=false}={}){
      await page.evaluate(()=>window.scrollTo(0,0));
      await page.clock.runFor(50);
      if(!drawer){assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),`Horizontal overflow: ${name}`);}
      assert.equal(await page.getByRole('alert').count(),0,`Error shown in ${name}`);
      await page.evaluate(({version,drawer})=>{
        let note=document.getElementById('demo-capture-label');
        if(!note){note=document.createElement('div');note.id='demo-capture-label';(drawer?document.querySelector('dialog[open]'):document.body).append(note);}
        note.style.display='none';
        const imageHeight=innerHeight;
        note.textContent=`Демонстрационные данные · MD-Next ${version}`;
        Object.assign(note.style,{position:'absolute',display:'block',top:`${imageHeight-34}px`,bottom:'auto',right:'14px',zIndex:'99999',padding:'5px 10px',borderRadius:'8px',fontSize:'11px',fontFamily:'sans-serif',background:'#123a30',color:'#fff',pointerEvents:'none'});
      },{version,drawer});
      const filename=path.join(assets,name);await page.screenshot({path:filename,type:'jpeg',quality:90,fullPage:false,animations:'disabled'});
      captures[name]={route,theme:await page.evaluate(()=>document.documentElement.dataset.theme),viewport:{width:1920,height:1080}};
      console.log('Captured '+name);
    }
    await open('/');
    for(let i=0;i<12;i++){await page.clock.setSystemTime(new Date(epoch+i*5000));await page.getByRole('button',{name:'Обновить',exact:true}).click();await page.waitForLoadState('networkidle');}
    await capture('dashboard-demo.jpg','/');
    await page.getByRole('button',{name:'Тёмная тема',exact:true}).click();await capture('dashboard-dark-demo.jpg','/');
    await page.getByRole('button',{name:'Светлая тема',exact:true}).click();
    await open('/clients');await page.getByText('Рабочий ноутбук',{exact:true}).waitFor();await capture('clients-demo.jpg','/clients');
    await open('/clients/1/access');await page.getByRole('button',{name:'Скопировать подписку',exact:true}).waitFor();await capture('client-access-demo.jpg','/clients/1/access');
    await page.getByRole('button',{name:'Страны',exact:true}).click();await page.getByRole('button',{name:'Выбор стран Страны в приложении'}).click();await capture('client-countries-demo.jpg','/clients/1/access');
    await page.getByRole('button',{name:'Управление',exact:true}).click();await capture('client-manage-demo.jpg','/clients/1/access');
    await open('/nodes');await page.getByRole('button',{name:'Добавить ноду',exact:true}).waitFor();await capture('nodes-demo.jpg','/nodes');
    await open('/clients/new');await page.getByLabel('Имя клиента',{exact:true}).waitFor();await capture('client-create-demo.jpg','/clients/new');
    await open('/settings');await page.getByLabel('Название подписки',{exact:true}).waitFor();await capture('settings-demo.jpg','/settings');
    await open('/wiki');await page.getByRole('heading',{name:'С чего начать',exact:true}).waitFor();await capture('wiki-demo.jpg','/wiki');
    await open('/warp');await page.getByRole('button',{name:'Проверить IPv4',exact:true}).click();await page.getByText('198.51.100.40',{exact:true}).waitFor();await page.locator('.warp-result-details > summary').click();await capture('warp-demo.jpg','/warp');
    await open('/protocols');await page.getByLabel('Reality SNI',{exact:true}).waitFor();await page.locator('[data-sni-scanner] > summary').click();await page.getByLabel('Домены для проверки').fill('www.example.com\nredirect.example.com');await page.getByRole('button',{name:'Проверить домены',exact:true}).click();await page.getByRole('button',{name:'Выбрать SNI: www.example.com'}).waitFor();await capture('protocols-demo.jpg','/protocols');
    await open('/settings/users');await page.getByRole('button',{name:'Настроить operator',exact:true}).click();await page.getByRole('dialog').waitFor();await capture('subadmins-demo.jpg','/settings/users',{drawer:true});await page.getByRole('dialog').getByRole('button',{name:'Закрыть',exact:true}).click();
    await open('/settings/telegram');await capture('telegram-demo.jpg','/settings/telegram');
    demoFeature=true;
    await open('/private-networks');await page.getByRole('heading',{name:'Home Assistant',exact:true}).waitFor();await capture('private-networks-demo.jpg','/private-networks');
    await page.getByRole('tab',{name:'Доступ',exact:true}).click();await page.getByRole('heading',{name:'Доступ к устройствам',exact:true}).waitFor();await capture('private-access-demo.jpg','/private-networks');
    await open('/settings/update');await page.getByRole('button',{name:'Проверить обновления',exact:true}).click();await page.getByRole('heading',{name:'Что изменится после обновления',exact:true}).waitFor();await capture('update-demo.jpg','/settings/update');
    await page.goto(base+'/agent-demo');await page.getByRole('heading',{name:'Разрешённые устройства',exact:true}).waitFor();await capture('private-agent-demo.jpg','/agent-demo');
    assert.deepEqual(failures,[],'All fixtures and runtime checks must pass');
    const files=Object.fromEntries(Object.keys(captures).sort().map(name=>[name,crypto.createHash('sha256').update(fs.readFileSync(path.join(assets,name))).digest('hex')]));
    fs.writeFileSync(path.join(assets,'screenshots.json'),JSON.stringify({version,source_base_commit:require('node:child_process').execFileSync('git',['rev-parse','HEAD'],{cwd:root,encoding:'utf8'}).trim(),demo:true,generated_from_worktree:true,captured_at:iso(0),files,captures},null,2)+'\n');
    await context.close();
  }finally{await browser.close();server.close();}
})().catch(error=>{console.error(error.stack);process.exit(1);});
