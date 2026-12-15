'use strict';
const by = id => document.getElementById(id);
const panes = document.querySelectorAll('nav [data-pane]');
for (const tab of panes) {
  tab.onclick = () => {
    if (!by(tab.dataset.pane).hidden) return;
    for (const other of panes) {
      other.setAttribute('aria-pressed', String(other === tab));
      by(other.dataset.pane).hidden = other !== tab;
    }
    if (tab.dataset.pane === 'notesPage' && !notePaged) {
      by('noteRows').scrollTop = by('noteRows').scrollHeight;
    }
  };
}
function icon(name) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  const use = document.createElementNS(ns, 'use');
  svg.setAttribute('aria-hidden', 'true');
  use.setAttribute('href', '#' + name);
  svg.append(use);
  return svg;
}
function connection(label, online=false) {
  by('connection').textContent = label;
  by('connection').classList.toggle('online', online);
}
let admin = false, active = false, uploading = false, stopping = false;
let inviteUrl = '', expires = 0, fileSearchTimer, noteSearchTimer;
let fileCursor = 0, noteCursor = 0, fileVersion = 0, noteVersion = 0;
let fileKey = null, noteKey = null, filePaged = false, notePaged = false;
let sendingText = false;
let joinTicket = new URLSearchParams(location.hash.slice(1)).get('join') || '';
if (joinTicket) history.replaceState(null, '', location.pathname);
const msg = value => { by('feedback').textContent = value; };
const run = fn => async event => {
  try { await fn(event); } catch (err) {
    msg(err.message);
  }
};
async function api(path, body) {
  const options = body === undefined ? {} : {method:'POST', headers:{'Content-Type':'application/json','X-Yun':'1'}, body:JSON.stringify(body)};
  let response;
  try { response = await fetch('/api/' + path, options); }
  catch { throw Error('连接中断，请检查电脑服务和 Wi-Fi。'); }
  const value = await response.json();
  if (!response.ok) {
    if (response.status === 401 && active) gate(value.error);
    throw Error(value.error || '请求失败，请重试。');
  }
  return value;
}
function gate(message) {
  active = false;
  if (by('viewer').open) by('close').click();
  by('home').hidden = true;
  by('gate').hidden = false;
  connection('等待连接');
  by('gateInfo').textContent = message;
  by('joinForm').hidden = !joinTicket;
  const ua = navigator.userAgent;
  by('deviceName').value = /iPad/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1) ? '我的 iPad' :
    /iPhone/.test(ua) ? '我的 iPhone' : /Android/.test(ua) ? '我的安卓设备' : '我的设备';
}
by('joinForm').onsubmit = async event => {
  event.preventDefault();
  const button = event.target.querySelector('button');
  button.disabled = true;
  try {
    await api('join', {ticket:joinTicket, name:by('deviceName').value, password:by('roomPassword').value});
    joinTicket = '';
    await start();
  } catch(err) { by('gateInfo').textContent = err.message; }
  finally { button.disabled = false; }
};
async function invitation(renew=false) {
  const data = await api('admin/invite', renew ? {} : undefined);
  expires = data.expires;
  if (data.url !== inviteUrl) {
    inviteUrl = data.url;
    const qr = new window.YunQR(-1, 0);
    qr.addData(inviteUrl);
    qr.make();
    const n = qr.getModuleCount(), step = 6, size = (n+8)*step;
    const canvas = by('code');
    canvas.width = canvas.height = size;
    const ctx = canvas.getContext('2d');
    ctx.fillStyle = '#fff'; ctx.fillRect(0,0,size,size);
    ctx.fillStyle = '#182923';
    for (let y=0;y<n;y++) for (let x=0;x<n;x++)
      if (qr.isDark(y,x)) ctx.fillRect((x+4)*step,(y+4)*step,step,step);
  }
  countdown();
}
function countdown() {
  const left = Math.max(0,expires-Math.floor(Date.now()/1000));
  by('ttl').textContent = left ? '有效 ' + Math.floor(left/60) + ':' + String(left%60).padStart(2,'0') : '正在换码';
}
function control(label, fn) {
  const b = document.createElement('button'); b.type='button'; b.textContent=label; b.className='outline';
  b.onclick = run(fn); return b;
}
function el(tag, cls, content) {
  const node = document.createElement(tag); node.className=cls; node.textContent=content; return node;
}
function sizeText(n) {
  if(n<1024) return n+' B';
  if(n<1048576) return (n/1024).toFixed(1)+' KB';
  if(n<1073741824) return (n/1048576).toFixed(1)+' MB';
  return (n/1073741824).toFixed(2)+' GB';
}
function showDialog() {
  const dialog=by('viewer');
  if (dialog.showModal) dialog.showModal(); else dialog.setAttribute('open','');
}
const categoryNames = {all:'全部', music:'音乐', image:'图片', video:'视频', document:'文档', data:'数据'};
let selectedCategory = 'all';
for (const [key, label] of Object.entries(categoryNames)) {
  const button = control(label, async () => {
    selectedCategory = key;
    for (const chip of by('filters').children) chip.setAttribute('aria-pressed', chip === button);
    by('inboxStatus').textContent = '';
    await listKind('file');
  });
  button.className = 'filter';
  button.dataset.category = key;
  button.setAttribute('aria-pressed',key === 'all');
  by('filters').append(button);
}

function resetViewer() {
  for (const id of ['viewImage','viewAudio','viewVideo','fullText','copy','fileInfo','save','deleteNote']) by(id).hidden = true;
  for (const id of ['viewAudio','viewVideo']) {
    const player = by(id);
    player.pause();
    if (player.hasAttribute('src')) { player.removeAttribute('src'); player.load(); }
  }
  by('viewImage').removeAttribute('src');
  by('copyMsg').textContent = '';
}
async function view(item) {
  resetViewer();
  by('viewTitle').textContent = item.kind === 'text' ? item.sender + ' 的信息' : item.name;
  const download = by('save');
  download.href = '/api/download/' + item.id;
  download.download = item.kind === 'text' ? '文字-' + item.id + '.txt' : item.name;
  download.hidden = false;
  const previewUrl = '/api/preview/' + item.id;
  if (item.preview === 'note' || item.preview === 'plain') {
    const data = item.kind === 'text' ? {text:item.text} : await api('preview/' + item.id);
    by('fullText').value = data.text;
    by('fullText').hidden = by('copy').hidden = false;
    by('copy').textContent = data.truncated ? '复制预览文字' : '复制全文';
    if (data.truncated) by('copyMsg').textContent = '已显示前 64 KiB，下载可查看全文。';
    if (item.kind === 'text') {
      const remove = by('deleteNote');
      remove.hidden = false;
      remove.onclick = async () => {
        if (!confirm('从所有设备的共享信息列表中删除这一条？')) return;
        remove.disabled = true;
        try {
          await api('delete/' + item.id, {});
          by('close').click();
          by('noteStatus').textContent = '已删除这条信息。';
          await listKind('text');
        } catch (err) { by('copyMsg').textContent = err.message; }
        finally { remove.disabled = false; }
      };
    }
  } else if (item.preview.startsWith('image/')) {
    by('viewImage').hidden = false;
    by('viewImage').src = previewUrl;
  } else if (item.preview.startsWith('audio/') || item.preview.startsWith('video/')) {
    const player = by(item.category === 'music' ? 'viewAudio' : 'viewVideo');
    player.hidden = false;
    player.src = previewUrl;
  } else {
    by('fileInfo').hidden = false;
    by('fileInfo').textContent = categoryNames[item.category] + ' · ' + sizeText(item.size) +
      '。下载后，可用设备上的关联应用打开。';
    if (admin && /\.(docx|xlsx|pptx|odt|ods|odp)$/i.test(item.name)) {
      try {
        await api('admin/open/' + item.id, {});
        by('inboxStatus').textContent = '已在电脑上打开“' + item.name + '”。';
        return;
      } catch (err) { by('copyMsg').textContent = err.message; }
    }
  }
  showDialog();
}
for (const id of ['viewImage', 'viewAudio', 'viewVideo']) {
  by(id).onerror = () => { if (!by(id).hidden) by('copyMsg').textContent = '此设备无法预览该格式，可下载原件后打开。'; };
}
by('viewer').addEventListener('close', resetViewer);
by('close').onclick = () => {
  const d = by('viewer');
  if (d.close) d.close(); else { d.removeAttribute('open'); resetViewer(); }
};
by('copy').onclick=async()=>{
  const box=by('fullText');
  try {
    if(navigator.clipboard && window.isSecureContext) await navigator.clipboard.writeText(box.value);
    else { box.focus(); box.select(); box.setSelectionRange(0,box.value.length); if(!document.execCommand('copy')) throw Error(); }
    by('copyMsg').textContent='已复制。';
  } catch { box.focus(); box.select(); by('copyMsg').textContent='请长按选中的文字，选择“复制”。'; }
};
function fileCard(item) {
  const isNote = item.kind === 'text';
  const title = isNote ? item.excerpt : item.name;
  const card = el('article','file-card','');
  card.dataset.category = item.category;
  const head = el('div','file-head','');
  const time = new Date(item.created*1000).toLocaleString('zh-CN');
  head.append(el('span','type-label',categoryNames[item.category]), el('span','file-size',sizeText(item.size)));
  const name = el('div','file-name',title);
  name.title = title + '\n' + item.sender + ' · ' + time;
  const openText = item.category === 'image' ? '预览' : (item.category === 'music' || item.category === 'video' ? '播放' : '打开');
  const actions = el('div','card-actions','');
  let open;
  if (item.preview === 'application/pdf') {
    open = el('a','',openText);
    open.href = '/api/preview/' + item.id;
    open.target = '_blank';
    open.rel = 'noopener';
  } else {
    open = control(openText, () => view(item));
  }
  open.className = 'card-action';
  const download = el('a','','↓');
  download.href = '/api/download/' + item.id;
  download.download = isNote ? '文字-' + item.id + '.txt' : item.name;
  download.className = 'card-action icon download';
  const remove = control('×', async () => {
    const warning = isNote ? '文字将从所有设备的共享收件箱删除。' : '电脑存储的这一份文件也会删除。';
    if (!confirm('删除“' + title.slice(0,100) + '”？\n' + warning)) return;
    remove.disabled = true;
    try {
      await api('delete/' + item.id, {});
      by('inboxStatus').textContent = '已删除“' + title.slice(0,60) + '”。';
      await listKind(isNote ? 'text' : 'file');
    } catch (err) {
      by('inboxStatus').textContent = err.message;
      remove.disabled = false;
    }
  });
  remove.className = 'card-action icon delete';
  open.setAttribute('aria-label', openText + ' ' + title.slice(0,100));
  open.title = openText + ' ' + title.slice(0,100);
  download.setAttribute('aria-label', '下载 ' + title.slice(0,100));
  download.title = '下载 ' + title.slice(0,100);
  remove.setAttribute('aria-label', '删除 ' + title.slice(0,100));
  remove.title = '删除 ' + title.slice(0,100);
  download.replaceChildren(icon('download'));
  remove.replaceChildren(icon('bin'));
  const badge = el('span', 'badge', '');
  badge.append(icon(Object.prototype.hasOwnProperty.call(categoryNames,item.category) ? item.category : 'data'));
  const content = el('span', 'file-content', '');
  content.append(name, head);
  if (item.category === 'image') {
    const thumb = document.createElement('img');
    thumb.className = 'file-thumb';
    thumb.alt = '';
    thumb.loading = 'lazy';
    thumb.decoding = 'async';
    thumb.onerror = () => thumb.remove();
    thumb.src = '/api/thumbnail/' + item.id;
    badge.append(thumb);
  }
  open.replaceChildren(badge, content);
  actions.append(download, remove);
  card.append(open, actions);
  return card;
}
function legacyCopy(text) {
  const field = document.createElement('textarea');
  field.className = 'clipboard-field';
  field.readOnly = true;
  field.value = text;
  const previous = document.activeElement;
  document.body.append(field);
  try {
    field.focus({preventScroll:true});
    field.select();
    field.setSelectionRange(0,field.value.length);
    return document.execCommand('copy');
  } finally {
    field.remove();
    previous?.focus({preventScroll:true});
  }
}
async function copyNote(item, button) {
  try {
    if (window.isSecureContext && navigator.clipboard) {
      await navigator.clipboard.writeText(item.text);
    } else if (!legacyCopy(item.text)) {
      throw Error();
    }
    by('noteStatus').textContent = '已复制整条信息。';
    button.classList.add('copied');
    setTimeout(() => button.classList.remove('copied'), 1100);
  } catch {
    await view(item);
    const field = by('fullText');
    field.focus(); field.select(); field.setSelectionRange(0,field.value.length);
    by('copyMsg').textContent = '浏览器未允许直接复制。全文已选中，可使用系统的“复制”。';
  }
}
function noteRow(item) {
  const row = el('div','note-row','');
  const button = control('', () => copyNote(item, button));
  button.className = 'note-copy';
  const avatar = pixelAvatar(item.sender_avatar);
  avatar.title = item.sender + ' · ' + avatar.title;
  button.append(avatar,el('span','note-line',item.text.slice(0,500).replace(/[\r\n]+/g,' ')));
  button.title = item.sender + ' · 点击复制整条信息';
  button.setAttribute('aria-label','复制来自' + item.sender + '的信息：' + item.excerpt);
  const title = (item.text || item.excerpt || '这一条').replace(/\s+/g,' ');
  const remove = control('删除', async () => {
    if (!confirm('删除“' + title.slice(0,100) + '”？\n文字将从所有设备的共享收件箱删除。')) return;
    remove.disabled = true;
    try {
      await api('delete/' + item.id, {});
      by('noteStatus').textContent = '已删除这条信息。';
      await listKind('text');
    } catch (err) {
      by('noteStatus').textContent = err.message;
      remove.disabled = false;
    }
  });
  remove.className = 'note-delete';
  remove.replaceChildren(icon('bin'));
  remove.title = '删除这条信息';
  remove.setAttribute('aria-label','删除来自' + item.sender + '的信息');
  row.append(button, remove);
  return row;
}
async function listKind(kind, append=false, pollOnly=false) {
  const notes = kind === 'text';
  const search = by(notes ? 'noteSearch' : 'search').value;
  const seq = notes ? ++noteVersion : ++fileVersion;
  const query = new URLSearchParams({q:search, kind:notes ? 'text' : 'file', category:notes ? 'all' : selectedCategory});
  const cursor = notes ? noteCursor : fileCursor;
  const known = notes ? noteKey : fileKey;
  if (append && cursor) query.set('before', cursor);
  if (pollOnly && known) query.set('known', known);
  const data = await api('items?' + query);
  if ((notes ? noteVersion : fileVersion) !== seq || data.unchanged) return;
  if (notes) noteKey = append ? null : data.pageKey;
  else fileKey = append ? null : data.pageKey;
  const rows = by(notes ? 'noteRows' : 'rows');
  const nearBottom = !notes || rows.scrollHeight - rows.scrollTop - rows.clientHeight < 28;
  const keepFromBottom = notes && append ? rows.scrollHeight - rows.scrollTop : 0;
  if (!append) rows.replaceChildren();
  if (notes) notePaged = append; else filePaged = append;
  const items = notes ? data.items.slice().reverse() : data.items;
  if (notes && !append) rows.append(el('div','note-spacer',''));
  if (notes && append) {
    const frag = document.createDocumentFragment();
    items.forEach(item => frag.append(noteRow(item)));
    const first = rows.querySelector('.note-row');
    if (first) rows.insertBefore(frag, first);
    else rows.append(frag);
  } else {
    items.forEach(item => rows.append(notes ? noteRow(item) : fileCard(item)));
  }
  const hasRow = !!(notes ? rows.querySelector('.note-row') : rows.querySelector('.file-card'));
  if (!hasRow && !rows.querySelector('.empty')) {
    const empty = notes ? '还没有信息。' : '还没有文件。';
    const filtered = search || (!notes && selectedCategory !== 'all');
    const placeholder = el('div','empty','');
    placeholder.append(icon(filtered ? 'find' : notes ? 'chat' : 'folderIcon'),
      el('strong','',filtered ? '没有匹配的记录' : empty.slice(0,-1)),
      el('small','',filtered ? '试试其他关键词或分类' : notes ? '在下方添加信息，与电脑共享' : '上传文件后，可在已连接的设备上查看'));
    rows.append(placeholder);
  }
  const last = data.items.length ? data.items[data.items.length - 1].id : 0;
  if (notes) noteCursor = last; else fileCursor = last;
  by(notes ? 'noteMore' : 'more').hidden = !data.more;
  if (notes && hasRow) {
    const follow = !append && (!pollOnly || nearBottom);
    requestAnimationFrame(() => {
      if (append) rows.scrollTop = Math.max(0, rows.scrollHeight - keepFromBottom);
      else if (follow) rows.scrollTop = rows.scrollHeight;
    });
  }
}
async function listBoth() {
  await Promise.all([listKind('file'), listKind('text')]);
}
by('more').onclick = run(() => listKind('file', true));
by('noteMore').onclick = run(() => listKind('text', true));
by('search').oninput = () => { clearTimeout(fileSearchTimer); fileSearchTimer = setTimeout(run(() => listKind('file')), 180); };
by('noteSearch').oninput = () => { clearTimeout(noteSearchTimer); noteSearchTimer = setTimeout(run(() => listKind('text')), 180); };
by('draft').onkeydown = e => {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && e.keyCode !== 229) {
    e.preventDefault();
    if (!by('sendText').disabled) by('textPane').requestSubmit();
  }
};
async function submitText(value, clearDraft) {
  const text = String(value || '');
  if (!text.trim()) { by('noteStatus').textContent = '请先输入信息。'; by('draft').focus(); return; }
  if (sendingText) return;
  sendingText = true;
  by('sendText').disabled = true;
  try {
    await api('text', {text});
    const draft = by('draft');
    if (clearDraft && draft.value === text) draft.value = '';
    by('noteStatus').textContent = '已添加信息，点击该行可复制。';
    by('noteSearch').value = '';
    draft.focus();
    await listKind('text');
  } catch (err) {
    by('noteStatus').textContent = err.message;
  } finally {
    sendingText = false;
    by('sendText').disabled = false;
  }
}
by('textPane').onsubmit = run(async e => {
  e.preventDefault();
  await submitText(by('draft').value, true);
});
by('pick').onclick=()=>by('picker').click();
function upload(file, position) {
  return new Promise((resolve,reject)=>{
    const xhr=new XMLHttpRequest();
    xhr.open('POST','/api/upload'); xhr.setRequestHeader('X-Yun','1');
    xhr.setRequestHeader('X-Filename',encodeURIComponent(file.name));
    xhr.setRequestHeader('Content-Type','application/octet-stream');
    by('bar').value=0; msg(position+' '+file.name);
    xhr.upload.onprogress=e=>{
      if(e.lengthComputable) by('bar').value=Math.round(100*e.loaded/e.total);
      if(e.lengthComputable && e.loaded===e.total) msg(position+' '+file.name+' · 正在保存到电脑…');
    };
    xhr.onload=()=>{
      if(xhr.status===201) return resolve();
      let why='上传未完成'; try { why=JSON.parse(xhr.responseText).error || why; } catch {}
      if(xhr.status===401) gate(why);
      reject(Error(why));
    };
    xhr.onerror=xhr.onabort=()=>reject(Error('连接中断，请重新选择该文件发送。'));
    xhr.send(file);
  });
}
async function sendFiles(files) {
  if(!files.length||uploading) return;
  uploading=true; by('pick').disabled=true; by('bar').hidden=false;
  let done=0; const failed=[];
  try {
    for(let i=0;i<files.length;i++) {
      try {await upload(files[i],(i+1)+'/'+files.length); done++;}
      catch(err){failed.push(files[i].name+'：'+err.message);}
      if(!active) break;
    }
    msg(failed.length ? '已上传 '+done+' / '+files.length+' 个文件。\n'+failed.join('\n') : '上传完成，共 '+done+' 个文件');
    if(active) await listKind('file');
  } finally {uploading=false; by('pick').disabled=false; by('bar').hidden=true; by('picker').value='';}
}
by('picker').onchange=run(e=>sendFiles(Array.from(e.target.files)));
for (const type of ['dragenter', 'dragover', 'drop']) {
  document.addEventListener(type, run(async event => {
    const data = event.dataTransfer;
    if (!data || !Array.from(data.types).includes('Files')) return;
    event.preventDefault();
    const ready = active && !uploading && !by('viewer').open;
    data.dropEffect = ready ? 'copy' : 'none';
    if (ready && type === 'drop') await sendFiles(Array.from(data.files));
  }), true);
}
const avatarNames = [
  '苹果 梨 橙子 柠檬 香蕉 葡萄 西瓜 草莓 菠萝 樱桃 水蜜桃 猕猴桃 牛油果 椰子 芒果 哈密瓜 龙头 星星 番茄 蓝莓',
  '击剑手 魔法师 宇航员 海盗旗 厨师 侦探 忍者 画家 农夫 飞行员 国王 弓箭 潜水面镜 机器人 幽灵 小丑 消防员 攀岩者 精灵 歌手',
  '小猫 小狗 兔子 棕熊 熊猫 狐狸 青蛙 企鹅 考拉 狮子 奶牛 小鹿 老鼠 小猪 老虎 鲸鱼 大象 灰狼 猫头鹰 乌龟',
  '相机 手柄 红皮书 钥匙 茶杯 灯泡 火箭 收音机 沙漏 雨伞 背包 电视 指南针 试管 铅笔 闹钟 礼盒 帆船 耳机 摇杆'
].map(group => group.split(' '));
const avatarGroups = ['水果','角色','动物','物品'];
const avatarAtlas = new Image();
avatarAtlas.src = '/avatars.png?v=48';
function pixelAvatar(seed) {
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = 48;
  canvas.className = 'pixel-avatar';
  canvas.setAttribute('aria-hidden','true');
  const ctx = canvas.getContext('2d');
  ctx.imageSmoothingEnabled = true;
  ctx.imageSmoothingQuality = 'high';
  if (!seed) {
    canvas.title = '历史设备';
    ctx.fillStyle = '#e7eadd'; ctx.fillRect(0,0,48,48);
    ctx.fillStyle = '#778679'; ctx.fillRect(18,9,12,12); ctx.fillRect(12,27,24,12);
    return canvas;
  }
  const slot = parseInt(seed,16) % 80;
  const row = Math.floor(slot/20), col = slot%20;
  canvas.title = avatarGroups[row] + ' · ' + avatarNames[row][col];
  const paint = () => ctx.drawImage(avatarAtlas,col*48,row*48,48,48,0,0,48,48);
  if (avatarAtlas.complete && avatarAtlas.naturalWidth) paint();
  else avatarAtlas.addEventListener('load',paint,{once:true});
  return canvas;
}
let deviceListKey = null;
let deviceRequest = 0;
async function devices() {
  const request = ++deviceRequest;
  const data = await api('admin/devices');
  const key = JSON.stringify(data);
  if(request !== deviceRequest || key === deviceListKey) return;
  const box = by('devices');
  box.replaceChildren();
  for(const dev of data) {
    const line=el('div','device','');
    line.title = dev.host ? '本机 · ' + dev.label : dev.label;
    line.append(pixelAvatar(dev.avatar),el('span','device-name',dev.label + (dev.host ? ' · 本机' : '')));
    if (!dev.host) {
      const revoke = control('×', async()=>{if(confirm('解除与“'+dev.label+'”的配对？')){await api('admin/revoke',{id:dev.id,avatar:dev.avatar});await devices();}});
      revoke.title = '解除配对';
      revoke.setAttribute('aria-label','解除与' + dev.label + '的配对');
      line.append(revoke);
    }
    box.append(line);
  }
  deviceListKey = key;
}
by('renew').onclick=run(()=>invitation(true));
by('folder').onclick=run(()=>api('admin/folder',{}));
by('stop').onclick=run(async()=>{
  if(!confirm('停止中转站会断开所有设备。确认当前传输都已完成？')) return;
  await api('admin/stop',{}); active=false; stopping=true; gate('中转站已停止。在电脑上运行 yun.py 可以重新启动。'); by('connection').textContent='已停止';
});
async function start(){
  let me;
  try {me=await api('me');} catch(err){
    gate(joinTicket && err.message.includes('扫描') ? '确认设备名称，连接后即可与电脑共享文件和信息。' : err.message);
    return;
  }
  active=true; admin=me.admin; by('gate').hidden=true; by('home').hidden=false;
  connection('已连接', true);
  by('who').replaceChildren(pixelAvatar(me.avatar), el('span','device-name',me.name+' · 文件保存在 Windows 电脑'));
  by('folder').hidden=by('manage').hidden=by('pairCard').hidden=!admin;
  if(admin) {
    by('addr').textContent=new URL(me.url).host;
    await Promise.all([invitation(),devices()]);
  }
  await listBoth();
  await pullDoc();
}
let docRevision = -1, docDirty = false, docTimer = 0, docSending = null, docWarned = false;
async function pullDoc() {
  let data;
  try { data = await api('doc'); }
  catch (err) {
    if (!docWarned && String(err.message || '').indexOf('找不到') >= 0) {
      docWarned = true;
      msg('写字板要等中转站重新打开才会生效。');
    }
    return;
  }
  if (docDirty) return;
  const text = String(data.text || '');
  const revision = Number(data.revision || 0);
  if (revision === docRevision && by('meetDoc').value === text) return;
  docRevision = revision;
  const box = by('meetDoc');
  if (box.value === text) return;
  const pos = box.selectionStart;
  box.value = text;
  if (document.activeElement === box) {
    const next = Math.min(pos, box.value.length);
    box.selectionStart = box.selectionEnd = next;
  }
}
async function pushDoc() {
  const box = by('meetDoc');
  const text = box.value;
  docSending = text;
  by('docState').textContent = '同步中…';
  let data;
  try { data = await api('doc', {text}); }
  catch (err) {
    by('docState').textContent = '同步失败，正在重试';
    if (!docWarned && String(err.message || '').indexOf('找不到') >= 0) {
      docWarned = true;
      msg('写字板要等中转站重新打开才会生效。');
    }
    clearTimeout(docTimer);
    docTimer = setTimeout(pushDoc, 2000);
    return;
  }
  docRevision = Number(data.revision || 0);
  if (box.value !== docSending) {
    docDirty = true;
    clearTimeout(docTimer);
    docTimer = setTimeout(pushDoc, 500);
  } else {
    docDirty = false;
    by('docState').textContent = '已同步';
  }
}
by('meetDoc').addEventListener('input', () => {
  by('docState').textContent = '等待同步';
  docDirty = true;
  clearTimeout(docTimer);
  docTimer = setTimeout(pushDoc, 500);
});
let polling=false;
async function poll(){
  if(!active||stopping||document.hidden||polling) return;
  polling=true;
  try {
    if (!uploading && !by('viewer').open) {
      const jobs = [];
      if (!filePaged && !by('rows').contains(document.activeElement)) jobs.push(listKind('file', false, true));
      if (!notePaged && !by('noteRows').contains(document.activeElement)) jobs.push(listKind('text', false, true));
      if (jobs.length) await Promise.all(jobs);
      else await api('me');
      await pullDoc();
    } else await api('me');
    if(admin) await Promise.all([invitation(),devices()]);
    if (active) connection('已连接', true);
  } catch {if(active) connection('正在重连');}
  finally{polling=false;}
}
setInterval(poll,4500); setInterval(()=>{if(admin&&active) countdown();},1000);
document.addEventListener('visibilitychange',poll);
start().catch(err=>msg(err.message));
