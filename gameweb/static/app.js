/* ==========================================================
 * 军棋网页版前端
 *  浏览器 ⇄ /api/* ⇄ 后端 GameSession ⇄ 军棋服务器
 *  棋盘坐标：绝对坐标 0..59 = row*5+col，红方 0..29 / 蓝方 30..59
 * ========================================================== */

const DEFAULT_LAYOUT = [
  9, 8, 9, 8, 9,
  10, 0, 3, 0, 1,
  2, 10, 0, 7, 5,
  4, 0, 6, 0, 7,
  6, 3, 4, 5, 11,
  11, 12, 11, 8, 7,
];
const PIECES = {
  0: '空', 1: '司令', 2: '军长', 3: '师长', 4: '旅长', 5: '团长', 6: '营长',
  7: '连长', 8: '排长', 9: '工兵', 10: '炸弹', 11: '地雷', 12: '军旗',
};
const CAMPS = new Set([11, 13, 17, 21, 23, 36, 38, 42, 46, 48]);
const LOCAL_CAMPS = new Set([6, 8, 12, 16, 18]);

let sid = null;
let es = null;
let state = null;
let deployLayout = DEFAULT_LAYOUT.slice();
let deployEditing = false;
let selFrom = null;
let legalSet = new Set();
let swapA = null;

const $ = (id) => document.getElementById(id);

/* ---------------------------------------------------------- 工具 */
function post(path, body) {
  return fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body || {}),
  }).then(r => r.json()).catch(e => ({ ok: false, msg: String(e) }));
}
function cmd(op, extra) {
  if (!sid) return Promise.resolve({ ok: false });
  return post('/api/cmd', Object.assign({ sid, op }, extra || {}));
}
function localToAbs(i, team) {
  const r = Math.floor(i / 5), c = i % 5;
  return ((team === 1 ? 5 - r : 6 + r) * 5) + c;
}
function absToLocal(a, team) {
  const r = Math.floor(a / 5), c = a % 5;
  return ((team === 1 ? 5 - r : r - 6) * 5) + c;
}
function fmt(t) {
  const d = new Date(t * 1000);
  return d.toTimeString().slice(0, 8);
}

/* ---------------------------------------------------------- 连接 */
async function login() {
  const guest = $('guest').checked;
  const body = {
    guest,
    account: guest ? '' : $('account').value.trim(),
    password: guest ? '' : $('password').value,
    nick: $('nick').value.trim(),
    auto_deploy: $('autodeploy').checked,
  };
  $('btn-login').disabled = true;
  $('hint').textContent = '正在连接军棋服务器…';
  const r = await post('/api/login', body);
  $('btn-login').disabled = false;
  if (!r.ok) { $('hint').textContent = '登录失败：' + (r.msg || ''); return; }
  sid = r.sid;
  deployLayout = DEFAULT_LAYOUT.slice();
  setBanner('已连接 会话 ' + sid);
  subscribe();
}

function setBanner(t) { $('hint').textContent = t; }

function subscribe() {
  if (es) { es.close(); es = null; }
  if (new URLSearchParams(location.search).get('poll') === '1') { subscribePoll(); return; }
  let since = 0;
  es = new EventSource(`/api/events?sid=${encodeURIComponent(sid)}&since=${since}`);
  es.onmessage = (ev) => {
    let obj;
    try { obj = JSON.parse(ev.data); } catch (e) { return; }
    if (obj.state) { state = obj.state; render(); }
    if (obj.type === 'closed') { setBanner('会话已结束'); }
  };
  es.onerror = () => { /* EventSource 自动重连 */ };
}

let pollTimer = null;
function subscribePoll() {
  if (pollTimer) clearInterval(pollTimer);
  pollTimer = setInterval(async () => {
    if (!sid) return;
    try {
      const r = await fetch('/api/state?sid=' + encodeURIComponent(sid)).then(x => x.json());
      if (r.ok) { state = r.state; render(); }
    } catch (e) { /* 忽略网络抖动 */ }
  }, 1000);
}

async function logout() {
  if (!sid) return;
  await post('/api/logout', { sid });
  sid = null; state = null;
  if (es) { es.close(); es = null; }
  if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
  render();
  setBanner('已断开');
}

/* ---------------------------------------------------------- 棋盘 */
function buildBoard() {
  const b = $('board');
  b.innerHTML = '';
  for (let a = 0; a < 60; a++) {
    const d = document.createElement('div');
    d.className = 'cell';
    d.dataset.abs = a;
    d.addEventListener('click', () => onCellClick(a));
    b.appendChild(d);
  }
}
buildBoard();

function myPreviewAbs() {
  // 布阵阶段用本地编辑布局预览
  const out = new Map();
  if (!state || state.team === null || state.team === undefined) return out;
  deployLayout.forEach((v, i) => { if (v) out.set(localToAbs(i, state.team), v); });
  return out;
}

function render() {
  const s = state;
  const phase = s ? s.phase : 'offline';
  const team = s ? s.team : null;

  // 顶部状态
  const pPhase = $('pill-phase');
  const phaseText = {
    offline: '未连接', init: '初始化', connecting: '连接中', login: '登录中',
    lobby: '大厅', matching: '匹配中', deploy: '布阵', battle: '对战中',
    over: '已结束', error: '错误',
  }[phase] || phase;
  pPhase.textContent = phaseText;
  pPhase.className = 'pill ' + (phase === 'error' ? 'on' : (phase === 'offline' ? '' : 'on'));

  const pTeam = $('pill-team');
  pTeam.textContent = team === 1 ? '红方（先手）' : team === 0 ? '蓝方（后手）' : '阵营 --';
  pTeam.className = 'pill ' + (team === 1 ? 'red' : team === 0 ? 'blue' : '');

  const pTurn = $('pill-turn');
  if (s && s.turn === 'me') { pTurn.textContent = '轮到你走'; pTurn.className = 'pill my'; }
  else if (s && s.turn === 'opp') { pTurn.textContent = '等对方'; pTurn.className = 'pill'; }
  else { pTurn.textContent = '--'; pTurn.className = 'pill'; }

  $('pill-timer').textContent = (s && s.timer != null) ? ('⏱ ' + s.timer) : '⏱ --';
  $('me').textContent = s ? ((s.nick || '') + ((!s.guest && s.account) ? ' · ' + s.account : '')) : '--';

  // 半场标签
  if (team === 1 || team === 0) {
    $('label-top').textContent = '对方半场（' + (team === 1 ? '蓝方' : '红方') + '）';
    $('label-bottom').textContent = '我方半场（' + (team === 1 ? '红方' : '蓝方') + '）';
  } else {
    $('label-top').textContent = '上半场（红方）';
    $('label-bottom').textContent = '下半场（蓝方）';
  }

  // 格子
  const preview = (phase === 'deploy' && !s.layout_sent) ? myPreviewAbs() : null;
  const cells = s ? s.cells : [];
  const lastMove = s && s.moves && s.moves.length ? s.moves[s.moves.length - 1] : null;
  const flip = (team === 1);   // 红方半场在绝对坐标上方，显示时翻到下方
  for (let a = 0; a < 60; a++) {
    const el = $('board').children[a];
    const info = cells[a] || { mine: 0, opp: 0, camp: CAMPS.has(a), contested: false };
    el.className = 'cell';
    el.textContent = '';
    el.style.order = flip ? ((11 - Math.floor(a / 5)) * 5 + (a % 5)) : a;
    if (team !== null && team !== undefined) {
      const myHalf = (team === 1 ? a < 30 : a >= 30);
      el.classList.add(myHalf ? 'mine-half' : 'opp-half');
    }
    if (info.camp) el.classList.add('camp');
    const row = Math.floor(a / 5);
    if ((team === 1 && row === 0) || (team === 0 && row === 11)) el.classList.add('base');

    // 布阵阶段用编辑中的布局预览我的半场
    let mineV = preview ? (preview.get(a) || 0) : info.mine;
    let oppV = info.opp;

    if (mineV) {
      el.classList.add('piece', 'mine');
      if (team === 0) el.classList.add('blue-side');
      el.textContent = PIECES[mineV] || mineV;
      const tag = document.createElement('span');
      tag.className = 'tag';
      tag.textContent = a;
      el.appendChild(tag);
    } else if (oppV) {
      el.classList.add('enemy');
      const tag = document.createElement('span');
      tag.className = 'tag';
      tag.textContent = a;
      el.appendChild(tag);
    }
    if (info.contested) el.classList.add('contested');
    if (lastMove && (a === lastMove.from || a === lastMove.to)) el.classList.add('last');
    if (selFrom === a) el.classList.add('sel');
    if (legalSet.has(a)) el.classList.add('target');
  }

  // 布阵编辑器
  renderDeploy(s);

  // 日志 / 玩家 / 流量 / 结算
  renderLogs(s);
  renderPlayers(s);
  renderTraffic(s);
  renderResult(s);

  $('lay-state').textContent = s
    ? (s.layout_sent ? (s.layout_acked ? '布阵已确认' : '布阵已发送，等确认') : '未布阵')
    : '';
}

/* ---------------------------------------------------------- 布阵编辑器 */
function renderDeploy(s) {
  const box = $('deploy');
  if (!s || (s.phase !== 'deploy' && s.phase !== 'battle' && s.phase !== 'lobby')) {
    box.classList.add('hidden');
    return;
  }
  if (s.phase === 'lobby' || s.phase === 'matching') { box.classList.add('hidden'); return; }
  box.classList.remove('hidden');
  box.innerHTML = '';
  const t = document.createElement('div');
  t.className = 'muted';
  t.style.marginBottom = '6px';
  t.textContent = '布阵编辑：点两个格子交换（行营不可放子）。我方半场本地序号 0=前线';
  box.appendChild(t);

  const g = document.createElement('div');
  g.className = 'deploygrid';
  const order = [];
  for (let r = 5; r >= 0; r--) for (let c = 0; c < 5; c++) order.push(r * 5 + c);
  order.forEach((i) => {
    const v = deployLayout[i];
    const d = document.createElement('div');
    d.className = 'dcell' + (LOCAL_CAMPS.has(i) ? ' camp' : '') + (v ? ' has' : '');
    if (swapA === i) d.classList.add('sel');
    d.textContent = LOCAL_CAMPS.has(i) ? '营' : (v ? PIECES[v] : i);
    d.title = '本地 ' + i;
    d.addEventListener('click', () => onDeployCell(i));
    g.appendChild(d);
  });
  box.appendChild(g);

  const info = document.createElement('div');
  info.className = 'muted';
  const valid = validateLayout(deployLayout);
  info.textContent = valid.ok ? ('棋子 ' + countPieces() + '/25 · 校验通过') : ('✗ ' + valid.msg);
  info.style.color = valid.ok ? 'var(--ok)' : 'var(--err)';
  box.appendChild(info);
}

function countPieces() { return deployLayout.filter(v => v > 0).length; }

function validateLayout(lay) {
  if (lay.length !== 30) return { ok: false, msg: '需要 30 格' };
  const cnt = {};
  lay.forEach(v => { if (v) cnt[v] = (cnt[v] || 0) + 1; });
  const need = { 1: 1, 2: 1, 3: 2, 4: 2, 5: 2, 6: 2, 7: 3, 8: 3, 9: 3, 10: 2, 11: 3, 12: 1 };
  for (const k in need) {
    if ((cnt[k] || 0) !== need[k]) return { ok: false, msg: PIECES[k] + ' 数量不对' };
  }
  for (const i of LOCAL_CAMPS) if (lay[i] !== 0) return { ok: false, msg: '行营必须为空' };
  if (!lay.slice(25, 30).includes(12)) return { ok: false, msg: '军旗必须在底线' };
  for (let i = 0; i < 20; i++) if (lay[i] === 11) return { ok: false, msg: '地雷只能在最后两行' };
  for (let i = 0; i < 5; i++) if (lay[i] === 10) return { ok: false, msg: '炸弹不能在第一行' };
  return { ok: true, msg: '' };
}

function onDeployCell(i) {
  if (LOCAL_CAMPS.has(i)) return;
  if (swapA === null) { swapA = i; render(); return; }
  if (swapA === i) { swapA = null; render(); return; }
  const t = deployLayout[swapA];
  deployLayout[swapA] = deployLayout[i];
  deployLayout[i] = t;
  swapA = null;
  render();
}

/* ---------------------------------------------------------- 点击棋盘 */
function onCellClick(a) {
  if (!state) return;
  if (state.phase === 'deploy' && !state.layout_sent) {
    // 布阵阶段点自己的格子：跳到编辑器交换
    const team = state.team;
    const myHalf = team === 1 ? a < 30 : a >= 30;
    if (!myHalf) return;
    const li = absToLocal(a, team);
    if (LOCAL_CAMPS.has(li)) return;
    if (swapA === null) { swapA = li; render(); return; }
    const t = deployLayout[swapA];
    deployLayout[swapA] = deployLayout[li];
    deployLayout[li] = t;
    swapA = null;
    render();
    return;
  }
  if (!(state.battle_started || state.phase === 'battle')) return;
  if (state.turn !== 'me') { setBanner('还没轮到你走'); return; }
  const cell = state.cells[a];
  if (!cell) return;
  if (selFrom === null) {
    if (!cell.mine) return;
    selFrom = a;
    legalSet = computeTargets(a);
    render();
    return;
  }
  if (selFrom === a) { selFrom = null; legalSet = new Set(); render(); return; }
  if (legalSet.has(a)) {
    cmd('move', { from: selFrom, to: a });
    selFrom = null; legalSet = new Set();
    render();
    return;
  }
  if (cell.mine) { selFrom = a; legalSet = computeTargets(a); render(); }
  else { selFrom = null; legalSet = new Set(); render(); }
}

function computeTargets(from) {
  const out = new Set();
  const s = state;
  if (!s) return out;
  const mine = new Set(), opp = new Set(), occ = new Set();
  s.cells.forEach(c => {
    if (c.mine) { mine.add(c.abs); occ.add(c.abs); }
    if (c.opp) { opp.add(c.abs); occ.add(c.abs); }
  });
  const piece = (s.cells[from] || {}).mine;
  if (!piece || piece === 11 || piece === 12) return out;
  const fr = Math.floor(from / 5), fc = from % 5;
  for (let t = 0; t < 60; t++) {
    if (t === from || mine.has(t)) continue;
    if (CAMPS.has(t) && opp.has(t)) continue;
    const tr = Math.floor(t / 5), tc = t % 5;
    const dr = Math.abs(tr - fr), dc = Math.abs(tc - fc);
    let ok = false;
    if ((dr === 1 && dc === 0) || (dr === 0 && dc === 1)) ok = true;
    else if (dr === 1 && dc === 1 && (CAMPS.has(t) || CAMPS.has(from))) ok = true;
    else if (dr === 0 || dc === 0) {
      ok = true;
      if (fr === tr) {
        const step = tc > fc ? 1 : -1;
        for (let c = fc + step; c !== tc; c += step) if (occ.has(fr * 5 + c)) { ok = false; break; }
      } else {
        const step = tr > fr ? 1 : -1;
        for (let r = fr + step; r !== tr; r += step) if (occ.has(r * 5 + fc)) { ok = false; break; }
      }
    }
    if (ok) out.add(t);
  }
  return out;
}

/* ---------------------------------------------------------- 面板渲染 */
function renderLogs(s) {
  const box = $('log');
  if (!s) { box.textContent = ''; return; }
  const lines = (s.logs || []).slice(-120).map(l =>
    `<div class="l"><span class="t">${fmt(l.t)}</span><span class="m ${l.level}">${esc(l.msg)}</span></div>`);
  const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
  box.innerHTML = lines.join('');
  if (atBottom) box.scrollTop = box.scrollHeight;
}
function renderPlayers(s) {
  const box = $('players');
  if (!s) { box.textContent = ''; return; }
  const ps = s.players || [];
  box.innerHTML = ps.length
    ? ps.map(p => `<div class="l"><span class="t">·</span><span class="m">${esc(p.name)} <span class="muted">积分 ${p.score}</span></span></div>`).join('')
    : '<div class="muted">房间暂无玩家列表（进区后由服务器推送 0x0106）</div>';
}
function renderTraffic(s) {
  const box = $('traffic');
  if (!s) { box.textContent = ''; return; }
  const rows = (s.traffic || []).slice(-60).map(t => {
    const dir = t.dir === 'C>S' ? '↑ 上行' : '↓ 下行';
    const cls = t.dir === 'C>S' ? 'cs' : 'sc';
    return `<div class="l"><span class="t">${fmt(t.t)}</span><span class="m ${cls}">${dir} off=0x${(t.off || 0).toString(16).padStart(4, '0')} len=${t.len} ${esc(t.hex || '')}</span></div>`;
  });
  const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
  box.innerHTML = rows.join('') || '<div class="muted">暂无流量</div>';
  if (atBottom) box.scrollTop = box.scrollHeight;
}
function renderResult(s) {
  const box = $('result');
  if (!s || !s.result) { box.innerHTML = '<div class="muted">尚无结算</div>'; return; }
  const r = s.result;
  let html = '';
  if (r.n1) {
    html += `<div>${esc(r.n1)} <b>${r.s1}</b>  vs  ${esc(r.n2)} <b>${r.s2}</b></div>`;
    html += `<div class="muted">我方 ${esc(r.me)} 积分 ${r.my_score} / 对方 ${r.opp_score}</div>`;
    html += '<div class="mono" style="margin-top:8px">我方布局（本地 30 格）：<br>' + grid(r.my_layout) + '</div>';
    html += '<div class="mono" style="margin-top:8px">对方布局（本地 30 格）：<br>' + grid(r.opp_layout) + '</div>';
  } else {
    html = '<pre class="mono">' + esc(JSON.stringify(r, null, 1)) + '</pre>';
  }
  box.innerHTML = html;
}
function grid(lay) {
  if (!lay) return '-';
  let out = '';
  for (let r = 0; r < 6; r++) {
    out += lay.slice(r * 5, r * 5 + 5).map(v => (v ? PIECES[v] : '空').padStart(2, ' ')).join(' ') + '\n';
  }
  return '<pre>' + esc(out) + '</pre>';
}
function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c]));
}

/* ---------------------------------------------------------- 事件绑定 */
$('guest').addEventListener('change', () => {
  $('acctbox').classList.toggle('hidden', $('guest').checked);
});
$('btn-login').addEventListener('click', login);
$('btn-logout').addEventListener('click', logout);
$('btn-again').addEventListener('click', async () => {
  const guest = $('guest').checked;
  await logout();
  await login();
});
$('btn-enter').addEventListener('click', () => cmd('enter'));
$('btn-start').addEventListener('click', () => cmd('start'));
$('btn-refresh').addEventListener('click', () => cmd('refresh'));
$('btn-leave').addEventListener('click', () => cmd('leave'));
$('btn-resign').addEventListener('click', () => { if (confirm('确定认输？')) cmd('resign'); });
$('btn-lay-default').addEventListener('click', async () => {
  const r = await fetch('/api/layout?kind=default').then(x => x.json());
  deployLayout = r.layout.slice(); swapA = null; render();
});
$('btn-lay-random').addEventListener('click', async () => {
  const t = (state && state.team !== null && state.team !== undefined) ? state.team : 1;
  const r = await fetch('/api/layout?kind=random&team=' + t).then(x => x.json());
  deployLayout = r.layout.slice(); swapA = null; render();
});
$('btn-lay-send').addEventListener('click', async () => {
  const v = validateLayout(deployLayout);
  if (!v.ok) { alert('布阵不合法：' + v.msg); return; }
  await cmd('deploy', { layout: deployLayout });
  setBanner('布阵已发送');
});
document.querySelectorAll('.tab').forEach(t => {
  t.addEventListener('click', () => {
    document.querySelectorAll('.tab').forEach(x => x.classList.remove('active'));
    document.querySelectorAll('.pane').forEach(x => x.classList.remove('active'));
    t.classList.add('active');
    $('pane-' + t.dataset.tab).classList.add('active');
  });
});
$('acctbox').classList.toggle('hidden', $('guest').checked);

render();

/* 开发便利：?demo=1 用本地假数据预览棋盘（不连服务器） */
function demoState() {
  const team = 1;
  const cells = [];
  const mine = new Map();
  DEFAULT_LAYOUT.forEach((v, i) => { if (v) mine.set(localToAbs(i, team), v); });
  const oppCells = [8, 13, 17, 22, 27, 31, 36, 41];
  for (let a = 0; a < 60; a++) {
    cells.push({ abs: a, row: Math.floor(a / 5), col: a % 5, mine: mine.get(a) || 0,
      opp: oppCells.includes(a) ? 1 : 0, camp: CAMPS.has(a), contested: a === 41 });
  }
  return {
    sid: 'demo', phase: 'battle', team, seat: 'red', nick: 'PLAYER_A',
    account: '', guest: true, profile: {}, players: [{ name: 'PLAYER_A', score: 1000 }, { name: 'PLAYER_B', score: 1012 }],
    opponent: { name: 'PLAYER_B' }, cells, turn: 'me', timer: 47,
    layout_sent: true, layout_acked: true, battle_started: true, result: null,
    moves: [{ t: Date.now() / 1000 - 20, side: 'me', from: 12, to: 11, flags: '0100' },
            { t: Date.now() / 1000 - 10, side: 'opp', from: 31, to: 36, flags: '0100' }],
    logs: [
      { t: Date.now() / 1000 - 40, level: 'info', msg: '登录成功：PLAYER_A' },
      { t: Date.now() / 1000 - 35, level: 'info', msg: '进区 0x0007 [03 00]' },
      { t: Date.now() / 1000 - 30, level: 'info', msg: '开始匹配 0x000a' },
      { t: Date.now() / 1000 - 25, level: 'info', msg: '★ 对局开始，阵营=红方（先手）' },
      { t: Date.now() / 1000 - 24, level: 'info', msg: '布阵 0x000b 已发送（红方原值，25 子）' },
      { t: Date.now() / 1000 - 23, level: 'info', msg: '布阵确认 0x010b' },
      { t: Date.now() / 1000 - 22, level: 'info', msg: '战斗开始 0x010a，轮到你走' },
      { t: Date.now() / 1000 - 20, level: 'info', msg: '我方走子被接受：12 → 11' },
      { t: Date.now() / 1000 - 10, level: 'warn', msg: '对方走子 31 → 36，轮到你了' },
    ],
    traffic: [
      { t: Date.now() / 1000 - 40, dir: 'C>S', off: 1, len: 3, hex: '9e0001' },
      { t: Date.now() / 1000 - 40, dir: 'S>C', off: 258, len: 40, hex: '01a52ba41f...' },
      { t: Date.now() / 1000 - 39, dir: 'C>S', off: 0, len: 24, hex: '4f2f3f88 00 ...' },
      { t: Date.now() / 1000 - 25, dir: 'S>C', off: 261, len: 3, hex: '010300' },
      { t: Date.now() / 1000 - 20, dir: 'C>S', off: 8, len: 2, hex: '0c0b' },
    ],
    alive: true, error: '',
  };
}

/* 开发便利：?auto=guest&nick=PLAYER_A&go=1 自动登录并进区匹配 */
(function autoStart(){
  const q = new URLSearchParams(location.search);
  if (q.get('demo') === '1') { state = demoState(); render(); setBanner('演示数据（未连接服务器）'); return; }
  if (q.get('auto') === 'guest') {
    $('guest').checked = true;
    $('acctbox').classList.add('hidden');
    if (q.get('nick')) $('nick').value = q.get('nick');
    if (q.get('acct')) { $('guest').checked = false; $('acctbox').classList.remove('hidden'); $('account').value = q.get('acct'); $('password').value = q.get('pwd') || ''; }
    setTimeout(async () => {
      await login();
      if (q.get('go') === '1') {
        setTimeout(() => { cmd('enter'); }, 800);
        setTimeout(() => { cmd('start'); }, 1800);
      }
    }, 250);
  }
})();
