'use strict';
(() => {
  const $ = id => document.getElementById(id);
  const content = $('content'), dialog = $('dialog');
  let session = null, csrf = '', controller = null, refresh = null, routeId = 0, toastTimer = null;
  const navigation = [['home','Now Playing'],['guide','Guide'],['shows','My Shows'],['catalog','On Demand'],['torrents','Torrents'],['apps','Apps'],['remote','Remote'],['messages','Messages'],['settings','Settings']];
  function el(tag, attributes = {}, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attributes)) {
      if (value === undefined || value === null) continue;
      if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
      else if (key === 'class') node.className = value;
      else if (key === 'text') node.textContent = value;
      else if (key in node && !key.startsWith('aria-')) node[key] = value;
      else node.setAttribute(key, String(value));
    }
    for (const child of children.flat()) if (child !== null && child !== undefined) node.append(child instanceof Node ? child : document.createTextNode(String(child)));
    return node;
  }
  const button = (label, action, secondary = false) => el('button', {type:'button', class:secondary ? 'secondary' : '', onclick:() => task(action)}, label);
  function local(value) {
    if (typeof value !== 'string' || !value.startsWith('/v1/')) throw Error('This media address is unavailable. Refresh the list.');
    const url = new URL(value, location.origin);
    if (url.origin !== location.origin || url.username || url.password) throw Error('External media address rejected.');
    return url.pathname + url.search;
  }
  function toast(message) { $('toast').textContent = message; $('toast').hidden = false; clearTimeout(toastTimer); toastTimer = setTimeout(() => $('toast').hidden = true, 5500); }
  async function task(action) { try { await action(); } catch (error) { if (error.name !== 'AbortError') toast(error.message || 'The DVR could not complete this action.'); } }
  async function api(path, body, signal = controller?.signal) {
    if (!path.startsWith('/web/')) path = local(path);
    const response = await fetch(path, {method:body === undefined ? 'GET' : 'POST', credentials:'same-origin', cache:'no-store', signal,
      headers:body === undefined ? {} : {'Content-Type':'application/json','X-OpenTiVo-Web':'1','X-OpenTiVo-CSRF':csrf}, body:body === undefined ? undefined : JSON.stringify(body)});
    const result = await response.json();
    if (response.status === 401) { session = null; showPairing(); throw Error('Pair this browser with your DVR.'); }
    if (!response.ok) throw Error(result.error || result.message || 'The DVR could not complete this request.');
    return result;
  }
  const sleep = (milliseconds, signal) => new Promise((resolve, reject) => {
    if (signal?.aborted) return reject(new DOMException('Cancelled','AbortError'));
    const timer = setTimeout(done, milliseconds);
    function cancel() { clearTimeout(timer); signal?.removeEventListener('abort', cancel); reject(new DOMException('Cancelled','AbortError')); }
    function done() { signal?.removeEventListener('abort', cancel); resolve(); }
    signal?.addEventListener('abort', cancel, {once:true});
  });
  async function ready(path, signal = controller?.signal) {
    for (let n = 0; n < 90; n++) {
      const value = await api(path, undefined, signal);
      if (!value.pending) { if (value.error) throw Error(value.error); return value; }
      await sleep(1500, signal);
    }
    throw Error('The DVR is still loading this list. Please refresh shortly.');
  }
  function heading(title, subtitle = '') {
    content.replaceChildren(el('div',{class:'page-head'},el('div',{},el('h1',{},title),el('p',{class:'muted'},subtitle)),button('Refresh', render, true)));
  }
  function empty(parent, message) { parent.append(el('p',{class:'empty'},message)); }
  function modal(title, ...children) {
    stopPlayer(); $('dialog-content').replaceChildren(el('h2',{id:'dialog-title'},title),...children);
    if (!dialog.open) dialog.showModal();
  }
  function stopPlayer() {
    for (const media of dialog.querySelectorAll('video,audio')) { media.pause(); media.removeAttribute('src'); media.load(); }
  }
  function confirmAction(title, message, action) {
    modal(title,el('p',{},message),el('div',{class:'actions'},button('Confirm',async () => { await action(); dialog.close(); }),button('Cancel',() => dialog.close(),true)));
  }
  const time = value => { if (!value) return ''; const date = new Date(typeof value === 'number' ? value * 1000 : value); return Number.isNaN(date.getTime()) ? '' : date.toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'}); };
  const clock = value => { const n = Math.max(0,Math.floor(Number(value) || 0)); return n >= 3600 ? `${Math.floor(n/3600)}:${String(Math.floor(n/60)%60).padStart(2,'0')}:${String(n%60).padStart(2,'0')}` : `${Math.floor(n/60)}:${String(n%60).padStart(2,'0')}`; };
  const bytes = value => { const n = Number(value) || 0; return n >= 1073741824 ? (n/1073741824).toFixed(1)+' GiB' : (n/1048576).toFixed(1)+' MiB'; };
  const episode = row => row.episode_number != null ? `S${String(row.season ?? 0).padStart(2,'0')} E${String(row.episode_number).padStart(2,'0')}` : '';
  function art(path, cls = '') {
    if (!path) return el('div',{class:'art-placeholder'},'▻');
    const image = el('img',{src:local(path),alt:'',loading:'lazy',class:cls});
    image.addEventListener('error',() => image.replaceWith(el('div',{class:'art-placeholder'},'▻')),{once:true}); return image;
  }
  function card(row, select = () => mediaDetails(row)) {
    return el('button',{class:'card',type:'button',onclick:() => task(select)},art(row.art_url),el('div',{class:'card-body'},
      el('h3',{},row.title || row.name || 'Untitled'),el('p',{},[episode(row), row.episode || row.provider || row.status || row.year || row.type || ''].filter(Boolean).join(' · '))));
  }
  function mediaList(rows, parent = content) {
    if (!rows.length) return empty(parent,'No items to show.');
    const episodes = rows.some(row => row.season != null || row.episode_number != null);
    if (!episodes) { parent.append(el('div',{class:'grid'},...rows.map(row => card(row)))); return; }
    const seasons = [...new Set(rows.map(row => row.season ?? 0))].sort((a,b) => a-b);
    const select = el('select',{'aria-label':'Season'},...seasons.map(season => el('option',{value:String(season)},season ? 'Season '+season : 'Specials')));
    const list = el('div',{class:'episode-list'});
    const draw = () => list.replaceChildren(...rows.filter(row => (row.season ?? 0) === Number(select.value)).sort((a,b) => (a.episode_number ?? 0)-(b.episode_number ?? 0)).map(row => card(row)));
    select.addEventListener('change',draw); parent.append(el('label',{},'Season',select),list); draw();
  }
  async function mediaDetails(row) {
    if (row.children_url) { location.hash = 'items?url='+encodeURIComponent(local(row.children_url))+'&title='+encodeURIComponent(row.title || 'Episodes'); return; }
    const actions = el('div',{class:'actions'}), status = el('p',{class:'status-line'});
    modal(row.title || row.name || 'Programme',art(row.art_url,'detail-art'),el('p',{class:'muted'},[episode(row),row.episode,row.rating,clock(row.duration_seconds)].filter(Boolean).join(' · ')),el('p',{},row.description || row.overview || ''),actions,status);
    if (row.stream_url) actions.append(button('Watch here',() => watch(row)));
    if (row.download_url) actions.append(el('a',{class:'button secondary',href:local(row.download_url),download:row.file_name || ''},'Download file'));
    if (row.variants_url) actions.append(button('Other versions',async () => { const value = await ready(row.variants_url); modal('Choose a version',el('div',{class:'list'},...(value.items || []).map(item => card(item)))); },true));
    const actionUrl = row.actions_url || (/^[a-f0-9]{32}$/.test(row.id || '') ? '/v1/media/'+row.id+'/actions' : '');
    if (!actionUrl) return;
    status.textContent = 'Checking DVR actions…';
    try {
      const value = await ready(actionUrl); if (!dialog.contains(actions)) return; status.textContent = '';
      const base = local(actionUrl).replace(/actions$/, '');
      if (value.play_on_tivo) actions.prepend(button('Watch on DVR',async () => { await api(base+'play-on-tivo',{}); toast('Opening on your DVR.'); dialog.close(); }));
      if (value.download_to_tivo) actions.append(button('Download to DVR',async () => { await api(base+'download-to-tivo',{}); toast('DVR download requested.'); },true));
      if (value.watchlist_supported) actions.append(button(value.in_watchlist ? 'Remove bookmark' : 'Bookmark in My Shows',async () => { await api(base+'watchlist',{enabled:!value.in_watchlist}); toast('Bookmark updated.'); dialog.close(); },true));
      if (value.wishlist_supported) actions.append(button('Add to torrent wishlist',async () => { await api(base+'wishlist',{}); toast('Added to wishlist.'); },true));
    } catch (error) { if (error.name !== 'AbortError') status.textContent = error.message; }
  }
  async function watch(row) {
    const video = el('video',{controls:true,playsInline:true,src:local(row.stream_url),preload:'none'});
    modal(row.title || 'Watch',video,el('p',{class:'muted'},'Playback on this device is separate from the DVR screen.'));
    video.addEventListener('error',() => toast('This browser could not play the stream. Try Watch on DVR or download the file.'));
    await video.play().catch(() => {});
  }
  async function showPairing() {
    clearInterval(refresh); controller?.abort(); $('navigation').hidden = true; $('connection').textContent = 'Pairing required';
    const name = el('input',{required:true,maxLength:64,value:'My browser',autocomplete:'nickname'});
    const pin = el('input',{class:'pin',required:true,inputMode:'numeric',pattern:'[0-9]{4}',maxLength:4,autocomplete:'one-time-code','aria-label':'Four digit PIN'});
    const message = el('p',{class:'status-line',role:'status'}), submit = el('button',{type:'submit'},'Connect this device');
    const form = el('form',{onsubmit:async event => {
      event.preventDefault(); if (!/^[0-9]{4}$/.test(pin.value)) return;
      submit.disabled = true; message.textContent = 'Connecting…';
      try {
        const request = await api('/web/pair/request',{client_name:name.value},null);
        const value = await api('/web/pair',{request_id:request.request_id,code:pin.value},null);
        session = value; csrf = value.csrf; pin.value = ''; mount();
      } catch (error) { message.textContent = error.message; pin.value = ''; pin.focus(); }
      finally { submit.disabled = false; }
    }},el('label',{},'Device name',name),el('label',{},'PIN shown on your DVR',pin),submit,message);
    content.replaceChildren(el('section',{class:'panel pairing'},el('h1',{},'Your TiVo, anywhere at home'),
      el('p',{class:'muted'},'Connect this browser to OpenTiVo Web.'),el('ol',{},el('li',{},'On your DVR, open Settings → OpenTiVo → Connect Desktop or OpenTiVo Web.'),el('li',{},'Choose Set up OpenTiVo Web to show a four-digit PIN.'),el('li',{},'Enter the PIN below. It expires after five minutes.')),form));
  }
  function mount() {
    $('device-name').textContent = session.device.name; $('connection').textContent = 'Connected'; $('navigation').hidden = false;
    $('navigation').replaceChildren(...navigation.map(([key,name]) => el('a',{href:'#'+key},name)));
    render();
  }
  async function home() {
    heading('Now Playing','What is happening on your DVR');
    const panel = el('section',{class:'panel'},el('p',{class:'loading'},'Checking playback…')); content.append(panel);
    async function update() {
      const signal = controller.signal;
      const [now, activity, state] = await Promise.all([api('/v1/now-playing',undefined,signal),api('/v1/activity',undefined,signal),api('/v1/status',undefined,signal)]);
      if (signal.aborted) return;
      document.body.dataset.theme = state.ui_theme === 'wine_red' ? 'wine_red' : 'blue';
      const row = now.item, watching = activity.watching || {};
      panel.replaceChildren(el('h2',{},watching.paused ? 'Paused' : row ? 'Watching now' : 'Nothing playing'));
      if (row) { panel.append(el('div',{class:'grid'},card(row)),el('p',{class:'muted'},watching.kind === 'LIVE_TV' ? 'Live TV · '+clock(watching.elapsed_seconds)+' watching' : watching.position_seconds != null ? clock(watching.position_seconds)+' into playback' : '')); }
      panel.append(el('div',{class:'actions'},el('a',{class:'button',href:'#remote'},'Open remote'),el('a',{class:'button secondary',href:'#guide'},'Browse Guide')));
      for (const old of content.querySelectorAll('.recording-status')) old.remove();
      const rows = (activity.recordings || []).filter(item => item.active);
      if (rows.length) content.append(el('section',{class:'panel recording-status'},el('h2',{},'Recording'),...rows.map(item => el('p',{},item.title || 'Recording'))));
    }
    await update(); refresh = setInterval(() => task(update),10000);
  }
  async function guide() {
    heading('Guide','Live channels and upcoming programmes');
    const value = await ready('/v1/guide');
    if (!value.channels?.length) return empty(content,'No visible channels are available.');
    const list = el('div',{class:'list'}); content.append(list);
    const search = el('input',{type:'search',placeholder:'Filter channels','aria-label':'Filter channels'});
    content.insertBefore(el('div',{class:'toolbar'},search),list);
    const draw = () => {
      const query = search.value.toLocaleLowerCase();
      list.replaceChildren(...value.channels.filter(channel => (channel.number+' '+channel.name).toLocaleLowerCase().includes(query)).map(channel => {
        const play = async () => { await api('/v1/play',{kind:'live',channel_number:channel.number}); toast('Tuning '+channel.name+' on the DVR.'); };
        return el('section',{class:'list-item guide-row'},el('div',{class:'channel-heading'},channel.art_url ? art(channel.art_url) : null,el('h3',{},channel.number+' · '+channel.name),button('Watch on DVR',play)),
          el('div',{},...(channel.programs || []).slice(0,5).map(program => el('div',{class:'programme'},el('div',{},el('strong',{},program.title),el('small',{},time(program.start)+' – '+time(program.end))),button('Details',() => mediaDetails({...program,stream_url:program.stream_url || '/v1/media/'+channel.id+'/stream'}),true)))));
      }));
    }; search.addEventListener('input',draw); draw();
  }
  async function items(url, title, offset = 0) {
    heading(title,'Browse your DVR library'); const query = new URL(local(url),location.origin);
    query.searchParams.set('offset',String(offset)); query.searchParams.set('limit','100');
    const value = await ready(query.pathname+query.search); mediaList(value.items || []);
    if (value.has_more || value.total > offset + (value.items || []).length) content.append(button('Next page',() => items(url,title,offset+100),true));
    if (offset) content.append(button('Previous page',() => items(url,title,Math.max(0,offset-100)),true));
  }
  async function catalog(params) {
    const kind = params.get('kind') === 'Series' ? 'Series' : 'Movie', query = params.get('q') || '';
    heading('On Demand','Movies and series from your configured media servers');
    content.append(el('div',{class:'tabs'},el('a',{href:'#catalog?kind=Movie','aria-current':kind === 'Movie' ? 'page' : undefined},'Movies'),el('a',{href:'#catalog?kind=Series','aria-current':kind === 'Series' ? 'page' : undefined},'Series')));
    const input = el('input',{type:'search',value:query,placeholder:'Search titles','aria-label':'Search titles'});
    content.append(el('form',{class:'toolbar',onsubmit:event => { event.preventDefault(); location.hash='catalog?kind='+kind+'&q='+encodeURIComponent(input.value); }},input,el('button',{type:'submit'},'Search')));
    const offset = Number(params.get('offset')) || 0;
    const value = await ready('/v1/catalog?kind='+kind+'&query='+encodeURIComponent(query)+'&offset='+offset+'&limit=100'); mediaList(value.items || []);
    if (value.total > offset + (value.items || []).length) content.append(el('a',{class:'button secondary',href:'#catalog?kind='+kind+'&q='+encodeURIComponent(query)+'&offset='+(offset+100)},'Next page'));
  }
  async function releases(row) {
    const value = await ready('/v1/torrents/releases?key='+encodeURIComponent(row.key));
    modal(row.title || row.name,el('p',{},row.overview || ''),el('div',{class:'list'},...(value.versions || []).map(version => el('div',{class:'list-item'},el('h3',{},version.name || version.quality),
      el('p',{class:'muted'},[version.quality,bytes(version.size),`${version.seeders || 0} seeders`,version.indexer].filter(Boolean).join(' · ')),
      button('Download selected version',async () => { await api('/v1/torrents/download',{key:row.key,id:version.id,selection:version.selection}); dialog.close(); toast('Download started.'); })))));
  }
  async function torrents(params) {
    const tab = ['search','progress','finished','indexers'].includes(params.get('tab')) ? params.get('tab') : 'progress';
    heading('Torrents','Search, download and watch from your DVR');
    content.append(el('div',{class:'tabs'},...['progress','finished','search','indexers'].map(key => el('a',{href:'#torrents?tab='+key,'aria-current':key === tab ? 'page' : undefined},{progress:'Downloading',finished:'Finished',search:'Search',indexers:'Indexers'}[key]))));
    if (tab === 'search') {
      const q = params.get('q') || '', input = el('input',{type:'search',value:q,required:true,placeholder:'Movie or series','aria-label':'Torrent title'});
      content.append(el('form',{class:'toolbar',onsubmit:event => { event.preventDefault(); location.hash='torrents?tab=search&q='+encodeURIComponent(input.value); }},input,el('button',{type:'submit'},'Search')));
      if (!q) return;
      const value = await ready('/v1/torrents/search?q='+encodeURIComponent(q));
      const grid = el('div',{class:'grid'},...(value.items || []).map(row => card(row,() => releases(row)))); content.append(grid);
      if (!value.items?.length) empty(content,'No results.'); return;
    }
    const value = await ready('/v1/torrents/'+tab);
    if (!value.items?.length) return empty(content,'No '+(tab === 'finished' ? 'finished downloads' : tab === 'progress' ? 'active downloads' : 'configured indexers')+'.');
    if (tab === 'indexers') { content.append(el('div',{class:'list'},...value.items.map(row => el('div',{class:'list-item'},row.name)))); return; }
    if (tab === 'finished') { content.append(el('div',{class:'grid'},...value.items.map(row => card(row,async () => {
      const files = await ready('/v1/torrents/files?key='+encodeURIComponent(row.key));
      heading(row.title || 'Finished download','Choose an episode or movie'); mediaList(files.items || []); if (files.message) toast(files.message);
      content.append(button('Remove finished download',() => confirmAction('Remove download?', 'This removes the downloaded files from the DVR.',async () => { await api('/v1/torrents/remove',{key:row.key}); await render(); }),true));
    })))); return; }
    content.append(el('div',{class:'list'},...value.items.map(row => el('section',{class:'list-item'},el('h2',{},row.title || row.name || 'Download'),el('progress',{max:100,value:Number(row.percent) || 0}),
      el('p',{class:'muted'},`${Number(row.percent || 0).toFixed(1)}% · ${row.state || ''} · ${bytes(row.rate)}/s`),el('div',{class:'actions'},
        ...['pause','resume'].map(action => button(action === 'pause' ? 'Pause' : 'Resume',async () => { await api('/v1/torrents/'+action,{id:row.id}); await render(); },true)),
        button('Cancel',() => confirmAction('Cancel download?',row.title || row.name || '',async () => { await api('/v1/torrents/cancel',{id:row.id}); await render(); }),true))))));
  }
  async function appAction(row, action, extra = {}) { await api('/v1/apps/action',{id:row.id,action,...extra}); toast('App updated.'); }
  async function about(row) {
    const value = await api('/v1/apps/details?id='+encodeURIComponent(row.id));
    const list = el('dl');
    for (const [key,label] of [['package','Package'],['version','Version'],['version_code','Version code'],['target_sdk','Target Android SDK'],['installer','Installed from'],['installed_at','Installed'],['updated_at','Updated'],['app_bytes','App size'],['data_bytes','User data'],['cache_bytes','Cache']]) {
      if (value[key] != null) list.append(el('dt',{},label),el('dd',{},key.endsWith('_bytes') ? bytes(value[key]) : String(value[key])));
    }
    for (const [key,label] of [['app','App size'],['data','User data'],['cache','Cache']]) if (value.storage?.[key] != null) list.append(el('dt',{},label),el('dd',{},bytes(value.storage[key])));
    const permissions = el('div',{},el('h3',{},'Permissions'));
    for (const permission of value.permissions || []) {
      const input = el('input',{type:'checkbox',checked:permission.granted,disabled:!permission.editable,onchange:() => task(async () => { try { await appAction(row,'permission',{permission:permission.name,granted:input.checked}); } catch (error) { input.checked=!input.checked; throw error; } })});
      permissions.append(el('label',{class:'inline'},input,permission.name.replace('android.permission.','').replaceAll('_',' ')));
    }
    const actions = el('div',{class:'actions about-actions'});
    for (const [action,label] of [['force-stop','Force stop'],['clear-defaults','Clear defaults'],['clear-cache','Clear cache'],['clear-data','Clear data'],['uninstall','Uninstall']]) {
      if (action==='clear-cache' && value.can_clear_cache===false || action==='clear-defaults' && value.can_clear_defaults===false) continue;
      actions.append(button(label,async () => {
      if (['clear-data','uninstall'].includes(action)) confirmAction(label+'?',action === 'clear-data' ? 'This erases this app’s accounts and settings on the DVR.' : 'This removes the app from your DVR.',async () => { await appAction(row,action,{confirmed:true}); await render(); });
      else { await appAction(row,action); await about(row); }
    },true)); }
    modal(value.name || row.name,art(value.art_url || row.art_url,'detail-art'),list,permissions,actions);
  }
  function uploader(label, accept, action) {
    const input = el('input',{type:'file',accept,class:'file-input','aria-label':label});
    const box = el('label',{class:'upload-area'},label,input);
    input.addEventListener('change',() => { if (input.files.length) task(() => action(input.files[0])); input.value=''; });
    box.addEventListener('dragover',event => { event.preventDefault(); box.classList.add('dragging'); });
    box.addEventListener('dragleave',() => box.classList.remove('dragging'));
    box.addEventListener('drop',event => { event.preventDefault(); event.stopPropagation(); box.classList.remove('dragging'); if (event.dataTransfer.files.length) task(() => action(event.dataTransfer.files[0])); });
    return box;
  }
  async function upload(path, file, type, progress) {
    return await new Promise((resolve,reject) => {
      const xhr = new XMLHttpRequest(); xhr.open('POST',local(path)); xhr.withCredentials=true;
      xhr.setRequestHeader('Content-Type',type); xhr.setRequestHeader('X-OpenTiVo-CSRF',csrf); xhr.setRequestHeader('X-OpenTiVo-Web','1');
      xhr.upload.onprogress=event => { if (event.lengthComputable) progress.value=event.loaded/event.total*100; };
      xhr.onerror=() => reject(Error('Upload interrupted. Check the DVR connection.'));
      xhr.onload=() => { try { const value=JSON.parse(xhr.responseText); if (xhr.status<200 || xhr.status>=300) reject(Error(value.error || 'Upload was not accepted.')); else resolve(value); } catch { reject(Error('The DVR returned an invalid upload response.')); } };
      xhr.send(file);
    });
  }
  async function apk(file) {
    if (!session?.paired) return;
    if (!/\.apk$/i.test(file.name) || file.size > 512*1048576 || !file.size) throw Error('Choose one APK of 512 MiB or less.');
    const progress=el('progress',{max:100,value:0}); modal('Review Android TV app',el('p',{},'Uploading '+file.name+' for review…'),progress);
    const uploaded=await upload('/v1/android/apks',file,'application/vnd.android.package-archive',progress);
    await reviewApk(uploaded.id);
  }
  async function reviewApk(identity) {
    const value=await api('/v1/apps/apks/'+identity+'/review');
    modal('Install this application?',art(value.icon_url,'detail-art'),el('h3',{},value.name),el('p',{},value.developer || value.package),el('p',{class:'muted'},'Version '+(value.version || 'unknown')+' · '+bytes(value.bytes)),el('p',{},value.message),el('div',{class:'actions'},
      el('button',{type:'button',disabled:!value.can_install,onclick:() => task(async () => {
        const job=await api('/v1/android/install-jobs',{import_id:value.id,sha256:value.sha256,package:value.package,target_id:value.target_id,confirmed:true});
        const message=el('p',{},job.message); modal('Installing '+value.name,message);
        for (let n=0;n<150;n++) { const current=await api('/v1/android/install-jobs/'+job.id,undefined,null); message.textContent=current.message; if (!['queued','starting','installing'].includes(current.phase)) { if (current.installed) toast(value.name+' installed.'); return; } await sleep(2000); }
        message.textContent='Installation is continuing on the DVR. Check Apps shortly.';
      })},'Install application'),button('Discard',async () => { await api('/v1/apps/apks/discard',{id:value.id}); dialog.close(); },true)));
  }
  async function apps() {
    heading('Apps','Open and manage apps on your DVR');
    content.append(uploader('Choose an APK, or drop one anywhere in this window','.apk',apk));
    const value=await api('/v1/apps');
    if (!value.items?.length) empty(content,'No apps are installed.');
    content.append(el('div',{class:'list'},...(value.items || []).map(row => el('section',{class:'list-item'},art(row.art_url,'app-icon'),el('h2',{},row.name),el('p',{class:'muted'},row.package || row.description || 'Built-in app'),el('div',{class:'actions'},
      button('Open on DVR',async () => { await api('/v1/apps/launch',{id:row.id}); toast('Opening '+row.name+' on DVR.'); }),
      ...(row.id==='youtube' ? [button(row.visible ? 'Hide' : 'Show',async () => { await appAction(row,'visibility',{visible:!row.visible}); await render(); },true)] : [button('Uninstall',() => confirmAction('Uninstall '+row.name+'?','The app will be removed from the DVR.',async () => { await appAction(row,'uninstall',{confirmed:true}); await render(); }),true),button('About',() => about(row),true)]))))));
    const pending=await api('/v1/android/apks');
    if (pending.items?.length) content.append(el('section',{class:'panel'},el('h2',{},'Waiting for review'),...pending.items.map(row=>el('div',{class:'programme'},el('span',{},row.name || row.label || row.package || 'Uploaded APK'),button('Review app',()=>reviewApk(row.id),true)))));
  }
  async function remote() {
    heading('Remote','Control the DVR from your phone, tablet or computer');
    const signal=controller.signal;
    const preview=el('img',{class:'remote-display',alt:'Live DVR screen',src:'/v1/display/stream'});
    signal.addEventListener('abort',() => preview.removeAttribute('src'),{once:true}); content.append(preview);
    const key=(label,name=label) => button(label,async () => { await api('/v1/remote',{key:name}); });
    const pad=el('div',{class:'remote-pad'},el('span',{class:'blank'}),key('↑','UP'),el('span',{class:'blank'}),key('←','LEFT'),key('OK','SELECT'),key('→','RIGHT'),el('span',{class:'blank'}),key('↓','DOWN'),el('span',{class:'blank'}));
    content.append(el('section',{class:'remote panel'},el('div',{class:'remote-keys'},key('TiVo','TIVO'),key('My Shows','NOWSHOWING'),key('Guide','GUIDE')),pad,
      el('div',{class:'remote-keys'},...[["Live TV","LIVETV"],["Back","LEFT"],["Zoom","ZOOM"],["Rewind","REVERSE"],["Play","PLAY"],["Forward","FORWARD"],["Replay","REPLAY"],["Pause","PAUSE"],["Advance","ADVANCE"],["Record","RECORD"],["Info","INFO"],["Stop","FPSTOP"],["Channel +","CHANNELUP"],["Clear","CLEAR"],["Channel −","CHANNELDOWN"],...[1,2,3,4,5,6,7,8,9,0].map(n=>[String(n),'NUM'+n]),["Enter","ENTER"],["A","ACTION_A"],["B","ACTION_B"],["C","ACTION_C"],["D","ACTION_D"],["Thumbs up","THUMBSUP"],["Thumbs down","THUMBSDOWN"]].map(([label,name])=>key(label,name)))));
  }
  async function messages() { heading('Messages'); const value=await api('/v1/messages'); if (!value.items?.length) empty(content,'No new messages.'); else content.append(...value.items.map(row=>el('section',{class:'panel'},el('h2',{},row.title),el('p',{},row.body)))); }
  async function settings() {
    heading('Settings','Manage this browser and your DVR');
    content.append(el('section',{class:'panel'},el('h2',{},session.device.name),el('p',{class:'muted'},'MIPSdvr '+session.device.version),button('Disconnect this browser',async () => { await api('/web/logout',{}); csrf=''; session=null; dialog.close(); showPairing(); },true)));
    const channels=el('section',{class:'panel'},el('h2',{},'Local Channels'),el('p',{},'Import or export the dynamic stream and guide sources used by your DVR.'),el('a',{class:'button secondary',href:'/v1/local-channels/tvlist',download:'LocalChannels.TVLIST'},'Export .TVLIST'),uploader('Import .TVLIST','.TVLIST,.tvlist',async file => {
      if (file.size>32*1048576) throw Error('Choose a .TVLIST file of 32 MiB or less.');
      const body=JSON.parse(await file.text());
      confirmAction('Import channel sources?','This applies the source list to your DVR.',async () => {
        const result=await api('/v1/local-channels/tvlist',body); toast(result.message || 'Channel import started.');
      });
    })); content.append(channels);
    content.append(el('section',{class:'panel'},el('h2',{},'DVR update'),el('p',{},'Upload a signed MIPSdvr update. Installation must be confirmed on the DVR.'),uploader('Choose an update ZIP','.zip',async file => {
      const progress=el('progress',{max:100,value:0}); modal('Uploading DVR update',progress);
      const result=await upload('/v1/updates',file,'application/zip',progress); modal('Update ready',el('p',{},result.message || 'Confirm the update on your DVR.'));
    })));
    const shares=await api('/v1/pc-libraries');
    content.append(el('section',{class:'panel'},el('h2',{},'PC libraries'),el('p',{class:'muted'},'Use OpenTiVo Desktop on a PC to share its folders. The PC must remain online to serve its files.'),...(shares.items || []).map(row=>el('p',{},row.name || 'Shared PC'))));
  }
  async function render() {
    if (!session?.paired) return;
    clearInterval(refresh); refresh=null; controller?.abort(); controller=new AbortController(); const mine=++routeId;
    document.body.classList.remove('nav-open'); $('menu').setAttribute('aria-expanded','false');
    const [name, query='']=(location.hash.slice(1) || 'home').split('?',2), params=new URLSearchParams(query);
    for (const link of $('navigation').querySelectorAll('a')) { if (link.hash.slice(1)===name) link.setAttribute('aria-current','page'); else link.removeAttribute('aria-current'); }
    content.replaceChildren(el('p',{class:'loading'},'Loading…'));
    try {
      if (name==='home') await home(); else if (name==='guide') await guide(); else if (name==='shows') await items('/v1/myshows','My Shows');
      else if (name==='catalog') await catalog(params); else if (name==='items') await items(params.get('url') || '/v1/myshows',params.get('title') || 'Episodes');
      else if (name==='torrents') await torrents(params); else if (name==='apps') await apps(); else if (name==='remote') await remote();
      else if (name==='messages') await messages(); else if (name==='settings') await settings(); else { location.hash='home'; return; }
    } catch (error) { if (error.name!=='AbortError' && mine===routeId) content.append(el('div',{class:'error',role:'alert'},error.message),button('Try again',render,true)); }
  }
  $('menu').addEventListener('click',() => { const open=document.body.classList.toggle('nav-open'); $('menu').setAttribute('aria-expanded',String(open)); });
  $('close-dialog').addEventListener('click',() => dialog.close()); dialog.addEventListener('close',stopPlayer);
  window.addEventListener('hashchange',() => task(render));
  window.addEventListener('pagehide',() => { controller?.abort(); stopPlayer(); });
  window.addEventListener('dragover',event => { if (session?.paired && event.dataTransfer.types.includes('Files')) event.preventDefault(); });
  window.addEventListener('drop',event => { if (session?.paired) { event.preventDefault(); const file=[...event.dataTransfer.files].find(file=>/\.apk$/i.test(file.name)); if (file) task(()=>apk(file)); } });
  task(async () => { session=await api('/web/session',undefined,null); csrf=session.csrf; if (session.paired) mount(); else showPairing(); });
})();
