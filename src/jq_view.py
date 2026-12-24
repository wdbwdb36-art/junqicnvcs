#!/usr/bin/env python3
"""军棋对手布局查询页
  python3 jq_view.py            → http://127.0.0.1:8787
"""
import json, os, sqlite3, time, urllib.parse, re, threading, glob
from urllib.parse import urlparse  # noqa
from http.server import HTTPServer, ThreadingHTTPServer, BaseHTTPRequestHandler
try:
    from jq_config import CFG as _CFG
    _V = _CFG.get("view", {})
except Exception:
    _V = {}
_DB_REL = _V.get("db") or "data/farm.db"
DB = _DB_REL if os.path.isabs(_DB_REL) else os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), _DB_REL)
NAMES={0:'空',1:'司令',2:'军长',3:'师长',4:'旅长',5:'团长',6:'营长',7:'连长',8:'排长',9:'工兵',10:'炸弹',11:'地雷',12:'军旗'}
_SIGUO_RESERVED_RE = re.compile(r'8880[1-9]')
def _siguo_reserved(nick):
    return bool(nick) and bool(_SIGUO_RESERVED_RE.search(str(nick)))

def _siguo_log_cleanup():
    try:
        c=sqlite3.connect(DB)
        c.execute("DELETE FROM siguo_run_logs WHERE ts < datetime('now','localtime','-3 day')")
        c.commit(); c.close()
    except Exception:
        pass
    try:
        base=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        cut=time.time()-3*86400
        for p in glob.glob(os.path.join(base,'logs','siguo*')):
            try:
                if os.path.isfile(p) and os.path.getmtime(p)<cut:
                    os.remove(p)
            except Exception:
                pass
    except Exception:
        pass

def _siguo_log_cleanup_loop():
    while True:
        _siguo_log_cleanup()
        time.sleep(1800)

LOGS_HTML = r"""<!doctype html><meta charset=utf-8><title>采集日志</title>
<style>
body{font-family:ui-monospace,Menlo,monospace;background:#0e1116;color:#c9d1d9;margin:0;padding:12px;font-size:12.5px}
h2{font-size:15px;margin:0 0 10px;color:#58a6ff}
.bar{display:flex;gap:10px;align-items:center;margin-bottom:10px;flex-wrap:wrap}
select,button{font-size:12px;padding:5px 10px;border-radius:6px;border:1px solid #30363d;background:#161b22;color:#c9d1d9}
button{background:#238636;border-color:#238636;cursor:pointer}
#log{background:#05070a;border:1px solid #21262d;border-radius:8px;padding:12px;height:calc(100vh - 110px);overflow:auto;white-space:pre-wrap;word-break:break-all;line-height:1.45}
.g{color:#3fb950}.y{color:#d29922}.r{color:#f85149}.b{color:#58a6ff}
</style>
<h2>🤖 采集器控制 <span id=fs style="color:#8b949e;font-size:12px"></span></h2>
<div class=bar>
  <button onclick="farmGo('start')" style="background:#238636;border-color:#238636">▶ 释放采集者（5个）</button>
  <button onclick="farmGo('stop')" style="background:#da3633;border-color:#da3633">■ 收回采集者</button>
  <button class=g onclick="farmRefresh()">检查状态</button>
  <span id=fmsg style="color:#8b949e;font-size:12px"></span>
</div>

<h2>📋 采集日志 <span id=info style="color:#8b949e;font-size:12px"></span></h2>
<div class=bar>
  <select id=f onchange="load()"></select>
  <button onclick="load()">刷新</button>
  <button onclick="clearLogs()" style="background:#da3633;border-color:#da3633">清空日志</button>
  <label><input type=checkbox id=auto checked> 自动刷新(2s)</label>
  <span id=t style="color:#8b949e"></span>
</div>
<div id=log>加载中...</div>
<script>
async function clearLogs(){
  if(!confirm('确定清空全部日志？')) return;
  const r=await fetch('/api/logs/clear',{method:'POST'});
  const d=await r.json();
  alert(d.ok?('已清空 '+d.deleted+' 条'):('清空失败: '+d.msg));
  load();
}
async function farmRefresh(){
  try{
    const r = await fetch('/api/farm/status');
    const d = await r.json();
    document.getElementById('fs').textContent = d.running
      ? `运行中 · pid=${d.pid} · ${d.workers} 个采集员`
      : '未运行';
    document.getElementById('fs').style.color = d.running ? '#3fb950' : '#8b949e';
  }catch(e){}
}
async function farmGo(act){
  const btnMsg = document.getElementById('fmsg');
  btnMsg.textContent = act==='start' ? '正在释放…' : '正在收回…';
  try{
    const r = await fetch('/api/farm/'+act);
    const d = await r.json();
    btnMsg.textContent = d.msg || (d.ok?'完成':'失败');
    btnMsg.style.color = d.ok ? '#3fb950' : '#f85149';
    farmRefresh();
  }catch(e){ btnMsg.textContent = '请求失败: '+e; }
}
setTimeout(farmRefresh, 800);
setInterval(farmRefresh, 5000);

async function load(){
  const f=document.getElementById('f').value;
  const r=await fetch('/api/logs?file='+encodeURIComponent(f)+'&lines=500');
  const d=await r.json();
  const sel=document.getElementById('f');
  if(d.files && sel.options.length!==d.files.length){
    sel.innerHTML=d.files.map(function(x){return '<option'+(x===d.file?' selected':'')+'>'+x+'</option>'}).join('');
  }
  document.getElementById('info').textContent='当前: '+d.file;
  const el=document.getElementById('log');
  const atBottom=el.scrollHeight-el.scrollTop-el.clientHeight<60;
  el.innerHTML=d.lines.map(function(l){
    var c='';
    if(/✅|布阵✅|结算✅|入库\]|成功/.test(l)) c='g';
    else if(/⚠|timeout|无确认|重试/.test(l)) c='y';
    else if(/异常|失败|错误|丢弃/.test(l)) c='r';
    else if(/team=0x|坐标转换|后手/.test(l)) c='b';
    return '<div class="'+c+'">'+l.replace(/</g,'&lt;')+'</div>';
  }).join('');
  if(atBottom) el.scrollTop=el.scrollHeight;
  document.getElementById('t').textContent=new Date().toLocaleTimeString();
}
load();
setInterval(function(){ if(document.getElementById('auto').checked) load(); },2000);
</script>"""

SIGUO_LOGS_HTML = r"""<!doctype html><meta charset=utf-8><title>四国采集日志</title>
<style>
body{font-family:ui-monospace,Menlo,monospace;background:#0e1116;color:#c9d1d9;margin:0;padding:12px;font-size:12.5px}
h2{font-size:15px;margin:0 0 10px;color:#58a6ff}
.bar{display:flex;gap:10px;align-items:center;margin-bottom:10px;flex-wrap:wrap}
select,button{font-size:12px;padding:5px 10px;border-radius:6px;border:1px solid #30363d;background:#161b22;color:#c9d1d9}
button{background:#238636;border-color:#238636;cursor:pointer}
#log{background:#05070a;border:1px solid #21262d;border-radius:8px;padding:12px;height:calc(100vh - 130px);overflow:auto;white-space:pre-wrap;word-break:break-all;line-height:1.45}
.g{color:#3fb950}.y{color:#d29922}.r{color:#f85149}.b{color:#58a6ff}
</style>
<h2>🀄 四国军棋 · 采集日志 <span id=info style="color:#8b949e;font-size:12px"></span></h2>
<div class=bar>
  <button onclick="load()">刷新</button>
  <button onclick="clearAll()" style="background:#da3633;border-color:#da3633">清空日志</button>
  <label><input type=checkbox id=auto checked> 自动刷新(2s)</label>
  <span id=t style="color:#8b949e"></span>
</div>
<div id=log>加载中...</div>
<script>
async function clearAll(){
  if(!confirm('确定清空四国采集日志？')) return;
  const r=await fetch('/api/siguo/logs/clear',{method:'POST'});
  const d=await r.json();
  alert(d.ok?('已清空 '+(d.deleted||0)+' 条'):('清空失败: '+d.msg));
  load();
}
async function load(){
  const r=await fetch('/api/siguo/logs?lines=800');
  const d=await r.json();
  const lines=d.lines||[];
  document.getElementById('info').textContent=' 共 '+(d.total||0)+' 条 · '+(d.workers||[]).join(' / ');
  const el=document.getElementById('log');
  const atBottom=el.scrollHeight-el.scrollTop-el.clientHeight<60;
  el.innerHTML=lines.map(function(l){
    var c='';
    if(/✅|成功|开局|终局|入库/.test(l)) c='g';
    else if(/等待|超时/.test(l)) c='y';
    else if(/异常|失败|错误/.test(l)) c='r';
    else if(/握手|登录|出征/.test(l)) c='b';
    return '<div class="'+c+'">'+l.replace(/</g,'&lt;')+'</div>';
  }).join('');
  if(atBottom) el.scrollTop=el.scrollHeight;
  document.getElementById('t').textContent=new Date().toLocaleTimeString();
}
load();
setInterval(function(){ if(document.getElementById('auto').checked) load(); },2000);
</script>"""

SIGUOV2_LOGS_HTML = r"""<!doctype html><meta charset=utf-8><title>四国 V2 调试日志</title>
<style>
body{font-family:ui-monospace,Menlo,monospace;background:#0e1116;color:#c9d1d9;margin:0;padding:12px;font-size:12.5px}
h2{font-size:15px;margin:0 0 10px;color:#d2a8ff}
.bar{display:flex;gap:10px;align-items:center;margin-bottom:10px;flex-wrap:wrap}
button{font-size:12px;padding:5px 10px;border-radius:6px;border:1px solid #238636;background:#238636;color:#fff;cursor:pointer}
#log{background:#05070a;border:1px solid #21262d;border-radius:8px;padding:12px;height:calc(100vh - 130px);overflow:auto;white-space:pre-wrap;word-break:break-all;line-height:1.45}
</style>
<h2>🀄 四国军棋 V2 采集调试日志 <span id=info style="color:#8b949e;font-size:12px"></span></h2>
<div class=bar>
  <button onclick="load()">刷新</button>
  <button onclick="clearAll()" style="background:#da3633;border-color:#da3633">清空日志</button>
  <label><input type=checkbox id=auto checked> 自动刷新(2s)</label>
  <span id=t style="color:#8b949e"></span>
</div>
<div id=log>加载中...</div>
<script>
async function clearAll(){
  if(!confirm('确定清空 V2 调试日志？')) return;
  const r=await fetch('/api/siguov2/logs/clear',{method:'POST'});
  const d=await r.json();
  alert(d.ok?('已清空'):('清空失败: '+d.msg)); load();
}
async function load(){
  const r=await fetch('/api/siguov2/logs?lines=800');
  const d=await r.json();
  const lines=d.lines||[];
  document.getElementById('info').textContent=' 共 '+(d.total||0)+' 行';
  const el=document.getElementById('log');
  const atBottom=el.scrollHeight-el.scrollTop-el.clientHeight<60;
  el.innerHTML=lines.map(function(l){return '<div>'+l.replace(/</g,'&lt;')+'</div>';}).join('');
  if(atBottom) el.scrollTop=el.scrollHeight;
  document.getElementById('t').textContent=new Date().toLocaleTimeString();
}
load(); setInterval(function(){ if(document.getElementById('auto').checked) load(); },2000);
</script>"""

SIGUOV2_HTML = r"""<!doctype html><meta charset=utf-8><title>四国军棋 · 新局布局预览</title>
<style>
body{font-family:system-ui,"PingFang SC","Microsoft YaHei",sans-serif;background:#0d1117;color:#c9d1d9;margin:0;padding:8px}
.card{background:#161b22;border:1px solid #30363d;border-radius:8px;padding:7px;margin-bottom:6px}
.title{font-size:12px;color:#58a6ff;margin-bottom:4px}
.muted{color:#8b949e;font-size:11px}
.cols{display:flex;gap:10px;flex-wrap:wrap}
.col{flex:1;min-width:220px}
.mini{display:grid;grid-template-columns:repeat(5,18px);grid-auto-rows:18px;gap:1px;display:inline-grid}
.mc{font-size:7px;line-height:18px;text-align:center;background:#21262d;border-radius:3px;overflow:hidden}
.mc.e{background:#0d1117}
select,button,input{font-size:11px;padding:2px 6px;border-radius:5px;border:1px solid #30363d;background:#21262d;color:#c9d1d9}
button{cursor:pointer;background:#238636;border-color:#238636;margin-left:6px}
.tab{font-size:11px;padding:2px 6px;border:1px solid #30363d;border-radius:5px;cursor:pointer;margin-right:4px;display:inline-block;background:#0d1117}
.tab.on{border-color:#58a6ff;background:#1f6feb33}
.mate{font-size:11px;padding:2px 6px;border:1px solid #30363d;border-radius:5px;cursor:pointer;margin:0 4px 4px 0;display:inline-block;background:#0d1117}
.mate:hover{border-color:#58a6ff}
#board{display:grid;grid-template-columns:repeat(18,31px);grid-auto-rows:31px;gap:1px;font-size:12px}
.bc{background:#21262d;border-radius:3px;text-align:center;line-height:31px;font-size:11px;overflow:hidden}
.bc.void{background:transparent}
.bc.center{background:#30363d;color:#8b949e}
.bc.piece{background:#1f6feb;color:#fff}
.bc.piece.imp{background:#8250df;color:#fff}
.bc.piece.our{background:#d29922;color:#fff}
.bc.bomb{color:#ff3b30;font-weight:bold}
.bc.boss{color:#000;font-weight:bold}
.bc.shi{color:#0b6623;font-weight:bold}
.bc.hd{background:transparent;color:#8b949e;line-height:31px;text-align:center;font-size:11px}
</style>
<div class="card">
  <div class="cols">
    <div class="col">
      <div class="title">敌人的开黑队友 <span class="muted">（点击一键导入；导入到该敌人的对家位）</span></div>
      <div id="mates"><span class="muted">加载中…</span></div>
      <div style="margin-top:6px">
        手动输入：<input id="enemyInput" maxlength="5" size="6" placeholder="5位数字">
        <button onclick="importEnemyInput()">导入</button>
        <span id="enemyTip" class="muted"></span>
      </div>
    </div>
    <div class="col">
      <div class="title">我们的队友 <span class="muted">（导入到棋盘对面）</span></div>
      <div>
        队友编号：<input id="ourInput" maxlength="5" size="6" placeholder="5位数字">
        <button onclick="importOurInput()">导入</button>
        <span id="ourTip" class="muted"></span>
      </div>
    </div>
  </div>
</div>
<div class="card">
  <div class="title" id="tabs">加载中…</div>
  <div id="recent"></div>
  <div style="margin-top:10px">
    该对手位于我的 <select id="dir"><option value="left">左边</option><option value="right">右边</option><option value="top">对面</option></select>
    <button onclick="gen()">生成</button>
  </div>
</div>
<div class="card" id="outcard" style="display:none">
  <div class="title" id="otitle"></div>
  <div id="board"></div>
</div>
<script>
const NAMES={0:'',1:'司令',2:'军长',3:'师长',4:'旅长',5:'团长',6:'营长',7:'连长',8:'排长',9:'工兵',10:'炸弹',11:'地雷',12:'军旗'};
let NAME='', CANDS=[], CUR=0, MATES=[], IMP_ENEMY=null, IMP_OUR=null;

function mini(lay){
  let h='<div class="mini">';
  for(let i=0;i<30;i++){ const v=lay[i]; h+='<div class="mc '+(v?'':'e')+'">'+(v?NAMES[v]:'')+'</div>'; }
  return h+'</div>';
}
function renderTabs(){
  document.getElementById('tabs').innerHTML='<span class="muted" style="margin-right:8px">'+NAME+'</span>'+
    CANDS.map((c,i)=>'<span class="tab'+(i===CUR?' on':'')+'" onclick="pickTab('+i+')">'+c.label+(c.count?' ×'+c.count:'')+'<span class="muted"> '+(c.ts||'')+'</span></span>').join('');
}
function pickTab(i){ CUR=i; renderTabs(); showRecent(); }
function showRecent(){ document.getElementById('recent').innerHTML = CANDS.length? mini(CANDS[CUR].layout) : ''; }

function renderMates(){
  const el=document.getElementById('mates');
  if(!MATES.length){ el.innerHTML='<span class="muted">没有开黑记录</span>'; return; }
  el.innerHTML=MATES.map((p,i)=>'<span class="mate" onclick="importEnemyIdx('+i+')">'+p.id+' <b>'+p.n+'次</b></span>').join('');
}
function importEnemyIdx(i){ importEnemy(MATES[i].id); }
function importEnemyInput(){
  const v=document.getElementById('enemyInput').value.trim();
  if(!/^\d{5}$/.test(v)){ alert('请输入5位数字'); return; }
  importEnemy('棋手 '+v);
}
async function importEnemy(q){
  if(document.getElementById('dir').value==='top'){
    alert('队友作为目标时不支持导入开黑队友，因为开黑队友就是你自己');
    return;
  }
  try{
    const d=await (await fetch('/api/siguo?name='+encodeURIComponent(q))).json();
    if(!d.recent || !d.recent.layout){ alert('没有收录 '+q); return; }
    IMP_ENEMY={name:q, ts:d.recent.ts, layout:d.recent.layout};
    const dir=document.getElementById('dir').value;
    document.getElementById('enemyTip').textContent='已导入 '+q+'（'+(d.recent.ts||'')+'）→ 敌人对家位（'+(dir==='left'?'右边':'左边')+'）';
    gen();
  }catch(e){ alert('查询失败: '+e); }
}
function importOurInput(){
  const v=document.getElementById('ourInput').value.trim();
  if(!/^\d{5}$/.test(v)){ alert('请输入5位数字'); return; }
  importOur('棋手 '+v);
}
async function importOur(q){
  try{
    const d=await (await fetch('/api/siguo?name='+encodeURIComponent(q))).json();
    if(!d.recent || !d.recent.layout){ alert('没有收录 '+q); return; }
    IMP_OUR={name:q, ts:d.recent.ts, layout:d.recent.layout};
    document.getElementById('ourTip').textContent='已导入 '+q+'（'+(d.recent.ts||'')+'）→ 棋盘对面';
    gen();
  }catch(e){ alert('查询失败: '+e); }
}

async function init(){
  NAME=new URLSearchParams(location.search).get('name')||'';
  if(!NAME){ document.getElementById('tabs').textContent='（没有 name 参数）'; return; }
  try{
    const d=await (await fetch('/api/siguo?name='+encodeURIComponent(NAME))).json();
    const lst=d.list||[];
    const labs=['最近一局','最近第二局','最近第三局'];
    for(let i=0;i<Math.min(3,lst.length);i++) CANDS.push({label:labs[i], ts:lst[i].ts, layout:lst[i].layout});
    if(d.common && d.common.layout){
      const key=JSON.stringify(d.common.layout);
      if(!CANDS.some(c=>JSON.stringify(c.layout)===key)){
        CANDS.push({label:'最常用', ts:d.common.ts, layout:d.common.layout, count:d.common.count});
      }
    }
    CUR=0; renderTabs(); showRecent();
    MATES=d.partners3||[]; renderMates();
  }catch(e){ document.getElementById('tabs').textContent='加载失败: '+e; }
}

function zoneMap(dir){
  const out=[];
  for(let i=0;i<30;i++){
    const r=Math.floor(i/5), c=i%5; let x,y;
    if(dir==='bottom'){ x=6+c; y=11+r; }
    else if(dir==='left'){ x=5-r; y=6+c; }
    else if(dir==='right'){ x=11+r; y=6+c; }
    else { x=10-c; y=5-r; }
    out.push([x,y]);
  }
  return out;
}
const CENTER=new Set(['6,6','8,6','10,6','6,8','8,8','10,8','6,10','8,10','10,10']);
function exists(x,y){
  if(y>=0&&y<=5&&x>=6&&x<=10) return true;
  if(y>=11&&y<=16&&x>=6&&x<=10) return true;
  if(y>=6&&y<=10&&x>=0&&x<=5) return true;
  if(y>=6&&y<=10&&x>=11&&x<=16) return true;
  return CENTER.has(x+','+y);
}
function gen(){
  if(!CANDS.length){ alert('没有可用的布局'); return; }
  const dir=document.getElementById('dir').value;
  if(dir==='top' && IMP_ENEMY){ alert('队友作为目标时不支持导入开黑队友，因为开黑队友就是你自己'); return; }
  const cells=zoneMap(dir);
  const zone=new Set(cells.map(a=>a[0]+','+a[1]));
  const pieces={};
  const lay=CANDS[CUR].layout;
  cells.forEach((xy,i)=>{ const v=lay[i]; if(v) pieces[xy[0]+','+xy[1]]={n:NAMES[v],cls:'piece'}; });
  let izone=new Set(), od=null;
  if(IMP_ENEMY && dir!=='top'){
    od=(dir==='left')?'right':'left';
    const ocells=zoneMap(od);
    ocells.forEach((xy,i)=>{ const v=IMP_ENEMY.layout[i]; if(v) pieces[xy[0]+','+xy[1]]={n:NAMES[v],cls:'piece imp'}; });
    izone=new Set(ocells.map(a=>a[0]+','+a[1]));
  }
  let ozone=new Set();
  if(IMP_OUR && dir!=='top'){
    const zcells=zoneMap('top');
    zcells.forEach((xy,i)=>{ const v=IMP_OUR.layout[i]; if(v) pieces[xy[0]+','+xy[1]]={n:NAMES[v],cls:'piece our'}; });
    ozone=new Set(zcells.map(a=>a[0]+','+a[1]));
  }
  let h='<div class="bc hd"></div>';
  for(let x=0;x<17;x++) h+='<div class="bc hd">'+x+'</div>';
  for(let y=0;y<17;y++){
    h+='<div class="bc hd">'+y+'</div>';
    for(let x=0;x<17;x++){
      const key=x+','+y; const pc=pieces[key];
      const inBottom=(y>=11&&y<=16&&x>=6&&x<=10);
      if(CENTER.has(key)){ h+='<div class="bc center">宫</div>'; }
      else if(key==='8,12'){ h+='<div class="bc center">我</div>'; }
      else if(inBottom){ h+='<div class="bc void"></div>'; }
      else if(pc){ const strong=(pc.n==='炸弹')?' bomb':((pc.n==='司令'||pc.n==='军长')?' boss':(pc.n==='师长'?' shi':'')); h+='<div class="bc '+pc.cls+strong+'">'+pc.n+'</div>'; }
      else if(exists(x,y)&&zone.has(key)){ h+='<div class="bc" style="background:#2d333b"></div>'; }
      else if(exists(x,y)&&izone.has(key)){ h+='<div class="bc" style="background:#2d333b"></div>'; }
      else if(exists(x,y)&&ozone.has(key)){ h+='<div class="bc" style="background:#2d333b"></div>'; }
      else if(exists(x,y)){ h+='<div class="bc"></div>'; }
      else { h+='<div class="bc void"></div>'; }
    }
  }
  document.getElementById('board').innerHTML=h;
  const dl={left:'左边',right:'右边',top:'对面'}[dir];
  let t=NAME+' · 位于我的'+dl;
  if(IMP_ENEMY && od) t+=' · 敌人开黑队友 '+IMP_ENEMY.name+' 导入到'+(od==='left'?'左边':'右边');
  if(IMP_OUR && dir!=='top') t+=' · 我们的队友 '+IMP_OUR.name+' 导入到对面';
  document.getElementById('otitle').textContent=t;
  document.getElementById('outcard').style.display='block';
}
init();
</script>"""

HTML=r"""<!doctype html><meta charset=utf-8><title>军棋对手布局库</title>
<style>
body{font-family:system-ui,-apple-system,"PingFang SC";background:#1b1f24;color:#e6e6e6;margin:0;padding:18px}
h1{font-size:18px;margin:0 0 12px}
input,button{font-size:15px;padding:8px 12px;border-radius:8px;border:1px solid #39424d;background:#232a31;color:#eee}
button{cursor:pointer;background:#2d6cdf;border-color:#2d6cdf}
button.g{background:#333c46;border-color:#39424d}
.card{background:#232a31;border:1px solid #313a44;border-radius:12px;padding:14px;margin:12px 0}
.grid{display:grid;grid-template-columns:repeat(5,64px);gap:6px}
.cell{height:56px;border-radius:8px;background:#2f3843;display:flex;align-items:center;justify-content:center;
 font-size:15px;border:1px solid #3b4653;cursor:pointer;position:relative}
.cell.empty{background:#212831;color:#4a5561}
.flag{color:#4ade80;font-weight:700}      /* 军旗 绿 */
.mine{color:#f472b6;font-weight:700}       /* 地雷 粉加粗 */
.bomb{color:#f87171}                       /* 炸弹 红 */
.boss{color:#fbbf24;font-weight:700}       /* 司令/军长 黄加粗 */
.cell .p{position:absolute;bottom:1px;right:3px;font-size:10px;color:#8fa3b8}
.tag{display:inline-block;padding:2px 8px;border-radius:6px;background:#2f3843;margin:2px;font-size:12px}
.recent{outline:2px solid #2d6cdf}
.small .cell{height:34px;font-size:11px;border-radius:6px}
.small .grid{grid-template-columns:repeat(5,40px);gap:4px}
.row{display:flex;gap:14px;flex-wrap:wrap}
.muted{color:#8b9bb0;font-size:13px}
</style>
<h1>军棋对手布局库</h1>
<div class=card style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
  <b style="font-size:13px;color:#c9d1d9">采集器</b>
  <button onclick="farmGo('start')" style="background:#238636;border-color:#238636">▶ 释放采集者（5个）</button>
  <button onclick="farmGo('stop')" style="background:#da3633;border-color:#da3633">■ 收回采集者</button>
  <span id=fs style="font-size:12.5px;color:#8b9bb0">检查中…</span>
</div>
<div><input id=q placeholder="输入对手昵称数字，如 26220" size=22>
<button onclick="load()">查询</button>
<button class=g onclick="clearMarks()">清除标记</button>
<span class=muted id=stat></span></div>
<div id=marks class=card style="display:none"></div>
<div id=out></div>
<script>
let cur='', marks=[];

async function farmRefresh(){
  try{
    const r = await fetch('/api/farm/status');
    const d = await r.json();
    const el = document.getElementById('fs');
    el.textContent = d.running ? `运行中 · pid=${d.pid} · ${d.workers} 个采集员` : '未运行';
    el.style.color = d.running ? '#3fb950' : '#8b9bb0';
  }catch(e){}
}
async function farmGo(act){
  const el = document.getElementById('fs');
  el.textContent = act==='start' ? '正在释放…' : '正在收回…';
  el.style.color = '#8b9bb0';
  try{
    const r = await fetch('/api/farm/'+act);
    const d = await r.json();
    el.textContent = d.msg || (d.ok?'完成':'失败');
    el.style.color = d.ok ? '#3fb950' : '#f85149';
    setTimeout(farmRefresh, 1200);
  }catch(e){ el.textContent = '请求失败: '+e; el.style.color='#f85149'; }
}
setTimeout(farmRefresh, 500);
setInterval(farmRefresh, 5000);

function q(){
  const m=location.search.match(/name=(\d+)/);
  if(m) return m[1];                 // 详情页：URL 参数优先
  const el=document.getElementById('q');
  return el?el.value.trim():'';
}
function load(){cur=q().replace(/[^0-9]/g,'');marks=[];render()}
function clearMarks(){marks=[];render()}
function addMark(pos,op,val){marks.push({pos,op,val});render()}
async function render(){
  if(!cur){document.getElementById('out').innerHTML='';return}
  const r=await fetch('/api?name='+cur+'&marks='+encodeURIComponent(JSON.stringify(marks)));
  const d=await r.json();
  const fr = d.stat_total ? `${d.stat_flees}/${d.stat_total} (${d.stat_rate}%)` : '-';
  document.getElementById('stat').textContent=` 共 ${d.total} 局，符合标记 ${d.filtered} 局　逃跑率：${fr}`+(d.partners&&d.partners.length?`　【常组队(开黑)】${d.partners.map(p=>p.id+' '+p.rate+'%/'+p.n+'次').join('，')}`:'');
  document.getElementById('marks').style.display=marks.length?'block':'none';
  document.getElementById('marks').innerHTML='已标记：'+marks.map((m,i)=>
    `<span class=tag>#${m.pos+1} ${m.op=='not'?'不是':'是'}${d.names[m.val]} <a href="#" onclick="marks.splice(${i},1);render();return false" style=color:#ff7b7b>×</a></span>`).join('');
  let h='';
  if(d.recent){
    h+=`<div class=card><div style="margin-bottom:8px"><span class=muted>（点击格子可标记）</span> 最近一局：<b>${d.recent.ts||''}</b></div>`;
    h+=grid(d.recent.layout,false,d.recent.pos)+'</div>';
  }
  if(d.prob){
    h+='<div class=card><div style="margin-bottom:8px">各位置兵种概率（基于符合标记的局）</div>'+grid(d.prob,true)+'</div>';
  }
  if(d.list&&d.list.length){
    h+='<div class=card"><div style="margin-bottom:8px">历史布局（最多100局，按时间倒序）</div><div class=row>';
    d.list.forEach((m,i)=>{h+=`<div class=small>${grid(m.layout,false,i)}<div class=muted style="font-size:11px">${m.ts||''}</div></div>`});
    h+='</div></div>';
  }
  if(!d.total) h='<div class=card>没有该棋手的记录</div>';
  document.getElementById('out').innerHTML=h;
}
function grid(lay,isProb,idx){
  let s='<div class=grid>';
  // 以「我方视角」显示：对手底线（军旗所在）在最上一行，故行序反转
  // 180° 旋转：行倒序 + 列倒序（等价于"从对面看"）
  const order=[];
  for(let r=5;r>=0;r--) for(let c=4;c>=0;c--) order.push(r*5+c);
  for(const i of order){
    if(isProb){
      const t=lay[i]||[]; const tv=t.length?t[0][0]:-1;
      if(tv===0){   // 行营（空位）：纯黑，不显示文字
        s+=`<div class="cell empty" style="background:#000;color:#000" title="空位"></div>`;
      }else{
        const extra=(tv===12?'flag':tv===11?'mine':tv===10?'bomb':(tv===1||tv===2)?'boss':'');
        s+=`<div class="cell ${extra}" title="${t.map(x=>NAMES[x[0]]+' '+x[1]+'%').join(' / ')}">${t.length?NAMES[tv]:''}<span class=p>${t.length?t[0][1]+'%':''}</span></div>`;
      }
    }else{
      const v=lay[i];
      const extra=(v===12?'flag':v===11?'mine':v===10?'bomb':(v===1||v===2)?'boss':'');
      s+=`<div class="cell ${v?'':'empty'} ${extra}" onclick="mark(${i})">${v?NAMES[v]:''}</div>`;
    }
  }
  return s+'</div>';
}
function mark(pos){
  const v=prompt('标记第 '+(pos+1)+' 格：\n输入 0-12 表示“必须是该棋子”\n输入 -1..-12 表示“不是该棋子”\n(0空 1司令 2军长 3师长 4旅长 5团长 6营长 7连长 8排长 9工兵 10炸弹 11地雷 12军旗)','-1');
  if(v===null)return; const n=parseInt(v); if(isNaN(n)||n>12||n<-12)return;
  if(n>=0) addMark(pos,'is',n); else addMark(pos,'not',-n);
}
const NAMES={0:'空',1:'司令',2:'军长',3:'师长',4:'旅长',5:'团长',6:'营长',7:'连长',8:'排长',9:'工兵',10:'炸弹',11:'地雷',12:'军旗'};
const _q=document.getElementById('q');
if(_q) _q.addEventListener('keydown',e=>{if(e.key=='Enter')load()});
load();
</script>"""
LIST=r"""<!doctype html><meta charset=utf-8><title>已采集玩家</title>
<style>body{font-family:system-ui,"PingFang SC";background:#1b1f24;color:#e6e6e6;margin:0;padding:18px}
input,button{font-size:15px;padding:8px 12px;border-radius:8px;border:1px solid #39424d;background:#232a31;color:#eee}
button{background:#2d6cdf;border-color:#2d6cdf;cursor:pointer}
table{width:100%;border-collapse:collapse;margin-top:12px}
td,th{padding:10px 8px;border-bottom:1px solid #2c343d;text-align:left;font-size:14px}
tr:hover{background:#232a31;cursor:pointer}
a{color:#7ab7ff;text-decoration:none}</style>
<h1 style="font-size:18px">已采集玩家 <span id=c class=muted></span></h1>
<div><input id=f placeholder="搜索昵称数字" size=18 oninput="render()"><button onclick="render()">刷新</button></div>
<table><thead><tr><th>玩家</th><th>局数</th><th>最近采集</th><th>逃跑率</th></tr></thead><tbody id=tb></tbody></table>
<h2 style="font-size:16px;margin:22px 0 8px">每日采集量</h2>
<table><thead><tr><th>日期</th><th>对局数</th><th>独立玩家</th></tr></thead><tbody id=db></tbody></table>
<script>
let all=[];
async function clearLogs(){
  if(!confirm('确定清空全部日志？')) return;
  const r=await fetch('/api/logs/clear',{method:'POST'});
  const d=await r.json();
  alert(d.ok?('已清空 '+d.deleted+' 条'):('清空失败: '+d.msg));
  load();
}
async function load(){all=await (await fetch('/api/list')).json();render()}
function render(){
  const q=document.getElementById('f').value.replace(/[^0-9]/g,'');
  const rows=all.filter(x=>!q||x.name.includes(q));
  document.getElementById('c').textContent='共 '+all.length+' 人';
  document.getElementById('tb').innerHTML=rows.map(x=>
    `<tr onclick="location='/?name=${(x.name.match(/\d+/)||[''])[0]}'"><td>${x.name}</td><td>${x.n}</td><td style="color:#8b9bb0">${x.last||''}</td><td>${x.total?((x.flees||0)+'/'+x.total+' ('+x.flee_rate+'%)'):'-'}</td></tr>`).join('');
}
async function loadDaily(){
  const rows=await (await fetch('/api/daily')).json();
  document.getElementById('db').innerHTML=rows.map(r=>
    `<tr><td>${r.date}</td><td>${r.matches}</td><td>${r.players}</td></tr>`).join('')
    || '<tr><td colspan=3 style=color:#8b9bb0>暂无数据</td></tr>';
}
load();loadDaily();setInterval(()=>{load();loadDaily()},60000);
</script>"""
# ---------- 四国军棋（独立表） ----------
SG_MATCH_T = "siguo_matches"
SG_STAT_T  = "siguo_opp_stats"
SG_LOG_T   = "siguo_run_logs"

def ensure_siguo_tables(c):
    # 四国是 2v2 四人局：旧的双人镜像表(matches/opp_nick)已废弃，升级为 4 座席表
    try:
        cols=[r[1] for r in c.execute("PRAGMA table_info(siguo_matches)")]
        if cols and 'mate_nick' not in cols:
            c.execute("DROP TABLE siguo_matches")
    except Exception:
        pass
    c.executescript("""CREATE TABLE IF NOT EXISTS siguo_matches(
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT,
        my_nick TEXT, my_score INT, my_layout TEXT,
        mate_nick TEXT, mate_score INT, mate_layout TEXT,
        opp1_nick TEXT, opp1_score INT, opp1_layout TEXT,
        opp2_nick TEXT, opp2_score INT, opp2_layout TEXT,
        raw TEXT);
        CREATE TABLE IF NOT EXISTS siguo_opp_stats(
        opp_nick TEXT PRIMARY KEY, total INT DEFAULT 0, flees INT DEFAULT 0, last_ts TEXT);
        CREATE TABLE IF NOT EXISTS siguo_teams(
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, a_nick TEXT, b_nick TEXT);
        CREATE TABLE IF NOT EXISTS siguo_run_logs(
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, level TEXT, worker TEXT, msg TEXT);""")

SG_NICK_COLS = ["my_nick","mate_nick","opp1_nick","opp2_nick"]

_FARM_CARD = """<div class=card style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
  <b style="font-size:13px;color:#c9d1d9">采集器</b>
  <button onclick="farmGo('start')" style="background:#238636;border-color:#238636">▶ 释放采集者（5个）</button>
  <button onclick="farmGo('stop')" style="background:#da3633;border-color:#da3633">■ 收回采集者</button>
  <span id=fs style="font-size:12.5px;color:#8b9bb0">检查中…</span>
</div>
"""

def _siguo_list_html():
    h = LIST
    h = h.replace("<title>已采集玩家</title>", "<title>四国军棋 · 已采集玩家</title>")
    h = h.replace(">已采集玩家 <span", ">四国军棋 · 已采集玩家 <span")
    h = h.replace('</h1>', '</h1><div style="margin:6px 0"><a href="/siguo/logs">📋 四国采集日志</a></div>', 1)
    h = h.replace("/api/list", "/api/siguo/list")
    h = h.replace("/api/daily", "/api/siguo/daily")
    h = h.replace("location='/?name=", "location='/siguo?name=")
    return h

def _siguov2_list_html():
    h = _siguo_list_html()
    h = h.replace("location='/siguo?name=", "location='/siguov2?name=")
    return h

def _siguo_detail_html():
    h = HTML
    h = h.replace("<title>军棋对手布局库</title>", "<title>四国军棋 · 对手布局库</title>")
    h = h.replace("<h1>军棋对手布局库</h1>", "<h1>四国军棋 · 对手布局库</h1>")
    h = h.replace("/api?name=", "/api/siguo?name=")
    h = h.replace(_FARM_CARD, "")
    h = h.replace("setTimeout(farmRefresh, 500);", "")
    h = h.replace("setInterval(farmRefresh, 5000);", "")
    return h

# ---------- 采集器控制 ----------
import subprocess, signal, os as _os

ROOT = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
PID_FILE = "/tmp/junqi-farm.pid"
FARM_LOG = _os.path.join(ROOT, "farm.log")

def _pid_alive(pid):
    try:
        _os.kill(pid, 0)
        return True
    except Exception:
        return False

def farm_status():
    if not _os.path.exists(PID_FILE):
        return {"running": False, "pid": 0, "workers": 0}
    try:
        pid = int(open(PID_FILE).read().strip())
    except Exception:
        return {"running": False, "pid": 0, "workers": 0}
    if not _pid_alive(pid):
        return {"running": False, "pid": 0, "workers": 0}
    n = 0
    try:
        out = subprocess.check_output(["pgrep", "-P", str(pid)], text=True)
        n = len([x for x in out.split() if x])
    except Exception:
        pass
    return {"running": True, "pid": pid, "workers": n or 5}

def farm_start(n=5):
    st = farm_status()
    if st["running"]:
        return {"ok": False, "msg": f"已在运行（pid={st['pid']}，{st['workers']} 个采集员）"}
    env = _os.environ.copy()
    env["FARM_API"] = "http://127.0.0.1:8787/api/ingest"
    env["STAGGER"] = "10"
    env["PYTHONUNBUFFERED"] = "1"
    cmd = ["python3", "-u", _os.path.join(ROOT, "src", "farm_v2.py"),
           "--n", str(n), "--pre", "20", "--rounds", "999999",
           "--db", _os.path.join(ROOT, "data", "farm.db")]
    lf = open(FARM_LOG, "a")
    pr = subprocess.Popen(cmd, cwd=ROOT, env=env,
                          stdout=lf, stderr=subprocess.STDOUT,
                          start_new_session=True)
    open(PID_FILE, "w").write(str(pr.pid))
    return {"ok": True, "pid": pr.pid, "workers": n,
            "msg": f"已释放 {n} 个采集员（pid={pr.pid}）"}

def farm_stop():
    st = farm_status()
    if not st["running"]:
        return {"ok": False, "msg": "当前没有运行中的采集器"}
    pid = st["pid"]
    try:
        _os.killpg(_os.getpgid(pid), signal.SIGTERM)
    except Exception:
        try: _os.kill(pid, signal.SIGKILL)
        except Exception: pass
    time.sleep(1)
    try:
        if _os.path.exists(PID_FILE): _os.remove(PID_FILE)
    except Exception:
        pass
    return {"ok": True, "msg": f"已收回采集者（pid={pid}）"}

class H(BaseHTTPRequestHandler):
    def _send(self,code,body,ct="application/json"):
        self.send_response(code); self.send_header("Content-Type",ct+"; charset=utf-8")
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Length",str(len(body))); self.end_headers(); self.wfile.write(body)
    def do_POST(self):
        import json as _json
        u=urlparse(self.path)
        if u.path=='/api/siguov2/logs/clear':
            try:
                base=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
                p=os.path.join(base,'logs','siguov2.log')
                if os.path.exists(p): open(p,'w').close()
                out=_json.dumps({'ok':True,'msg':'已清空'},ensure_ascii=False).encode()
            except Exception as e:
                out=_json.dumps({'ok':False,'msg':str(e)},ensure_ascii=False).encode()
            self.send_response(200); self.send_header('Content-Type','application/json; charset=utf-8')
            self.send_header('Content-Length',str(len(out))); self.end_headers(); self.wfile.write(out); return
        sg = u.path.startswith('/api/siguo')
        if sg: u=u._replace(path=u.path.replace('/api/siguo','/api',1))
        MATCH_T = SG_MATCH_T if sg else 'matches'
        STAT_T  = SG_STAT_T  if sg else 'opp_stats'
        LOG_T   = SG_LOG_T   if sg else 'run_logs'
        if u.path=='/api/logs_file/clear':
            try:
                if not sg: raise ValueError('only siguo')
                n=int(self.headers.get('Content-Length') or 0)
                body=_json.loads(self.rfile.read(n) or b'{}')
                fn=os.path.basename((body.get('file') or '').strip())
                if not fn.startswith('siguo') or not fn.endswith('.log'):
                    raise ValueError('文件名不合法')
                base=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
                path=os.path.join(base,'logs',fn)
                if not os.path.exists(path): raise ValueError('文件不存在')
                open(path,'w').close()
                resp={'ok':True,'msg':'已清空 '+fn,'file':fn}
            except Exception as e:
                resp={'ok':False,'msg':str(e)}
            out=_json.dumps(resp,ensure_ascii=False).encode()
            self.send_response(200); self.send_header('Content-Type','application/json; charset=utf-8')
            self.send_header('Content-Length',str(len(out))); self.end_headers(); self.wfile.write(out); return
        if u.path=='/api/logs/clear':
            try:
                c=sqlite3.connect(DB)
                c.executescript(f'''CREATE TABLE IF NOT EXISTS {LOG_T}(
                    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, level TEXT, worker TEXT, msg TEXT);''')
                n=c.execute(f"SELECT COUNT(*) FROM {LOG_T}").fetchone()[0]
                c.execute(f"DELETE FROM {LOG_T}"); c.commit(); c.close()
                resp={'ok':True,'deleted':n}
            except Exception as e:
                resp={'ok':False,'msg':str(e)}
            out=_json.dumps(resp,ensure_ascii=False).encode()
            self.send_response(200); self.send_header('Content-Type','application/json; charset=utf-8')
            self.send_header('Content-Length',str(len(out))); self.end_headers(); self.wfile.write(out); return
        if u.path=='/api/log':
            try:
                n=int(self.headers.get('Content-Length') or 0)
                body=_json.loads(self.rfile.read(n) or b'{}')
                rows=body if isinstance(body,list) else [body]
                c=sqlite3.connect(DB)
                c.executescript(f'''CREATE TABLE IF NOT EXISTS {LOG_T}(
                    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, level TEXT, worker TEXT, msg TEXT);''')
                for r in rows:
                    c.execute(f'INSERT INTO {LOG_T}(ts,level,worker,msg) VALUES(?,?,?,?)',
                              (r.get('ts') or time.strftime('%Y-%m-%d %H:%M:%S'),
                               r.get('level') or 'info', r.get('worker') or '', r.get('msg') or ''))
                c.commit(); c.close()
                resp={'ok':True,'n':len(rows)}
            except Exception as e:
                resp={'ok':False,'msg':str(e)}
            out=_json.dumps(resp,ensure_ascii=False).encode()
            self.send_response(200); self.send_header('Content-Type','application/json; charset=utf-8')
            self.send_header('Content-Length',str(len(out))); self.end_headers(); self.wfile.write(out); return
        if u.path=='/api/flee':
            try:
                n=int(self.headers.get('Content-Length') or 0)
                body=_json.loads(self.rfile.read(n) or b'{}')
                opp=body.get('opp_nick'); ts=body.get('ts') or time.strftime('%Y-%m-%d %H:%M:%S')
                if not opp: raise ValueError('opp_nick 必填')
                c=sqlite3.connect(DB)
                c.executescript(f"""CREATE TABLE IF NOT EXISTS {STAT_T}(
                    opp_nick TEXT PRIMARY KEY, total INT DEFAULT 0, flees INT DEFAULT 0, last_ts TEXT);""")
                c.execute(f"""INSERT INTO {STAT_T}(opp_nick,total,flees,last_ts) VALUES(?,1,1,?)
                             ON CONFLICT(opp_nick) DO UPDATE SET total=total+1, flees=flees+1, last_ts=excluded.last_ts""",(opp,ts))
                c.commit(); c.close()
                resp={'ok':True,'msg':f'已记逃跑 {opp}','ts':ts}
            except Exception as e:
                resp={'ok':False,'msg':f'记录失败: {e}'}
            out=_json.dumps(resp,ensure_ascii=False).encode()
            self.send_response(200 if resp['ok'] else 500)
            self.send_header('Content-Type','application/json; charset=utf-8')
            self.send_header('Content-Length',str(len(out)))
            self.end_headers(); self.wfile.write(out); return
        if u.path!='/api/ingest':
            self.send_response(404); self.end_headers(); return
        if sg:
            try:
                n=int(self.headers.get('Content-Length') or 0)
                body=_json.loads(self.rfile.read(n) or b'{}')
                ts=body.get('ts') or time.strftime('%Y-%m-%d %H:%M:%S')
                def _L(k):
                    v=body.get(k)
                    return _json.dumps(v) if v else None
                raw_names=[body.get('my_nick'),body.get('mate_nick'),body.get('opp1_nick'),body.get('opp2_nick')]
                if not raw_names[0] or not (raw_names[1] or raw_names[2] or raw_names[3]):
                    raise ValueError('my_nick 与至少一个队友/对手必填')
                keep=[not _siguo_reserved(x) for x in raw_names]
                names=[raw_names[i] if keep[i] else None for i in range(4)]
                def _v(k, ok):
                    return body.get(k) if ok else None
                c=sqlite3.connect(DB); ensure_siguo_tables(c)
                c.execute("""INSERT INTO siguo_matches(ts,my_nick,my_score,my_layout,mate_nick,mate_score,mate_layout,opp1_nick,opp1_score,opp1_layout,opp2_nick,opp2_score,opp2_layout,raw) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (ts,names[0],_v('my_score',keep[0]),(_L('my_layout') if keep[0] else None),
                     names[1],_v('mate_score',keep[1]),(_L('mate_layout') if keep[1] else None),
                     names[2],_v('opp1_score',keep[2]),(_L('opp1_layout') if keep[2] else None),
                     names[3],_v('opp2_score',keep[3]),(_L('opp2_layout') if keep[3] else None), body.get('raw')))
                for nk in names[1:]:
                    if nk:
                        c.execute("""INSERT INTO siguo_opp_stats(opp_nick,total,flees,last_ts) VALUES(?,1,0,?)
                                     ON CONFLICT(opp_nick) DO UPDATE SET total=total+1, last_ts=excluded.last_ts""",(nk,ts))
                for a,b in ((names[0],names[1]),(names[2],names[3])):
                    if a and b:
                        c.execute("INSERT INTO siguo_teams(ts,a_nick,b_nick) VALUES(?,?,?)",(ts,a,b))
                c.commit(); c.close()
                resp={'ok':True,'msg':'四国入库成功','ts':ts}
            except Exception as e:
                resp={'ok':False,'msg':f'入库失败: {e}'}
            out=_json.dumps(resp,ensure_ascii=False).encode()
            self.send_response(200 if resp['ok'] else 500)
            self.send_header('Content-Type','application/json; charset=utf-8')
            self.send_header('Content-Length',str(len(out)))
            self.end_headers(); self.wfile.write(out); return
        try:
            n=int(self.headers.get('Content-Length') or 0)
            body=_json.loads(self.rfile.read(n) or b'{}')
            my_nick=body.get('my_nick'); opp_nick=body.get('opp_nick')
            my_score=body.get('my_score'); opp_score=body.get('opp_score')
            my_layout=body.get('my_layout'); opp_layout=body.get('opp_layout')
            raw=body.get('raw'); ts=body.get('ts') or time.strftime('%Y-%m-%d %H:%M:%S')
            if not opp_nick or not opp_layout:
                raise ValueError('opp_nick / opp_layout 必填')
            c=sqlite3.connect(DB)
            c.executescript(f"""CREATE TABLE IF NOT EXISTS {STAT_T}(
                opp_nick TEXT PRIMARY KEY, total INT DEFAULT 0, flees INT DEFAULT 0, last_ts TEXT);
                CREATE TABLE IF NOT EXISTS {MATCH_T}(
                id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, my_nick TEXT, opp_nick TEXT,
                my_score INT, opp_score INT, my_layout TEXT, opp_layout TEXT, raw TEXT);""")
            c.execute(f"INSERT INTO {MATCH_T}(ts,my_nick,opp_nick,my_score,opp_score,my_layout,opp_layout,raw) VALUES(?,?,?,?,?,?,?,?)",
                      (ts,my_nick,opp_nick,my_score,opp_score,
                       _json.dumps(my_layout) if my_layout else None,
                       _json.dumps(opp_layout) if opp_layout else None, raw))
            c.execute(f"""INSERT INTO {STAT_T}(opp_nick,total,flees,last_ts) VALUES(?,1,0,?)
                         ON CONFLICT(opp_nick) DO UPDATE SET total=total+1, last_ts=excluded.last_ts""",(opp_nick,ts))
            c.commit(); c.close()
            resp={'ok':True,'msg':f'已入库 {my_nick} vs {opp_nick}','ts':ts}
        except Exception as e:
            resp={'ok':False,'msg':f'入库失败: {e}'}
        out=_json.dumps(resp,ensure_ascii=False).encode()
        self.send_response(200 if resp['ok'] else 500)
        self.send_header('Content-Type','application/json; charset=utf-8')
        self.send_header('Content-Length',str(len(out)))
        self.end_headers(); self.wfile.write(out)

    def do_GET(self):
        u0 = urlparse(self.path)
        if u0.path in ("/api/farm/status", "/api/farm/start", "/api/farm/stop"):
            try:
                if u0.path.endswith("status"): resp = farm_status()
                elif u0.path.endswith("start"): resp = farm_start(5)
                else: resp = farm_stop()
            except Exception as e:
                resp = {"ok": False, "msg": str(e)}
            body = json.dumps(resp, ensure_ascii=False).encode()
            return self._send(200, body)

        u=urllib.parse.urlparse(self.path); qs=urllib.parse.parse_qs(u.query)
        if u.path in ("/siguov2", "/siguo"):
            if (qs.get('name',[''])[0] or '').strip():
                return self._send(200, SIGUOV2_HTML.encode(), "text/html")
            if u.path == "/siguov2":
                return self._send(200, _siguov2_list_html().encode(), "text/html")
            return self._send(200, _siguo_list_html().encode(), "text/html")
        if u.path == "/siguov2/logs":
            return self._send(200, SIGUOV2_LOGS_HTML.encode(), "text/html")
        if u.path == "/api/siguov2/logs":
            try:
                n=int((qs.get('lines',['600'])[0] or 600))
                base=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
                p=os.path.join(base,'logs','siguov2.log')
                lines=[]
                if os.path.exists(p):
                    with open(p,encoding='utf-8',errors='ignore') as f:
                        lines=f.read().splitlines()
                return self._send(200, json.dumps({'total':len(lines),'lines':lines[-n:]}, ensure_ascii=False).encode())
            except Exception as e:
                return self._send(200, json.dumps({'total':0,'lines':[],'err':str(e)}).encode())
        if u.path == "/siguo/logs":
            return self._send(200, SIGUO_LOGS_HTML.encode(), "text/html")
        sg = (u.path == "/siguo") or u.path.startswith("/api/siguo")
        sglogs = sg
        if u.path == "/siguo":
            u = u._replace(path="/")
        elif u.path.startswith("/api/siguo"):
            u = u._replace(path=u.path.replace("/api/siguo", "/api", 1))
        if u.path=="/":
            nm=(qs.get('name',[''])[0] or '').strip()
            if sg:
                if not nm: return self._send(200,_siguo_list_html().encode(),"text/html")
                return self._send(200,_siguo_detail_html().encode(),"text/html")
            if not nm: return self._send(200,LIST.encode(),"text/html")
            return self._send(200,HTML.encode(),"text/html")
        if u.path=="/logs":
            return self._send(200, LOGS_HTML.encode(), "text/html")
        if u.path=="/api/logs":
            try:
                n=int((qs.get('lines',['300'])[0] or 300))
                w=(qs.get('worker',[''])[0] or '').strip()
                LT = SG_LOG_T if sg else 'run_logs'
                c=sqlite3.connect(DB)
                c.executescript(f"""CREATE TABLE IF NOT EXISTS {LT}(
                    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, level TEXT, worker TEXT, msg TEXT);""")
                if w:
                    rows=c.execute(f"SELECT ts,level,worker,msg FROM {LT} WHERE worker LIKE ? ORDER BY id DESC LIMIT ?",(f"%{w}%",n)).fetchall()
                else:
                    rows=c.execute(f"SELECT ts,level,worker,msg FROM {LT} ORDER BY id DESC LIMIT ?",(n,)).fetchall()
                workers=[x[0] for x in c.execute(f"SELECT DISTINCT worker FROM {LT} WHERE worker!='' ORDER BY id DESC LIMIT 30").fetchall()]
                total=c.execute(f"SELECT COUNT(*) FROM {LT}").fetchone()[0]
                c.close()
                lines=[f"{r[0]} [{r[1]}] {r[2]} {r[3]}" for r in reversed(rows)]
                return self._send(200,json.dumps({'total':total,'workers':workers,'lines':lines},ensure_ascii=False).encode(),"application/json")
            except Exception as e:
                return self._send(200,json.dumps({'total':0,'workers':[],'lines':[f'读取失败: {e}']},ensure_ascii=False).encode(),"application/json")
        if u.path=="/api/logs_file":
            import glob as _g
            f=(qs.get('file',[''])[0] or '').strip()
            n=int((qs.get('lines',['300'])[0] or 300))
            base=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            allf=sorted(_g.glob(os.path.join(base,'logs','*.log')), key=os.path.getmtime, reverse=True)
            if sg:
                allf=[x for x in allf if os.path.basename(x).startswith('siguo')]
                files=list(allf)
            else:
                farmf=[x for x in allf if x.endswith('_farm.log')]
                files=farmf+[x for x in allf if x not in farmf]          # ★ 提前定义
            if f and os.path.exists(os.path.join(base,'logs',f)):
                path=os.path.join(base,'logs',f)
            else:
                path=files[0] if files else None
            if not path or not os.path.exists(path):
                return self._send(200,b'{"file":null,"lines":[]}',"application/json")
            try:
                with open(path,'rb') as fh:
                    data=fh.read().decode('utf-8','ignore').split('\n')
                tail=data[-n:] if len(data)>n else data
                names=[os.path.basename(x) for x in files]
                return self._send(200,json.dumps({'file':os.path.basename(path),'files':names,'lines':tail},ensure_ascii=False).encode(),"application/json")
            except Exception as e:
                return self._send(200,json.dumps({'file':None,'lines':[f'读取失败: {e}']},ensure_ascii=False).encode(),"application/json")
        if u.path=="/api/daily":
            MT = SG_MATCH_T if sg else "matches"
            c=sqlite3.connect(DB)
            if sg:
                ensure_siguo_tables(c)
                base=c.execute("SELECT substr(ts,1,10) d, COUNT(*) FROM siguo_matches GROUP BY 1 ORDER BY 1 DESC LIMIT 30").fetchall()
                out=[]
                for d,n in base:
                    nicks=set()
                    for r in c.execute("SELECT my_nick,mate_nick,opp1_nick,opp2_nick FROM siguo_matches WHERE substr(ts,1,10)=?",(d,)).fetchall():
                        for x in r:
                            if x and not _siguo_reserved(x): nicks.add(x)
                    out.append({'date':d,'matches':n,'players':len(nicks)})
                c.close()
                return self._send(200,json.dumps(out,ensure_ascii=False).encode())
            rows=c.execute(f"""SELECT substr(ts,1,10) d, COUNT(*), COUNT(DISTINCT opp_nick)
                              FROM {MT} GROUP BY 1 ORDER BY 1 DESC LIMIT 30""").fetchall()
            c.close()
            return self._send(200,json.dumps([{'date':r[0],'matches':r[1],'players':r[2]} for r in rows],ensure_ascii=False).encode())
        if u.path=="/api/list":
            ST = SG_STAT_T if sg else "opp_stats"
            c=sqlite3.connect(DB)
            if sg:
                ensure_siguo_tables(c)
                q=" UNION ALL ".join(
                    [f"SELECT {col} nick, ts FROM siguo_matches WHERE {col} IS NOT NULL AND {col}!=''" for col in SG_NICK_COLS])
                rows=c.execute(f"""SELECT x.nick, COUNT(*), MAX(x.ts), COALESCE(s.total,0), COALESCE(s.flees,0)
                                  FROM ({q}) x LEFT JOIN {ST} s ON s.opp_nick=x.nick
                                  GROUP BY x.nick ORDER BY MAX(x.ts) DESC""").fetchall()
                rows=[r for r in rows if not _siguo_reserved(r[0])]
            else:
                c.executescript(f"""CREATE TABLE IF NOT EXISTS {ST}(
                    opp_nick TEXT PRIMARY KEY, total INT DEFAULT 0, flees INT DEFAULT 0, last_ts TEXT);""")
                rows=c.execute(f"""SELECT m.opp_nick, COUNT(*), MAX(m.ts), COALESCE(s.total,0), COALESCE(s.flees,0)
                                  FROM matches m LEFT JOIN {ST} s ON s.opp_nick=m.opp_nick
                                  GROUP BY m.opp_nick ORDER BY MAX(m.ts) DESC""").fetchall()
            c.close()
            return self._send(200,json.dumps([{'name':r[0],'n':r[1],'last':r[2],'total':r[3],'flees':r[4],
                'flee_rate': (round(r[4]*100.0/r[3],1) if r[3] else 0)} for r in rows],ensure_ascii=False).encode())
        if u.path=="/api":
            ST = SG_STAT_T if sg else "opp_stats"
            name=(qs.get('name',[''])[0] or '').strip()
            try: marks=json.loads(qs.get('marks',['[]'])[0])
            except Exception: marks=[]
            c=sqlite3.connect(DB)
            partners=[]
            partners3=[]
            if sg and _siguo_reserved(name):
                c.close()
                return self._send(200, json.dumps({'total':0,'filtered':0,'recent':[],'list':[],'prob':[],
                                                   'names':NAMES,'stat_total':0,'stat_flees':0,'stat_rate':0,'partners':[]},
                                                  ensure_ascii=False).encode())
            if sg:
                ensure_siguo_tables(c)
                pat=f"%{name}%"
                rows=[]
                for nk,ly in (("my_nick","my_layout"),("mate_nick","mate_layout"),
                              ("opp1_nick","opp1_layout"),("opp2_nick","opp2_layout")):
                    rows += c.execute(f"SELECT ts,{ly} FROM siguo_matches WHERE {nk} LIKE ? AND {ly} IS NOT NULL",(pat,)).fetchall()
                rows.sort(key=lambda r: r[0] or '', reverse=True)
                c.executescript(f"""CREATE TABLE IF NOT EXISTS {ST}(
                    opp_nick TEXT PRIMARY KEY, total INT DEFAULT 0, flees INT DEFAULT 0, last_ts TEXT);""")
                pr=c.execute("""SELECT partner, COUNT(*) n FROM (
                      SELECT b_nick partner FROM siguo_teams WHERE a_nick LIKE ?
                      UNION ALL
                      SELECT a_nick partner FROM siguo_teams WHERE b_nick LIKE ?
                    ) WHERE partner IS NOT NULL AND partner!='' GROUP BY partner ORDER BY n DESC""",(pat,pat)).fetchall()
                ptot=sum(n for _,n in pr) or 0
                partners=[{'id':p,'n':n,'rate':round(n*100.0/ptot,1)} for p,n in pr if ptot and n>5 and n*100.0/ptot>30]
                partners3=[{'id':p,'n':n} for p,n in pr[:3]]
            else:
                rows=c.execute(f"SELECT ts,opp_layout FROM matches WHERE opp_nick LIKE ? ORDER BY ts DESC",(f"%{name}%",)).fetchall()
            c.executescript(f"""CREATE TABLE IF NOT EXISTS {ST}(
                opp_nick TEXT PRIMARY KEY, total INT DEFAULT 0, flees INT DEFAULT 0, last_ts TEXT);""")
            st=c.execute(f"SELECT total,flees FROM {ST} WHERE opp_nick LIKE ?",(f"%{name}%",)).fetchone()
            c.close()
            stat_total = st[0] if st else 0
            stat_flees = st[1] if st else 0
            stat_rate  = round(stat_flees*100.0/stat_total,1) if stat_total else 0
            def _parse_lay(txt):
                """兼容三种存储格式：'[9,8..]' / '9,8..' / 双重编码的 '"[9,8..]"'"""
                t = (txt or "").strip()
                # 布局数据只有数字和逗号，去掉所有引号即可（兼容双重编码的脏数据）
                t = t.replace('"', '').replace("'", "").strip()
                if not t: return []
                if t.startswith("["):
                    return json.loads(t)
                return [int(x) for x in t.split(",") if x.strip()]
            lays=[(ts,_parse_lay(l)) for ts,l in rows]
            total=len(lays)
            def ok(l):
                for m in marks:
                    v=l[m['pos']]
                    if m['op']=='is' and v!=m['val']: return False
                    if m['op']=='not' and v==m['val']: return False
                return True
            filt=[x for x in lays if ok(x[1])]
            recent={'ts':filt[0][0],'layout':filt[0][1]} if filt else None
            cm={}
            for t,l in filt:
                k=json.dumps(l)
                e=cm.get(k)
                if e is None:
                    cm[k]={'ts':t,'layout':l,'count':1}
                else:
                    e['count']+=1
            common=max(cm.values(), key=lambda x:x['count']) if cm else None
            lst=[{'ts':t,'layout':l} for t,l in filt[:100]]
            prob=[]
            for i in range(30):
                cnt={}
                for _,l in filt: cnt[l[i]]=cnt.get(l[i],0)+1
                tot=sum(cnt.values()) or 1
                arr=sorted(cnt.items(),key=lambda x:-x[1])[:3]
                prob.append([[k,round(v*100/tot)] for k,v in arr])
            return self._send(200,json.dumps({'total':total,'filtered':len(filt),'recent':recent,'list':lst,'prob':prob,'names':NAMES,'stat_total':stat_total,'stat_flees':stat_flees,'stat_rate':stat_rate,'partners':partners,'partners3':partners3,'common':common},ensure_ascii=False).encode())
        self._send(404,b'{}')
    def log_message(self,*a): pass
if __name__=="__main__":
    HOST = os.environ.get("VIEW_HOST", _V.get("host","127.0.0.1"))
    PORT = int(os.environ.get("VIEW_PORT", str(_V.get("port",8787))))
    try:
        _c = sqlite3.connect(DB); ensure_siguo_tables(_c); _c.commit(); _c.close()
    except Exception as e:
        print("建四国表失败:", e)
    print(f"http://{HOST}:{PORT}  DB={DB}")
    try:
        threading.Thread(target=_siguo_log_cleanup_loop, daemon=True).start()
    except Exception:
        pass
    class _Srv(ThreadingHTTPServer):
        daemon_threads = True
        allow_reuse_address = True
    _Srv((HOST,PORT),H).serve_forever()
