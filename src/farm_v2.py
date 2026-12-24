#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""军棋 PC 采集 v2：固定等待 + 高频重发布阵 + 全程心跳"""
import json, os, socket, sqlite3, struct, sys, threading, time, zlib

from jq_config import CFG
_D = CFG.get("dual", {})
_P = CFG.get("proxy", {})
SERVER = (_D.get("host", "YOUR_SERVER_HOST"), int(_D.get("port", 8500)))
FARM_API = os.environ.get("FARM_API", _D.get("ingest_url", "http://127.0.0.1:8787/api/ingest"))

# ---------------- 日志：同时 print 和写数据库 ----------------
import threading as _th, queue as _q
_LOG_Q = _q.Queue()
_CUR_W = [""]
_TLS = threading.local()
_LOG_API = os.environ.get("LOG_API", _D.get("log_url", "http://127.0.0.1:8787/api/log"))

def _log_worker():
    import urllib.request, json as _j
    buf=[]
    while True:
        try:
            item=_LOG_Q.get(timeout=1.0)
            if item is None: continue
            buf.append(item)
            if len(buf)>=20:
                _flush(buf); buf=[]
        except _q.Empty:
            if buf: _flush(buf); buf=[]

def _flush(buf):
    import urllib.request, json as _j
    try:
        req=urllib.request.Request(_LOG_API, data=_j.dumps(buf).encode(),
                                   headers={"Content-Type":"application/json"})
        urllib.request.urlopen(req, timeout=3).read()
    except Exception:
        pass

_th.Thread(target=_log_worker, daemon=True).start()

def plog(msg, worker=None, level="info", **kw):
    print(msg, **kw)
    try:
        m=str(msg)
        w = worker if worker is not None else _CUR_W[0]
        _LOG_Q.put({"ts":time.strftime("%Y-%m-%d %H:%M:%S"),"level":level,"worker":w,"msg":m})
    except Exception:
        pass

XOR_CMD, KEY_X2, HDR_XOR = 0xC7B1, 0x02, 0x2713
OFF_LOGIN, OFF_ENTER, OFF_START, OFF_LAYOUT, OFF_RESULT, OFF_LEAVE = 0x0000, 0x0007, 0x000a, 0x000b, 0x0120, 0x0005
OFF_REFRESH = 0x0004   # 刷新/准备（进区后、开始后各发一次）
# 固定走子序列（坐标 = row*5+col，0-based）
MOVE_STEPS = [
    (12, 11), (11, 12), (12, 11),
    (11, 12), (12, 11), (11, 12),
]   # 红方实测有效；蓝方转换规则待定（+30 未验证）   # 实测：#11(炸弹) → #12(空) 向右；蓝方发送时 +30 => 41→42   # 实测 6/6 全成功：#11(炸弹) ↔ #12(行营) 水平往返
MOVE_WAIT = float(os.environ.get("MOVE_WAIT","2.0"))
OFF_MOVE = 0x0008
OFF_SURRENDER = 0x000f   # 认输（len=0，实测确认）
LAYOUT = bytes([9,8,9,8,9, 10,0,3,0,1, 2,10,0,7,5, 4,0,6,0,7, 6,3,4,5,11, 11,12,11,8,7])   # 采集手签名：第一排 工兵-排长-工兵-排长-工兵

class Disconnected(Exception):
    """连接断开（可重连）"""

def pack(c, d): return struct.pack("<I", len(d)+2) + struct.pack("<H", c & 0xFFFF) + d
def rx(s, n):
    b=b""
    while len(b)<n:
        try: d=s.recv(n-len(b))
        except Exception: return None
        if not d: return None
        b+=d
    return b
def rf(s, to=2.0):
    s.settimeout(to)
    h=rx(s,4)
    if not h: return None
    t=struct.unpack("<I",h)[0]
    if t==0: return (0,b"")
    b=rx(s,t)
    if not b: return None
    return struct.unpack_from("<H",b,0)[0], b[2:]
def xc(d,k): return bytes(b^k[i%4] for i,b in enumerate(d))
def mh(tok): return struct.pack("<I",(zlib.adler32(tok.encode())&0xFFFFFFFF)^HDR_XOR)

def parse_result(dec):
    try:
        i=5; out=[]
        for _ in range(2):
            j=dec.find(b"\x00",i)
            if j<0 or j-i>20: return None
            nm=dec[i:j].decode("gbk","ignore").strip(); i=j+1
            sc=dec[i]|(dec[i+1]<<8); i+=2; out.append((nm,sc))
        rest=dec[i:]
        # 结算帧里布局固定 30 字节，且是「底线→前线」顺序；从 rest 头开始取
        # rest[0..7] 是结果/步数等 8 字节，布局从 rest[8] 开始
        lays=[]
        if len(rest)>=8+60:
            for k in range(2):
                seg=list(rest[8+k*30 : 8+(k+1)*30])
                dec_seg=[v-12 if v>12 else v for v in seg]
                # n1（布局1）在结算里是「底线→前线」，需倒序；n2 是「前线→底线」，保持
                lays.append(list(reversed(dec_seg)) if k==0 else dec_seg)
        return {"n1":out[0][0],"s1":out[0][1],"n2":out[1][0],"s2":out[1][1],"layouts":lays,"raw":dec.hex()}
    except Exception: return None

def is_ours(nm):
    import re
    m=re.search(r"(\d{5})", nm or "")
    return bool(m) and m.group(1).startswith("999")

def _connect_server(host, port):
    """可选 SOCKS5 代理：FARM_PROXY_HOST/PORT/USER/PASS；未设置则直连"""
    ph = os.environ.get("FARM_PROXY_HOST", _P.get("host", "")).strip()
    if not ph:
        return socket.create_connection((host, port), timeout=10)
    pe = os.environ.get("FARM_PROXY_PORTS", ",".join(str(x) for x in _P.get("dual_ports", []))).strip()
    if pe:
        plist = [x.strip() for x in pe.split(",") if x.strip()]
        idx = getattr(_TLS, "worker", 0)
        pp = int(plist[idx % len(plist)])
    else:
        pp = int(os.environ.get("FARM_PROXY_PORT", "1080") or 1080)
    pu = os.environ.get("FARM_PROXY_USER", "")
    if not pu:
        pu = "%s%s_s_%s_ttl_%s" % (_P.get("account", ""), _P.get("country", "_c_US"),
                                   _P.get("dual_session_prefix", "sfd"), _P.get("ttl", "30m"))
    pw = os.environ.get("FARM_PROXY_PASS", _P.get("password", ""))
    s = socket.create_connection((ph, pp), timeout=15)
    s.settimeout(15)
    s.sendall(b"\x05\x01\x02")
    g = s.recv(2)
    if len(g) < 2 or g[0] != 5:
        raise ConnectionError("socks greeting %r" % g)
    if g[1] == 2:
        u = pu.encode(); p = pw.encode()
        s.sendall(b"\x01" + bytes([len(u)]) + u + bytes([len(p)]) + p)
        ar = s.recv(2)
        if ar != b"\x01\x00":
            raise ConnectionError("socks auth %r" % ar)
    s.sendall(b"\x05\x01\x00\x01" + socket.inet_aton(host) + struct.pack(">H", port))
    r = s.recv(10)
    if len(r) < 2 or r[1] != 0:
        raise ConnectionError("socks connect %r" % r)
    return s

def play(nick, db="farm.db", wait_match=120, pre_layout=8, verbose=True):
    _CUR_W[0] = nick
    s=_connect_server(*SERVER); s.settimeout(10); s.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
    s.sendall(pack(0x0001, bytes([0x9E,0x00,0x01])))
    r=rf(s,5.0)
    if not r or r[0]!=0x0102: s.close(); return None
    pl=r[1]; tok="".join(chr(x) for x in pl[5:37] if 32<=x<127)
    raw=((pl[1]|(pl[2]<<8))^XOR_CMD)&0xFFFF
    key=pl[3:5]+bytes([(raw&0xFF)^KEY_X2,(raw>>8)&0xFF])
    hb=lambda: s.sendall(struct.pack("<I",0))
    def send(off,data,hb_first=False):
        try:
            s.sendall(pack((raw^off)&0xFFFF, xc(data,key)))
            return True
        except (BrokenPipeError, ConnectionResetError, OSError) as e:
            plog(f"[{nick}] 🔌 断线 send: {type(e).__name__}", flush=True)
            raise Disconnected(str(e))
        except Exception:
            return False
    # 登录
    body=bytearray(mh(tok))+b"\x00"+nick.encode("gbk"); body+=b"\x00"*(24-len(body))
    if not send(OFF_LOGIN, bytes(body)): s.close(); return None
    t0=time.time(); last=0; got=False; login_ok=False; profile_ok=False
    while time.time()-t0<8:
        if time.time()-t0-last>=10:
            try: hb()
            except Exception: break
            last=time.time()-t0
        f=rf(s,1.5)
        if not f: continue
        c,d=f
        off2 = c ^ raw
        dec2 = xc(d, key)
        if off2 == 0x0114 and len(dec2)>=1 and dec2[0]==0x01:
            login_ok = True
            if verbose: plog(f"[{nick}]   0x0114=01 登录凭据通过", flush=True)
        if off2 == 0x0110 and b"user" in dec2:
            profile_ok = True
            if verbose: plog(f"[{nick}]   0x0110 用户资料 {len(dec2)}B", flush=True)
            got = True
            break
    if verbose:
        plog(f"[{nick}] 登录 {'✅成功' if got else '❌失败/超时'} (0x0114={'有' if login_ok else '无'}, 0x0110资料={'有' if profile_ok else '无'})", flush=True)
    # 进区+开始
    send(OFF_ENTER, bytes([0x03,0x00])); time.sleep(0.8)
    send(OFF_START, b"")
    if verbose: plog(f"[{nick}] 进区+开始，等匹配")
    # 等匹配（心跳保活）
    t0=time.time(); last=0; matched=False; opp_is_ours=False; room_players=[]
    while time.time()-t0<wait_match:
        if time.time()-t0-last>=10:
            try: hb()
            except Exception: break
            last=time.time()-t0
        f=rf(s,2.0)
        if not f: continue
        c,d=f
        if c==0 and not d: continue
        off=c^raw
        dec0=xc(d,key)
        if off==0x0106 and len(dec0)>=8:
            try:
                _nm=dec0.split(b"\x00")[0].decode("gbk","ignore")
                if verbose: plog(f"[{nick}]   房间玩家: {_nm}", flush=True)
            except Exception: pass
        if off==0x0106 and len(dec0)>=8:
            try:
                _nm=dec0.split(b"\x00")[0].decode("gbk","ignore")
                if _nm not in room_players: room_players.append(_nm)
            except Exception: pass
        _tgt = os.environ.get("TEST_ACCOUNT","").strip()
        if _tgt and any(_tgt in x for x in room_players):
            matched = True
            if verbose: plog(f"[{nick}] ✅ 房间出现目标 {_tgt}，视为匹配成功", flush=True)
            break
        if off in (0x0104,0x0110,0x010b,0x0119):
            matched=True
            dec=dec0
            if b"999" in dec: opp_is_ours=True
            break
    if verbose: plog(f"[{nick}] {'匹配到对手' if matched else f'{wait_match}s 未匹配'}")

    # ── 测试模式：只有匹配到 TEST_ACCOUNT 才布阵，否则换桌 ──
    _test_acct = os.environ.get("TEST_ACCOUNT","").strip()
    if _test_acct:
        if verbose: plog(f"[{nick}] 测试模式：房间={room_players} 目标={_test_acct}", flush=True)
        if not any(_test_acct in x for x in room_players):
            if verbose: plog(f"[{nick}] 未匹配到 {_test_acct}，换桌", flush=True)
            try:
                send(0x0005, b""); time.sleep(1.2)
                send(OFF_ENTER, bytes([0x03,0x00])); time.sleep(0.8)
                send(OFF_START, b"")
            except Exception: pass
            s.close(); return None
        else:
            if verbose: plog(f"[{nick}] ✅ 匹配到 {_test_acct}，准备布阵", flush=True)

    if not matched: s.close(); return None

    # 检测对手是否为自家脚本：若匹配到自家采集员，编号小的换桌
    import re as _re2
    _me = int((_re2.search(r"(\d+)", nick) or [None,"0"])[1] or 0)
    _others = []
    for _p in room_players:
        if _p == nick: continue
        _m = _re2.search(r"(\d+)", _p)
        if _m and _m.group(1).startswith("999"):
            _others.append(int(_m.group(1)))
    if _others:
        _min_other = min(_others)
        if _me < _min_other:
            if verbose: plog(f"[{nick}] 匹配到自家 {_min_other}，我编号更小({_me})，换桌", flush=True)
            try:
                send(0x0005, b""); time.sleep(1.2)
                send(OFF_ENTER, bytes([0x03,0x00])); time.sleep(0.8)
                send(OFF_START, b"")
            except Exception: pass
            s.close(); return None
        else:
            if verbose: plog(f"[{nick}] 匹配到自家 {_min_other}，对方编号更小，我留下", flush=True)
    # 布阵前等 0x010a（对手已进房/对局就绪），最多 60s；超时也照布阵
    if verbose: plog(f"[{nick}] 布阵前等「游戏开始」0x0105（最多 60s）", flush=True)
    t0=time.time(); last=0; saw_start=False; saw_game=False; team=0xFF
    while time.time()-t0<60:
        if time.time()-t0-last>=10:
            try: hb()
            except Exception: break
            last=time.time()-t0
        f=rf(s,1.0)
        if not f: continue
        c,d=f
        if c==0 and not d: continue
        off=c^raw
        if off==0x0105:
            saw_game=True
            _dec = xc(d, key)
            team = _dec[0] if len(_dec)>0 else 0xFF   # 解密后首字节 01=红 00=蓝
            if verbose: plog(f"[{nick}] ✅ 游戏开始 0x0105（{time.time()-t0:.1f}s），等 2s 再布阵", flush=True)
            time.sleep(float(os.environ.get("LAYOUT_DELAY","2")))
            break
        if off==0x010a:
            saw_start=True
        if off==OFF_RESULT:
            s.close(); return None
    if not saw_game and verbose: plog(f"[{nick}] ⚠ 未收到 0x0105，仍布阵", flush=True)
    # 布阵不分先后手：收到 0x0105（游戏开始）后立即布阵
    is_blue = (team == 0x00)  # 0x0105 首字节 00=蓝方(后手)，走子前须等红方
    if verbose: plog(f"[{nick}] 进入布局状态，立即布阵", flush=True)
    # 布阵：无确认每 2 秒重发
    ok=False
    for a in range(8):
        if verbose: plog(f"[{nick}] 发送布阵 #{a+1} cmd=0x{(raw^OFF_LAYOUT)&0xFFFF:04x}", flush=True)
        lay = LAYOUT if team==0x01 else bytes((v+12 if v>0 else 0) for v in LAYOUT)
        if verbose: plog(f"[{nick}] 布阵编码 team=0x{team:02x} {'红(原值)' if team==0x01 else '蓝(+12)'} 首5={list(lay[:5])}", flush=True)
        if not send(OFF_LAYOUT, lay):
            if verbose: plog(f"[{nick}] 发送失败(连接断)", flush=True)
            break
        t1=time.time()
        while time.time()-t1<4.0:
            f=rf(s,1.0)
            if not f: continue
            c,d=f
            if c==0 and not d: continue
            off=c^raw
            if verbose: plog(f"[{nick}]   收到 off=0x{off:04x} len={len(d)}", flush=True)
            if off==0x010b:
                ok=True
                if verbose: plog(f"[{nick}] 布阵✅ 第{a+1}次")
                break
            if off==OFF_RESULT:
                if verbose: plog(f"[{nick}] 布阵后直接结算")
                res=xc(d,key); s.close()
                _save(nick,res,db,verbose); return res
        if ok: break
        for _ in range(3):
            try: hb()
            except Exception: break
            time.sleep(1.7)
    if not ok:
        if verbose: plog(f"[{nick}] 布阵 8 次无确认，换桌重试", flush=True)
        try:
            send(0x0005, b""); time.sleep(1.5)
            send(OFF_ENTER, bytes([0x03,0x00])); time.sleep(1.0)
            send(OFF_START, b"")
            t0=time.time(); last=0
            while time.time()-t0<60:
                if time.time()-t0-last>=10:
                    try: hb()
                    except Exception: break
                    last=time.time()-t0
                f=rf(s,2.0)
                if not f: continue
                c,d=f
                if c==0 and not d: continue
                if (c^raw) in (0x0104,0x010b,0x0119): break
            if verbose: plog(f"[{nick}] 换桌后重新布阵", flush=True)
            t0=time.time(); last=0
            while time.time()-t0<15:
                if time.time()-t0-last>=10:
                    try: hb()
                    except Exception: break
                    last=time.time()-t0
                try: rf(s,1.0)
                except Exception: pass
            for a2 in range(6):
                if not send(OFF_LAYOUT, LAYOUT): break
                t1=time.time()
                while time.time()-t1<5.0:
                    f=rf(s,1.0)
                    if not f: continue
                    c,d=f
                    if c==0 and not d: continue
                    if (c^raw)==0x010b:
                        ok=True
                        if verbose: plog(f"[{nick}] 换桌后布阵✅ 第{a2+1}次", flush=True)
                        break
                if ok: break
                try: hb()
                except Exception: break
        except Exception as e:
            if verbose: plog(f"[{nick}] 换桌异常 {e}", flush=True)
        if not ok:
            if verbose: plog(f"[{nick}] 换桌后仍失败，放弃本局", flush=True)
            s.close(); return None
    # 走子：固定 6 步，每步等对方；任何阶段收到结算都立即处理
    if verbose: plog(f"[{nick}] 开始走子（{len(MOVE_STEPS)} 步，回合制）", flush=True)
    early_res = None
    def _wait(cond, timeout):
        """循环读帧直到 cond(cmd_off, dec) 为真；返回 (ok, payload)"""
        t0=time.time(); last_hb=0
        while time.time()-t0 < timeout:
            if time.time()-t0-last_hb >= 10:
                try: hb()
                except Exception: return (False, None)
                last_hb=time.time()-t0
            f=rf(s,1.5)
            if not f: continue
            c,d=f
            if c==0 and not d: continue
            off=c^raw
            dec=xc(d,key)
            if off==OFF_RESULT:
                return ('settle', dec)
            if cond(off, dec):
                return (True, dec)
        return (False, None)
    if verbose: plog(f"[{nick}] 布阵完成，开始走子", flush=True)
    done_steps = 0
    for k,(a,b) in enumerate(MOVE_STEPS, 1):
        if early_res: break
        # 蓝方额外：先等对方走（后手）
        if is_blue and k==1:
            if verbose: plog(f"[{nick}] 🔵 后手，先等对方首走", flush=True)
            rr,pl = _wait(lambda o,d: o==0x0108, 45)
            if rr=='settle': early_res=pl; break
            if rr: plog(f"[{nick}]   对方首走 {pl[0]}→{pl[1]}", flush=True)
        # 蓝方走子坐标需 180° 转换（绝对坐标棋盘）
        ma, mb = (b+30, a+30) if is_blue else (a, b)   # 蓝方：抓包实测 41→42（交换后+30）
        if verbose and is_blue: plog(f"[{nick}]   坐标转换 {a}→{b}  =>  {ma}→{mb}", flush=True)
        # 1) 发走子
        if not send(OFF_MOVE, bytes([ma,mb])):
            if verbose: plog(f"[{nick}] 走子{k} 发送失败", flush=True); break
        if verbose: plog(f"[{nick}]   走子{k}: {a}→{b} 已发", flush=True)
        # 2) 等自己的确认（0x0108 且 from,to 与我方一致）
        r,pl = _wait(lambda o,d: o==0x0108 and len(d)>=2 and d[0]==ma and d[1]==mb, 15)
        if r=='settle':
            early_res=pl; plog(f"[{nick}] 走子中收到结算", flush=True); break
        if not r:
            if is_blue:
                if verbose: plog(f"[{nick}]   走子{k} 无确认，等对方走后重试", flush=True)
                rr2,pl2 = _wait(lambda o,d: o==0x0108, 30)
                if rr2=='settle': early_res=pl2; break
                if send(OFF_MOVE, bytes([a,b])):
                    r,pl = _wait(lambda o,d: o==0x0108 and len(d)>=2 and d[0]==a and d[1]==b, 10)
                    if r=='settle': early_res=pl; break
                    if r: plog(f"[{nick}]   走子{k} ✅重试成功", flush=True)
                    else: plog(f"[{nick}] 走子{k} 重试仍失败", flush=True); break
                else: break
            else:
                if verbose: plog(f"[{nick}] 走子{k} 无确认，等对方走后重试", flush=True)
                rr2,pl2 = _wait(lambda o,d: o==0x0108, 30)
                if rr2=='settle': early_res=pl2; break
                if send(OFF_MOVE, bytes([ma,mb])):
                    r,pl = _wait(lambda o,d: o==0x0108 and len(d)>=2 and d[0]==ma and d[1]==mb, 12)
                    if r=='settle': early_res=pl; break
                    if r: plog(f"[{nick}]   走子{k} ✅重试成功", flush=True)
                    else:
                        plog(f"[{nick}] 走子{k} 重试仍失败", flush=True); break
                else: break
        done_steps = k
        if verbose: plog(f"[{nick}]   走子{k} ✅确认，等对手", flush=True)
        # 3) 等对手走子（0x0108 且 from,to 与我方不同）
        r,pl = _wait(lambda o,d: o==0x0108 and len(d)>=2 and not (d[0]==ma and d[1]==mb), 60)
        if r=='settle':
            early_res=pl; plog(f"[{nick}] 对手走子前收到结算", flush=True); break
        if r:
            if verbose: plog(f"[{nick}]   对手走子 {pl[0]}→{pl[1]}", flush=True)
        else:
            if verbose: plog(f"[{nick}]   等对手超时，继续下一步", flush=True)
    # 如果走子途中已收到结算，直接用
    if early_res:
        s.close(); _save(nick, early_res, db, verbose); return early_res
    # 只有 6 步都走完才认输；中途失败则换桌重来
    if done_steps < len(MOVE_STEPS):
        if verbose: plog(f"[{nick}] 只走了 {done_steps}/{len(MOVE_STEPS)} 步，不发认输，换桌", flush=True)
        try:
            send(0x0005, b""); time.sleep(1.0)
        except Exception: pass
        s.close(); return None
    if verbose: plog(f"[{nick}] 走子完成（{done_steps} 步），发认输")
    send(OFF_SURRENDER, b"")
    # 等结算（心跳）
    if verbose: plog(f"[{nick}] 等结算（心跳保活 200s）")
    t0=time.time(); last=0; res=None
    while time.time()-t0<200:
        if time.time()-t0-last>=10:
            try: hb()
            except Exception:
                if verbose: plog(f"[{nick}] 连接断开")
                break
            last=time.time()-t0
            if verbose: plog(f"[{nick}]   ♥{int(last)}s")
        f=rf(s,2.0)
        if not f: continue
        c,d=f
        if c==0 and not d: continue
        if (c^raw)==OFF_RESULT:
            res=xc(d,key)
            if verbose:
                plog(f"[{nick}] 结算✅ {len(res)}B", flush=True)
                try:
                    _d = parse_result(res)
                    if _d:
                        plog(f"[{nick}]   n1={_d['n1']} s1={_d['s1']}  n2={_d['n2']} s2={_d['s2']}  布局段={len(_d['layouts'])}", flush=True)
                        for _i,_L in enumerate(_d['layouts']):
                            plog(f"[{nick}]   布局{_i+1}: {_L}", flush=True)
                    else:
                        plog(f"[{nick}]   解析失败 raw={res.hex()}", flush=True)
                except Exception as _e:
                    plog(f"[{nick}]   解析异常 {_e}", flush=True)
            break
    s.close()
    if res: _save(nick,res,db,verbose)
    return res

def _save(nick,res,db,verbose):
    d=parse_result(res)
    if not d:
        if verbose: plog("[入库] 解析失败"); return
    # 用数字判断"我是哪一个"
    import re as _re
    me_num = (_re.search(r"(\d{4,6})", nick) or [None, ""])[1]
    n1_num = (_re.search(r"(\d{4,6})", d["n1"] or "") or [None, ""])[1]
    mine   = (me_num == n1_num)
    myn = d["n1"] if mine else d["n2"]
    oppn = d["n2"] if mine else d["n1"]
    if verbose: plog(f"[判定] 我方={myn} 对手={oppn} (me={me_num} n1={n1_num})")
    # 规则1: 两个都是 888 → 都是自家
    if is_ours(d["n1"]) and is_ours(d["n2"]):
        if verbose: plog(f"[跳过] 双方都是自家脚本"); return
    # 规则2: 对手是 888 → 跳过
    if is_ours(oppn):
        if verbose: plog(f"[跳过] 对手是自家脚本 {oppn}"); return
    # 规则3: 只检查「对手」的布局；== 采集手签名布局 → 自家，不落库
    SIGN = list(LAYOUT)
    opp_lay = None
    if len(d["layouts"]) >= 2:
        opp_lay = d["layouts"][1] if mine else d["layouts"][0]   # 布局1=n1, 布局2=n2
    if opp_lay is not None and list(opp_lay) == SIGN:
        if verbose: plog(f"[跳过] 对手使用了采集手签名布局"); return
    opp = oppn
    lays=d["layouts"]
    payload = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "my_nick": nick,
        "opp_nick": opp,
        "my_score": d["s1"] if mine else d["s2"],
        "opp_score": d["s2"] if mine else d["s1"],
        "my_layout":  json.dumps(lays[1] if not mine else lays[0]) if len(lays)>1 else None,
        "opp_layout": json.dumps(lays[0] if not mine else lays[1]) if len(lays)>1 else None,
        "raw": d["raw"],
    }
    # 只推本地（同步到本地 jq_view 的 /api/ingest）
    import urllib.request as _ur
    def _push(url, tag):
        try:
            req = _ur.Request(url, data=json.dumps(payload).encode(),
                              headers={"Content-Type":"application/json"})
            with _ur.urlopen(req, timeout=8) as resp:
                _ = resp.read()
            if verbose: plog(f"[入库·{tag}] {nick} vs {opp}")
            return True
        except Exception as e:
            plog(f"[入库·{tag}失败] {type(e).__name__}")
            return False

    ok_local = _push(FARM_API, "本地")
    if not ok_local:
        c=sqlite3.connect(db)
        c.executescript("""CREATE TABLE IF NOT EXISTS matches(id INTEGER PRIMARY KEY AUTOINCREMENT,ts TEXT,
            my_nick TEXT,opp_nick TEXT,my_score INT,opp_score INT,my_layout TEXT,opp_layout TEXT,raw TEXT);""")
        c.execute("INSERT INTO matches(ts,my_nick,opp_nick,my_score,opp_score,my_layout,opp_layout,raw) VALUES(?,?,?,?,?,?,?,?)",
                  (payload["ts"], payload["my_nick"], payload["opp_nick"],
                   payload["my_score"], payload["opp_score"],
                   payload["my_layout"], payload["opp_layout"], payload["raw"]))
        c.commit(); c.close()

if __name__=="__main__":
    import argparse
    ap=argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=1)
    ap.add_argument("--nick", default=None)
    ap.add_argument("--db", default=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),"data","farm.db"))
    ap.add_argument("--pre", type=float, default=float(_D.get("pre", 15)))
    ap.add_argument("--rounds", type=int, default=1, help="每个采集员跑几局")
    ap.add_argument("--serial", action="store_true", help="串行执行（不并发）")
    a=ap.parse_args()
    if a.n==1:
        play(a.nick or os.environ.get("FARM_NICK","玩家 99901"), a.db, pre_layout=a.pre)
    else:
        res=[]; lk=threading.Lock()
        def w(i):
            _TLS.worker = i
            nm="玩家 %05d"%(99901+i)
            ok_cnt=0
            for rd in range(a.rounds):
                r=None
                for attempt in range(3):        # ★ timeout 重试最多 3 次
                    try:
                        r=play(nm, a.db, pre_layout=a.pre)
                        if r: ok_cnt+=1
                        plog(f"[{nm}] 第 {rd+1}/{a.rounds} 局 {'✅' if r else '✗'}", flush=True)
                        break
                    except Exception as e:
                        is_to = ('timed out' in str(e).lower()) or ('timeout' in str(e).lower())
                        if is_to and attempt < 2:
                            plog(f"[{nm}] 第 {rd+1} 局 timeout，重试 {attempt+2}/3", flush=True)
                            time.sleep(15)
                            continue
                        plog(f"[{nm}] 第 {rd+1} 局异常 {e}", flush=True)
                        break
                time.sleep(2)
            with lk: res.append((nm,f"{ok_cnt}/{a.rounds}"))
        if a.serial:
            for i in range(a.n):
                plog(f"⏳ 串行 {i+1}/{a.n} 玩家 {99901+i}", flush=True)
                w(i)
                time.sleep(float(os.environ.get("STAGGER", str(_D.get("stagger",20)))))
        else:
            ts=[]
            for i in range(a.n):
                t=threading.Thread(target=w,args=(i,),daemon=True); t.start(); ts.append(t)
                plog(f"⏳ 释放 玩家 {99901+i}", flush=True); time.sleep(float(os.environ.get("STAGGER", str(_D.get("stagger",10)))))
            for t in ts: t.join()
        plog("=== 汇总", res)
