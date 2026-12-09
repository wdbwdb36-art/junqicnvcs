#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
军棋 PC 端自动采集（游客模式）—— 纯协议实现，不依赖模拟器
==============================================================
完整流程：游客登录 → 进区 → 点开始 → 布阵 → 不做动作等超时判负
        → 收结算帧（含双方昵称/积分/布局）→ 入库

cmd 偏移表（实测自 captures/fullgame.log，同一会话 raw=0x2329）：
  上行 C>S:
    0x0000  登录首帧(24B)
    0x0007  进区(2B)
    0x000b  布阵(30B)
    0x0008  走子(2B)
    0x0005  离开(0B)
    0x000a  查询(0B)
  下行 S>C:
    0x0110  用户资料/对局广播(224B/60B)
    0x0120  对局结算(102B) ← 采集目标
    0x010e  对手信息(39B)
    0x0106  在线玩家列表(18B)
    0x010b  布阵确认(3B)
    0x0108  走子确认(3B)

用法：
  .venv/bin/python junqi_farm_pc.py --once          # 跑一局
  .venv/bin/python junqi_farm_pc.py --loop 10       # 连续 10 局
  .venv/bin/python junqi_farm_pc.py --db my.db      # 指定数据库
"""

import argparse, json, os, socket, sqlite3, struct, sys, time, zlib

SERVER = ("JUNQI_SERVER_HOST", 8500)
XOR_CMD, KEY_X2, HDR_XOR = 0xC7B1, 0x02, 0x2713

# ── 动作 cmd 偏移（相对 raw）
OFF_LOGIN, OFF_ENTER, OFF_START, OFF_LAYOUT, OFF_MOVE, OFF_LEAVE = 0x0000, 0x0007, 0x000a, 0x000b, 0x0008, 0x0005
OFF_PROFILE, OFF_RESULT, OFF_OPPINFO = 0x0110, 0x0120, 0x010e

# ── 帧编解码
def pack(cmd, data): return struct.pack("<I", len(data)+2) + struct.pack("<H", cmd & 0xFFFF) + data

def recv_exact(s, n):
    b = b""
    while len(b) < n:
        try:
            d = s.recv(n - len(b))
        except socket.timeout:
            return None
        except Exception:
            return None
        if not d: return None
        b += d
    return b

def recv_frame(s, timeout=8.0):
    s.settimeout(timeout)
    h = recv_exact(s, 4)
    if not h: return None
    total = struct.unpack("<I", h)[0]
    if total == 0: return (0, b"")
    body = recv_exact(s, total)
    if not body: return None
    return struct.unpack_from("<H", body, 0)[0], body[2:]

# ── 加密
def make_header(token):
    return struct.pack("<I", (zlib.adler32(token.encode()) & 0xFFFFFFFF) ^ HDR_XOR)

def xor_crypt(d, k): return bytes(b ^ k[i % 4] for i, b in enumerate(d))

# ── 解析结算帧
def parse_result(dec):
    """对局结算 102B：5B头 + 昵称1\\0 + 积分1(2) + 昵称2\\0 + 积分2(2) + 结果 + 布局"""
    try:
        i = 5
        out = []
        for _ in range(2):
            j = dec.find(b"\x00", i)
            if j < 0 or j - i > 20: return None
            nm = dec[i:j].decode("gbk", "ignore").strip()
            i = j + 1
            sc = dec[i] | (dec[i+1] << 8); i += 2
            out.append((nm, sc))
        rest = dec[i:]
        # 布局：30 字节值 1..12（或 +12 编码）
        lay = []
        for off in range(len(rest) - 30 + 1):
            seg = list(rest[off:off+30])
            if all(1 <= v <= 24 for v in seg) and sum(1 for v in seg if v > 0) == 25:
                lay.append([v - 12 if v > 12 else v for v in seg])
        return {"n1": out[0][0], "s1": out[0][1], "n2": out[1][0], "s2": out[1][1],
                "layouts": lay, "raw": dec.hex()}
    except Exception:
        return None

# ── 数据库
def init_db(path):
    c = sqlite3.connect(path)
    c.executescript("""
    CREATE TABLE IF NOT EXISTS matches(
      id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT,
      my_nick TEXT, opp_nick TEXT, my_score INT, opp_score INT,
      my_layout TEXT, opp_layout TEXT, raw TEXT);
    """)
    return c

# ── 一局
def wait_with_hb(s, seconds, verbose=False):
    """等待指定秒数，期间每 15 秒发一次心跳（4 字节零）"""
    t0 = time.time(); last_hb = 0
    while time.time() - t0 < seconds:
        if time.time() - t0 - last_hb >= 15:
            try: s.sendall(struct.pack("<I", 0))
            except Exception: return False
            last_hb = time.time() - t0
            if verbose: print(f"  ♥ 心跳 @{int(last_hb)}s")
        # 同时读掉服务器推的帧，避免缓冲区堆积
        try:
            s.settimeout(1.0)
            f = recv_frame(s, 1.0)
        except Exception:
            pass
    return True

def play_one(db_path, verbose=True):
    s = socket.create_connection(SERVER, timeout=10)
    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    # 1. 握手
    s.sendall(pack(0x0001, bytes([0x9E, 0x00, 0x01])))
    r = recv_frame(s, 5.0)
    if not r or r[0] != 0x0102:
        s.close(); return None
    payload = r[1]
    token = "".join(chr(x) for x in payload[5:37] if 32 <= x < 127)
    raw = ((payload[1] | (payload[2] << 8)) ^ XOR_CMD) & 0xFFFF
    key = payload[3:5] + bytes([(raw & 0xFF) ^ KEY_X2, (raw >> 8) & 0xFF])
    def send_act(off, data):
        s.sendall(pack((raw ^ off) & 0xFFFF, xor_crypt(data, key)))
    def read_until(offs, timeout=30):
        """读到指定 offset 的帧"""
        t0 = time.time()
        while time.time() - t0 < timeout:
            f = recv_frame(s, 3.0)
            if not f: continue
            c, d = f
            if c == 0 and not d: continue
            off = c ^ raw
            if off in offs:
                return off, xor_crypt(d, key)
        return None, None
    # 2. 登录首帧
    nick = os.environ.get("FARM_NICK", "玩家 88888")
    body = bytearray(make_header(token)) + b"\x00" + nick.encode("gbk")
    body += b"\x00" * (24 - len(body))
    send_act(OFF_LOGIN, bytes(body))
    off, prof = read_until({OFF_PROFILE, 0x0101}, 8)
    if verbose: print(f"[登录] {nick} profile={len(prof) if prof else 0}B")
    # 3. 进区
    send_act(OFF_ENTER, bytes([0x03, 0x00]))
    time.sleep(1.2)
    # 4. 点开始（空帧）——实测 off=0x000a
    time.sleep(0.5)
    send_act(OFF_START, b"")
    if verbose: print("[开始] 已进入匹配，等对手")
    # 5. 等对手：收到 0x0104（房间状态变化）或 0x0110（对局广播）后视为对手已到
    got_opp = False
    t0 = time.time()
    last_hb = 0
    while time.time() - t0 < int(os.environ.get("WAIT_OPP","300")):
        if time.time() - t0 - last_hb >= 15:
            try: s.sendall(struct.pack("<I", 0))
            except Exception: break
            last_hb = time.time() - t0
        f = recv_frame(s, 4.0)
        if not f: continue
        c, d = f
        if c == 0 and not d: continue
        off = c ^ raw
        if off in (0x0104, 0x0110, 0x010b, 0x0119):
            got_opp = True
            if verbose: print(f"[对手] 收到 off=0x{off:04x} len={len(d)}")
            break
    if not got_opp:
        if verbose: print("[对手] 120s 未匹配到")
        s.close(); return None
    # 6. 等"对局开始"信号（0x0105），收到后 1 秒即布阵；期间发心跳保活
    if verbose: print("[等待] 监听对局倒计时信号 0x0119（每 15s 心跳）")
    started = False
    t0 = time.time(); last_hb = 0
    while time.time() - t0 < 120:
        if time.time() - t0 - last_hb >= 15:
            try: s.sendall(struct.pack("<I", 0))
            except Exception: break
            last_hb = time.time() - t0
            if verbose: print(f"  ♥ 心跳 @{int(last_hb)}s")
        f = recv_frame(s, 2.0)
        if not f: continue
        c, d = f
        if c == 0 and not d: continue
        off = c ^ raw
        if off in (0x0119, 0x010a):   # 0x0119 = 对局倒计时开始
            started = True
            if verbose: print(f"[开始] 收到对局信号 off=0x{off:04x}，1 秒后布阵")
            break
    if not started and verbose:
        print("[开始] 120s 未收到对局信号，仍尝试布阵")
    time.sleep(1.0)
    # 7. 布阵（默认布局）
    DEFAULT = bytes([3,7,6,5,8, 10,0,9,0,1, 2,10,0,9,5, 4,0,6,0,7, 8,3,4,9,11, 11,12,11,8,7])
    send_act(OFF_LAYOUT, DEFAULT)
    if verbose: print("[布阵] 已提交，等 0x010b 确认")
    # 等布阵确认，未确认则重发（最多 3 次）
    for attempt in range(3):
        confirmed = False
        t0 = time.time()
        while time.time() - t0 < 8:
            f = recv_frame(s, 2.0)
            if not f: continue
            c, d = f
            if c == 0 and not d: continue
            off = c ^ raw
            if off == 0x010b:
                confirmed = True
                if verbose: print(f"[布阵] ✅ 确认 (第 {attempt+1} 次) dec={xor_crypt(d,key).hex(' ')}")
                break
            if off == OFF_RESULT:
                if verbose: print("[布阵] 直接收到结算")
                return parse_result(xor_crypt(d, key))
        if confirmed: break
        if verbose: print(f"[布阵] ⚠ 第 {attempt+1} 次无确认，重发")
        send_act(OFF_LAYOUT, DEFAULT)
    # 5. 不做动作，等结算（超时 3 次约 90s，或对手逃跑）
    off, res = read_until({OFF_RESULT}, 200)
    s.close()
    if not res:
        if verbose: print("[结算] 未收到")
        return None
    d = parse_result(res)
    if verbose:
        print(f"[结算] {d['n1'] if d else '?'} vs {d['n2'] if d else '?'} 布局段={len(d['layouts']) if d else 0}")
    if d:
        # 过滤自己人：昵称数字前三位为 888 的不入库
        def _is_ours(nm):
            import re as _re
            m=_re.search(r"(\d{5})", nm or "")
            return bool(m) and m.group(1).startswith("888")
        if _is_ours(d.get("n1","")) or _is_ours(d.get("n2","")):
            if verbose: print(f"[跳过] 对手是自家脚本 ({d.get('n1')} vs {d.get('n2')})")
            return d
        c = init_db(db_path)
        my, opp = (d["n2"], d["n1"]) if nick in d["n2"] else (d["n1"], d["n2"])
        lays = d["layouts"]
        c.execute("INSERT INTO matches(ts,my_nick,opp_nick,my_score,opp_score,my_layout,opp_layout,raw) VALUES(?,?,?,?,?,?,?,?)",
                  (time.strftime("%Y-%m-%d %H:%M:%S"), nick, opp,
                   d["s1"] if nick in d["n1"] else d["s2"],
                   d["s2"] if nick in d["n1"] else d["s1"],
                   json.dumps(lays[0]) if len(lays) > 0 else None,
                   json.dumps(lays[1]) if len(lays) > 1 else None,
                   d["raw"]))
        c.commit(); c.close()
    return d

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--loop", type=int, default=0)
    ap.add_argument("--db", default="farm.db")
    a = ap.parse_args()
    if a.loop:
        for i in range(a.loop):
            print(f"=== 第 {i+1}/{a.loop} 局")
            try: play_one(a.db)
            except Exception as e: print(f"  异常: {e}")
            time.sleep(3)
    else:
        play_one(a.db)
