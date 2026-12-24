#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""四国军棋挂机采集器

流程（依据 2026-12-16 实测协议，见 PROTOCOL-SIGUO.md / 四国军棋协议登录难点.md）：

  连 YOUR_SIGUO_HOST:8635
   → C>S 0x0001 hello (明文 9e 00 01)
   → S>C 0x0102 握手 → seed16 / k16 / token
   → keystream: X=(seed16|k16<<16)^0xE135B3D9, S8=[y0,x3,x1,y2,x2,y1,y3,x0] (y=X*3)
   → 登录头 sign(token) → 0x1002 账号登录
   → 收 0x0106 登录完成
   → C>S 0x0006 出征 (01 01 + 30 字节布局)
   → 挂机：什么操作都不做，只每 10s 发心跳 00 00 00 00
   → 0x010A 座位昵称；0x0112 超时N次；0x0111 出局事件；0x0110 队友明牌
   → 0x0116 终局帧：parse_0116 还原四家布局 → POST /api/siguo/ingest
   → 再发 0x0006 出征，下一局

不掉线、不主动退出；断线自动重连重新登录。

用法: python3 src/siguo_farm.py [--once]   (--once = 跑一局就退出)
"""
import os, re, sys, time, json, zlib, socket, struct, hashlib, urllib.request, secrets, fcntl
import queue as _q, threading as _th

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from siguo_parse import parse_0116

from jq_config import CFG
_S = CFG.get("siguo", {})
_P = CFG.get("proxy", {})

# ---- 抓包实测常量 ----
HOST = _S.get("host", "YOUR_SIGUO_HOST")
PORT = int(_S.get("port", 8635))
ACCOUNT = _S.get("account", "YOUR_ACCOUNT")
PASSWORD = _S.get("password", "YOUR_PASSWORD")
NICK = os.environ.get("SIGUO_NICK", _S.get("default_nick", "棋手 83259"))
DEVICE_HEX = os.environ.get("SIGUO_DEVICE", _S.get("device_hex", "")).encode()  # 登录明文里的 32hex 固定串
# 我方出征布局（30 格，行 0=前线）— 取自本次会话上报过的布局
LAYOUT = [3, 7, 6, 5, 8, 10, 0, 9, 0, 1, 2, 10, 0, 9, 5, 4, 0, 6, 0, 7,
          8, 3, 4, 9, 11, 11, 12, 11, 8, 7]
API_INGEST = os.environ.get("SIGUO_INGEST", _S.get("ingest_url", "http://127.0.0.1:8787/api/siguo/ingest"))
LOG_API = os.environ.get("SIGUO_LOG_API", _S.get("log_url", "http://127.0.0.1:8787/api/siguo/log"))
_LOG_Q = _q.Queue()
QUEUE_LOCK_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                               "data", "siguo_queue.lock")

_LOCK_FD = {"fd": None}

def _qlock_holder():
    try:
        with open(QUEUE_LOCK_FILE, "rb") as f:
            d = f.read()
        if not d:
            return None
        return json.loads(d.decode("utf-8"))
    except Exception:
        return None

def _qlock_try_acquire(worker):
    """原子抢锁：fcntl.flock 非阻塞独占，成功才写入 holder 信息并持有到开局"""
    if _LOCK_FD["fd"] is not None:
        return True
    try:
        os.makedirs(os.path.dirname(QUEUE_LOCK_FILE), exist_ok=True)
        fd = os.open(QUEUE_LOCK_FILE, os.O_RDWR | os.O_CREAT, 0o644)
    except Exception:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except Exception:
        os.close(fd)
        return False
    try:
        os.ftruncate(fd, 0)
        os.lseek(fd, 0, os.SEEK_SET)
        os.write(fd, json.dumps({"worker": worker, "pid": os.getpid(), "ts": time.time()}).encode())
    except Exception:
        pass
    _LOCK_FD["fd"] = fd
    return True

def _qlock_release():
    """释放队列缓存锁（开局时调用）"""
    fd = _LOCK_FD.get("fd")
    if fd is None:
        return
    try:
        os.ftruncate(fd, 0)
    except Exception:
        pass
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    except Exception:
        pass
    try:
        os.close(fd)
    except Exception:
        pass
    _LOCK_FD["fd"] = None

ROTATION_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                             "data", "siguo_rotation.json")
IP_HISTORY_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                               "data", "siguo_ip_history.json")
FP_USED_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "data", "siguo_fp_used.json")
ROTATE_LOCK_SECONDS = int(_S.get("rotate_lock_seconds", 180))   # 占用队列缓存超过 3 分钟 → 全体轮转
ROTATE_QUIET_HOURS = int(_S.get("rotate_quiet_hours", 8))        # 本地 0:00–8:00 不触发

class RotateNow(Exception):
    pass

def _save_json(path, obj):
    try:
        tmp = path + ".tmp.%d" % os.getpid()
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f)
        os.replace(tmp, path)
    except Exception:
        pass

def _load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default

def _rotation_epoch():
    return int(_load_json(ROTATION_FILE, {}).get("epoch", 0) or 0)

def _rotation_bump(lock_ts):
    st = _load_json(ROTATION_FILE, {})
    e = int(st.get("epoch", 0) or 0)
    if st.get("lock_ts") == lock_ts:
        return e
    e += 1
    _save_json(ROTATION_FILE, {"epoch": e, "lock_ts": lock_ts, "ts": time.time()})
    return e

def _ip_history():
    return _load_json(IP_HISTORY_FILE, {})

def _ip_recent(ip):
    t = _ip_history().get(ip, 0)
    return bool(t) and (time.time() - t < 86400)

def _ip_record(ip):
    if not ip:
        return
    h = _ip_history(); h[ip] = time.time(); _save_json(IP_HISTORY_FILE, h)

def _fp_used():
    return set(_load_json(FP_USED_FILE, []))

def _fp_record(fp):
    s = _fp_used(); s.add(fp); _save_json(FP_USED_FILE, sorted(s)[-5000:])

def _proxy_egress(port, login, pw):
    """通过指定代理端口问一下出口 IP（用于新 IP 选择 / 24h 去重）"""
    s = None
    try:
        ip = socket.gethostbyname("ifconfig.me")
        s = _socks5_connect(ip, 80, "res.proxy-seller.com", port, login, pw)
        s.settimeout(10)
        s.sendall(b"GET /ip HTTP/1.0\r\nHost: ifconfig.me\r\n\r\n")
        d = b""
        while True:
            c = s.recv(4096)
            if not c:
                break
            d += c
        return d.split(b"\r\n")[-1].decode(errors="ignore").strip()
    except Exception:
        return None
    finally:
        if s:
            try: s.close()
            except Exception: pass

def _flush_logs(buf):
    try:
        req = urllib.request.Request(LOG_API, data=json.dumps(buf).encode(),
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=3).read()
    except Exception:
        pass


def _log_worker():
    buf = []
    while True:
        try:
            it = _LOG_Q.get(timeout=1.0)
            buf.append(it)
            if len(buf) >= 20:
                _flush_logs(buf); buf = []
        except _q.Empty:
            if buf:
                _flush_logs(buf); buf = []


_th.Thread(target=_log_worker, daemon=True).start()

# 账号登录首帧的 cmd（明文）
LOGIN_CMD = 0x1002
GUEST_LOGIN_CMD = 0x0002
# 出征 cmd
ZHENGCHU_CMD = 0x0006
# 心跳帧（裸 4 字节）
HEARTBEAT = b"\x00\x00\x00\x00"
HB_INTERVAL = float(_S.get("heartbeat_interval", 10.0))

NICK_GBK_PREFIX = b"\xc6\xe5\xca\xd6 "     # "棋手 "


# ------------------------------------------------------------------ crypto
def keystream(seed16, k16):
    """8 字节循环 keystream（从 cmd 第 0 字节起）"""
    X = ((seed16 | (k16 << 16)) ^ 0xE135B3D9) & 0xFFFFFFFF
    x = [(X >> (8 * i)) & 0xFF for i in range(4)]
    y = [(((3 * X) & 0xFFFFFFFF) >> (8 * i)) & 0xFF for i in range(4)]
    return bytes([y[0], x[3], x[1], y[2], x[2], y[1], y[3], x[0]])


def _xor4(buf, k32):
    k = struct.pack("<I", (k32 ^ 0xC7B3) & 0xFFFFFFFF)
    return bytes(c ^ k[i % 4] for i, c in enumerate(buf))


def sign(s: bytes) -> int:
    """登录首帧 4 字节头（libjunqi.so 0x5b5b0 / sign）"""
    buf = s[:250] + struct.pack("<I", 0x5659D4CF)
    buf = _xor4(buf, 0xD83C5D75)
    d = hashlib.md5(buf).digest()
    d = _xor4(d, 0x2ABC929E)
    v = (zlib.adler32(d) & 0xFFFFFFFF) ^ 0x2713
    return ((v * 3) & 0xFFFFFFFF) ^ 0xD3EB1831


def _socks5_connect(host, port, ph=None, pp=None, pu=None, pw=None):
    """SOCKS5 代理连接；ph 为空则直连"""
    if ph is None:
        ph = os.environ.get("SIGUO_PROXY_HOST", "").strip()
    if not ph:
        return socket.create_connection((host, port), timeout=15)
    if pp is None:
        pp = int(os.environ.get("SIGUO_PROXY_PORT", "10000") or 10000)
    if pu is None:
        pu = os.environ.get("SIGUO_PROXY_USER", "")
    if pw is None:
        pw = os.environ.get("SIGUO_PROXY_PASS", "")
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

def crypt(data: bytes, ks: bytes) -> bytes:
    return bytes(b ^ ks[i % 8] for i, b in enumerate(data))


def make_frame(cmd: int, data: bytes, ks: bytes) -> bytes:
    body = struct.pack("<H", cmd) + data
    return struct.pack("<I", len(body)) + crypt(body, ks)


# ------------------------------------------------------------------ socket
class Framer:
    def __init__(self, sock):
        self.sock = sock
        self.buf = b""

    def frame(self, timeout=1.0):
        """返回 (cmd, data)；cmd=0 表示心跳；None 超时"""
        self.sock.settimeout(timeout)
        while True:
            if len(self.buf) >= 4:
                n = struct.unpack("<I", self.buf[:4])[0]
                if n == 0:
                    self.buf = self.buf[4:]
                    return 0, b""
                if len(self.buf) >= 4 + n:
                    cmd = struct.unpack_from("<H", self.buf, 4)[0]
                    data = self.buf[6:4 + n]
                    self.buf = self.buf[4 + n:]
                    return cmd, data
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout:
                return None
            if not chunk:
                raise ConnectionError("对端关闭")
            self.buf += chunk


class SiguoClient:
    def __init__(self, log=print, guest=False):
        self.log = log
        self.guest = guest
        self.worker = NICK.split()[-1]
        self.sock = None
        self.fr = None
        self.ks = None
        self.seats = {}          # seat -> nick
        self.in_game = False
        self.last_hb = 0.0
        self.epoch = _rotation_epoch()
        self.proxy_host = ""
        self.proxy_port = None
        self.proxy_login = ""
        self.exit_ip = None

    # -- connect / login --
    def _select_proxy(self):
        """挑一个未被 24h 历史占用的代理出口；每次 epoch 换一批"""
        ph = os.environ.get("SIGUO_PROXY_HOST", _P.get("host", "")).strip()
        self.proxy_host = ph
        if not ph:
            self.proxy_port = None
            return
        pw = os.environ.get("SIGUO_PROXY_PASS", _P.get("password", ""))
        self.proxy_pass = pw
        envport = os.environ.get("SIGUO_PROXY_PORT", "").strip()
        envuser = os.environ.get("SIGUO_PROXY_USER", "").strip()
        if envport and envuser:
            self.proxy_port = int(envport); self.proxy_login = envuser
            self.exit_ip = _proxy_egress(self.proxy_port, self.proxy_login, pw)
            _ip_record(self.exit_ip)
            return
        acct = os.environ.get("SIGUO_PROXY_ACCOUNT", _P.get("account", ""))
        try:
            idx = int(self.worker) - 88800
        except Exception:
            idx = 1
        if idx < 1:
            idx = 1
        base = int(_P.get("siguo_port_base", 10000))
        country = _P.get("country", "_c_US")
        ttl = _P.get("ttl", "30m")
        sprefix = _P.get("siguo_session_prefix", "sgu")
        for k in range(0, 60):
            off = (self.epoch * 9 + idx - 1 + k * 9) % 1000
            port = base + off
            login = "%s%s_s_%s%de%dk%d_ttl_%s" % (acct, country, sprefix, idx, self.epoch, k, ttl)
            ip = _proxy_egress(port, login, pw)
            if not ip:
                continue
            if _ip_recent(ip):
                continue
            self.proxy_port = port; self.proxy_login = login; self.exit_ip = ip
            _ip_record(ip)
            self.log("选中代理端口 %d 出口 %s" % (port, ip))
            return
        raise RuntimeError("找不到未被 24h 历史占用的新代理 IP")

    def check_rotation(self):
        """凌晨 0–8 点之外：队列缓存被占用超过 3 分钟 → 全体换 IP/指纹重新登录"""
        cur = _rotation_epoch()
        if cur != self.epoch:
            raise RotateNow("epoch %s -> %s" % (self.epoch, cur))
        if time.localtime().tm_hour < ROTATE_QUIET_HOURS:
            return
        d = _qlock_holder() or {}
        lts = d.get("ts") or 0
        if lts and time.time() - lts > ROTATE_LOCK_SECONDS:
            e2 = _rotation_bump(lts)
            if e2 != self.epoch:
                raise RotateNow("队列占用 >%ds (worker=%s)" % (ROTATE_LOCK_SECONDS, d.get("worker")))

    def connect(self):
        self._select_proxy()
        self.sock = _socks5_connect(HOST, PORT, self.proxy_host or None,
                                    self.proxy_port, self.proxy_login or None,
                                    getattr(self, "proxy_pass", None) or os.environ.get("SIGUO_PROXY_PASS", _P.get("password", "")))
        self.fr = Framer(self.sock)
        self.sock.sendall(b"\x05\x00\x00\x00\x01\x00\x9e\x00\x01")
        cmd, payload = None, None
        while True:
            r = self.fr.frame(timeout=10)
            if r is None:
                raise TimeoutError("等握手超时")
            cmd, payload = r
            if cmd == 0x0102:
                break
        seed16 = payload[1] | (payload[2] << 8)
        k16 = payload[3] | (payload[4] << 8)
        token = payload[5:37]
        self.ks = keystream(seed16, k16)
        self.token = token
        self.log("握手 OK seed=%04x k=%04x token=%s S8=%s" %
                 (seed16, k16, token.decode(), self.ks.hex(" ")))
        self.login(token)

    def login(self, token):
        hdr = struct.pack("<I", sign(token))
        dev = os.environ.get("SIGUO_DEVICE", "").strip()
        if not dev:
            used = _fp_used()
            for _i in range(20):
                dev = secrets.token_hex(16)      # 每次登录一个全新随机设备指纹
                if dev not in used:
                    break
            _fp_record(dev)
        self.device_hex = dev.encode()
        self.log("设备指纹=%s" % dev)
        if self.guest:
            # 游客登录 cmd 0x0002: header + 昵称GBK + 3个0 + 32hex + 0  (50 字节)
            data = (hdr + NICK.encode("gbk") + b"\x00\x00\x00" +
                    self.device_hex + b"\x00")
            self.sock.sendall(make_frame(GUEST_LOGIN_CMD, data, self.ks))
        else:
            md5 = hashlib.md5(PASSWORD.encode()).hexdigest().encode()
            data = (hdr + ACCOUNT.encode() + b"\x00" + md5 + b"\x00" +
                    NICK.encode("gbk") + b"\x00" + self.device_hex + b"\x00")
            self.sock.sendall(make_frame(LOGIN_CMD, data, self.ks))
        self.last_hb = time.time()
        # 等登录完成（0x0106, 空 data）
        deadline = time.time() + 15
        while time.time() < deadline:
            r = self.read_plain(timeout=2)
            if r is None:
                continue
            cmd, payload = r
            if cmd == 0x0106:
                self.log("登录成功 (0x0106)")
                return
            if cmd == 0x0103 and payload[:1] == b"\x01":
                self.log("登录成功 (0x0103)")
                return
            if cmd in (0x0103, 0x0105, 0x0106, 0x0100):
                continue
        raise TimeoutError("登录未完成")

    def read_plain(self, timeout=1.0):
        """读一帧并解密 → (cmd, data)；心跳返回 (0, b'')；超时 None"""
        r = self.fr.frame(timeout=timeout)
        if r is None:
            return None
        wc, data = r
        if wc == 0:
            return 0, b""
        plain = crypt(struct.pack("<H", wc) + data, self.ks)
        return struct.unpack("<H", plain[:2])[0], plain[2:]

    # -- game --
    def acquire_queue_lock(self):
        """队列缓存：flock 原子抢锁；被占用就等 5 秒再试（期间照常心跳）"""
        waited = 0
        while True:
            self.check_rotation()
            if _qlock_try_acquire(self.worker):
                if waited:
                    self.log("队列缓存已释放，取到缓存，准备出征")
                return
            d = _qlock_holder() or {}
            waited += 1
            if waited == 1 or waited % 6 == 0:
                self.log("队列缓存被 %s 占用，等 5 秒再看" % d.get("worker", "?"))
            for _ in range(5):
                if time.time() - self.last_hb >= HB_INTERVAL:
                    self.heartbeat()
                time.sleep(1)

    def send_zhengchu(self):
        data = bytes([1, 1]) + bytes(LAYOUT)
        self.sock.sendall(make_frame(ZHENGCHU_CMD, data, self.ks))
        self.last_hb = time.time()
        self.in_game = False
        self.seats = {}
        self.log("已发 出征 0x0006 (布局 30B)")

    def heartbeat(self):
        self.sock.sendall(HEARTBEAT)
        self.last_hb = time.time()

    def parse_010a(self, data):
        if not data:
            return
        seat = data[0]
        i = data.find(NICK_GBK_PREFIX)
        if i < 0:
            return
        j = data.find(b"\x00", i)
        if j < 0:
            j = len(data)
        try:
            nick = data[i:j].decode("gbk", "ignore")
        except Exception:
            return
        if 0 <= seat <= 3:
            self.seats[seat] = nick

    def handle_0116(self, data, ts=None):
        lays = parse_0116(data)
        # 找自己座位
        my_seat = None
        for s, n in self.seats.items():
            if n == NICK:
                my_seat = s
                break
        if my_seat is None:
            self.log("警告: 未在 0x010A 里找到自己的座位, seats=%s" % self.seats)
            return
        mate_seat = my_seat ^ 2
        opp = [s for s in range(4) if s not in (my_seat, mate_seat)]
        opp.sort()
        names = [self.seats.get(s, "") for s in range(4)]
        payload = {
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
            "my_nick": names[my_seat], "my_layout": lays[my_seat],
            "mate_nick": names[mate_seat], "mate_layout": lays[mate_seat],
            "opp1_nick": names[opp[0]], "opp1_layout": lays[opp[0]],
            "opp2_nick": names[opp[1]], "opp2_layout": lays[opp[1]],
            "raw": "siguo_farm",
        }
        body = json.dumps(payload).encode()
        try:
            req = urllib.request.Request(API_INGEST, data=body,
                                         headers={"Content-Type": "application/json"})
            resp = urllib.request.urlopen(req, timeout=5).read().decode()
            self.log("入库: %s" % resp[:200])
        except Exception as e:
            self.log("入库失败: %s" % e)
            # 落盘备份
            with open(os.path.join(os.path.dirname(os.path.dirname(
                    os.path.abspath(__file__))), "data", "siguo_pending.jsonl"), "a") as f:
                f.write(json.dumps(payload, ensure_ascii=False) + "\n")

    # -- main loop --
    def run(self, once=False):
        self.connect()
        self.acquire_queue_lock()
        self.send_zhengchu()
        last_check = 0.0
        while True:
            self.check_rotation()
            if time.time() - self.last_hb >= HB_INTERVAL:
                self.heartbeat()
            if not self.in_game and time.time() - last_check >= HB_INTERVAL:
                last_check = time.time()
                self.log("等待对局中（每10秒检查）…")
            r = self.read_plain(timeout=1.0)
            if r is None:
                continue
            cmd, data = r
            if cmd == 0:
                continue
            if cmd in (0x0107, 0x0108, 0x0103):
                self.log("应答 cmd=0x%04x len=%d data=%s" % (cmd, len(data), data.hex()))
            if cmd == 0x010A:
                self.parse_010a(data)
            elif cmd == 0x0109:
                self.in_game = True
                self.log("开局 0x0109 (%d 字节)" % len(data))
                _qlock_release()
                self.log("开局 → 释放队列缓存")
            elif cmd == 0x0112:
                try:
                    self.log("提示: seat%d %s" % (data[0], data[1:].decode("gbk", "ignore")))
                except Exception:
                    pass
            elif cmd == 0x0111:
                if len(data) >= 2:
                    self.log("出局事件: seat=%d event=%02x" % (data[0], data[1]))
            elif cmd == 0x0110:
                self.log("明牌 0x0110 %d 字节" % len(data))
            elif cmd not in (0x0105, 0x0106, 0x0107, 0x0108, 0x0103, 0x0000, 0x0116):
                self.log("帧 cmd=0x%04x len=%d" % (cmd, len(data)))
            elif cmd == 0x0116:
                self.log("终局 0x0116 (%d 字节)" % len(data))
                try:
                    self.log("终局 0x0116 全量HEX: " + data.hex())
                except Exception:
                    pass
                try:
                    _base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
                    _dir = os.path.join(_base, "captures")
                    os.makedirs(_dir, exist_ok=True)
                    with open(os.path.join(_dir, "siguo_0116_%s.bin" % time.strftime("%Y%m%d_%H%M%S")), "wb") as _f:
                        _f.write(data)
                except Exception as _e:
                    self.log("保存 0x0116 原文失败: %s" % _e)
                try:
                    self.handle_0116(data)
                except Exception as e:
                    self.log("解析 0x0116 失败: %s" % e)
                time.sleep(2)
                if once:
                    return
                self.acquire_queue_lock()
                self.send_zhengchu()
        return


def main():
    once = "--once" in sys.argv
    guest = "--guest" in sys.argv
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    logf = open(os.environ.get("SIGUO_LOG", os.path.join(base, _S.get("log_file", "logs/siguo_farm.log"))), "a", buffering=1)

    def log(msg):
        line = "[%s] [%s] %s" % (time.strftime("%H:%M:%S"), NICK, msg)
        print(line, flush=True)
        logf.write(line + "\n")
        try:
            _LOG_Q.put({"ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                        "level": "info", "worker": NICK, "msg": str(msg)})
        except Exception:
            pass

    while True:
        c = SiguoClient(log=log, guest=guest)
        try:
            c.run(once=once)
            if once:
                break
        except RotateNow as e:
            log("轮转: %s → 丢弃当前 IP/设备指纹，重新登录" % e)
            try:
                _ip_record(c.exit_ip)
            except Exception:
                pass
            try:
                _qlock_release()
            except Exception:
                pass
            try:
                c.sock.close()
            except Exception:
                pass
            time.sleep(1)
            continue
        except Exception as e:
            log("连接/运行异常: %r; 5s 后重连" % e)
            try:
                _qlock_release()
            except Exception:
                pass
            try:
                c.sock.close()
            except Exception:
                pass
            time.sleep(5)


if __name__ == "__main__":
    main()
