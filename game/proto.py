"""军棋协议层（从 farm_v2 提取，供 game 服务复用）"""
import os, socket, struct, time, zlib

_srv = os.environ.get("JQ_SERVER", "JUNQI_SERVER_HOST:8500")
_h, _, _p = _srv.partition(":")
SERVER = (_h, int(_p) if _p.isdigit() else 8500)

if SERVER[0] == "JUNQI_SERVER_HOST":
    import sys as _sys
    _sys.stderr.write(
        "\n" + "=" * 60 + "\n"
        "  ❌ 还没配置军棋服务器地址\n\n"
        "  方式一（推荐）：设置环境变量\n"
        "      export JQ_SERVER=\"1.2.3.4:8500\"\n\n"
        "  方式二：编辑 game/proto.py 第 4 行\n"
        "      _srv = \"1.2.3.4:8500\"\n"
        + "=" * 60 + "\n\n"
    )
    raise SystemExit(2)
XOR_CMD, KEY_X2, KEY_X3, HDR_XOR = 0xC7B1, 0x02, 0x10, 0x2713

OFF_LOGIN, OFF_REFRESH, OFF_ENTER, OFF_START = 0x0000, 0x0004, 0x0007, 0x000a
OFF_LAYOUT, OFF_MOVE, OFF_SURRENDER, OFF_LEAVE, OFF_RESULT = 0x000b, 0x0008, 0x000f, 0x0005, 0x0120
OFF_GAME_START, OFF_BATTLE_START, OFF_LAYOUT_ACK = 0x0105, 0x010a, 0x010b
OFF_PLAYER_LIST, OFF_MOVE_ACK, OFF_PROFILE = 0x0106, 0x0108, 0x0110

_LOG_FILE = os.environ.get("GAME_LOG", "/tmp/game_frames.log")
def _flog(msg):
    try:
        with open(_LOG_FILE, "a", encoding="utf-8") as f:
            f.write(time.strftime("%H:%M:%S ") + str(msg) + "\n")
    except Exception:
        pass

PIECES = {0:"空",1:"司令",2:"军长",3:"师长",4:"旅长",5:"团长",6:"营长",
          7:"连长",8:"排长",9:"工兵",10:"炸弹",11:"地雷",12:"军旗"}
LEVEL = {1:12,2:11,3:10,4:9,5:8,6:7,7:6,8:5,9:4}
ROWYING_MINE = {6,8,12,16,18}     # 我方行营
ROWYING_OPP  = {11,13,17,21,23}   # 对手行营（opp_board 索引）
ROWYING = ROWYING_MINE            # 兼容
DEFAULT_LAYOUT = [9,8,9,8,9, 10,0,3,0,1, 2,10,0,7,5, 4,0,6,0,7, 6,3,4,5,11, 11,12,11,8,7]

def pack(cmd, data=b""):
    return struct.pack("<I", len(data)+2) + struct.pack("<H", cmd & 0xFFFF) + data

def make_header(token):
    return struct.pack("<I", (zlib.adler32(token.encode()) & 0xFFFFFFFF) ^ HDR_XOR)

def xor_crypt(d, k):
    return bytes(b ^ k[i % 4] for i, b in enumerate(d))

class Conn:
    """一条到军棋服务器的连接 + 会话状态"""
    def __init__(self):
        self.s = socket.create_connection(SERVER, timeout=10)
        self.s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.raw = 0; self.key = b""; self.token = ""
        self.buf = b""          # 接收缓冲区（解决半帧丢失）
        self.nick = ""; self.team = 0xFF
        self.state = "new"; self.board = [0]*30
        self.my_side = [0]*30
        # 对手棋盘: 行营开局必空(0)，其余未知(-1)
        self.opp_board = [0 if i in ROWYING_OPP else -1 for i in range(30)]
        self.result = None; self.msg = ""; self.players = []
        self.opponent = ""; self.countdown = -1; self.dbg = ""
        self.recv_log = []       # 最近收到的帧 (off, len, hex前16)
        self.battle_started = False
        self.my_out = {}          # 绝对坐标 -> 我方棋子值（走到对方区域后）
        self.last_move = None; self.settle = None

    # ---------- 底层收发 ----------
    def _rx(self, n):
        """从缓冲区取 n 字节；不足则阻塞读（保留已收到的部分）"""
        while len(self.buf) < n:
            try:
                d = self.s.recv(4096)
            except socket.timeout:
                return None            # 超时：缓冲区保留，下次继续
            except Exception:
                return None
            if not d:
                return None
            self.buf += d
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def recv_frame(self, timeout=2.0):
        self.s.settimeout(timeout)
        h = self._rx(4)
        if not h: return None
        total = struct.unpack("<I", h)[0]
        if total == 0: return (0, b"")
        body = self._rx(total)
        if not body: return None
        return struct.unpack_from("<H", body, 0)[0], body[2:]

    def send(self, off, data=b""):
        self.s.sendall(pack((self.raw ^ off) & 0xFFFF, xor_crypt(data, self.key)))
        if off in (0x0008, 0x000b, 0x000f):
            _flog(f"SEND {self.nick} off=0x{off:04x} len={len(data)} hex={data.hex(' ')}")

    def heartbeat(self):
        try: self.s.sendall(struct.pack("<I", 0))
        except Exception: pass

    def pump(self, seconds=0.5):
        """读取并处理所有待处理帧"""
        t0 = time.time(); events = []
        while time.time() - t0 < seconds:
            f = self.recv_frame(0.3)
            if not f: continue
            c, d = f
            if c == 0 and not d: continue
            off = c ^ self.raw
            dec = xor_crypt(d, self.key)
            tag = "★0108" if off == 0x0108 else f"0x{off:04x}"
            self.recv_log.append(f"{tag} len={len(dec)} {dec.hex(' ')}")
            if True:   # 记录所有帧，不过滤
                _flog(f"RECV {self.nick} off=0x{off:04x} len={len(dec)} hex={dec.hex(' ')}")
            if len(self.recv_log) > 30: self.recv_log = self.recv_log[-30:]
            ev = self._handle(off, dec, d)
            if ev: events.append(ev)
            if self.battle_started and self.state in ("laying_out","waiting_battle"):
                self.state = "playing"      # ★ 战斗已开始，不允许回退
        return events

    def _handle(self, off, dec, raw_d):
        if off == OFF_PLAYER_LIST and len(dec) >= 4:
            try:
                nm = dec.split(b"\x00")[0].decode("gbk", "ignore").strip()
                if nm and nm != self.nick:
                    self.opponent = nm
                    return {"t":"opponent","name":nm}
            except Exception:
                pass
            return None
        if off == OFF_GAME_START:
            self.team = dec[0] if dec else 0xFF
            _flog(f"TEAM {self.nick} <- 0x{self.team:02x} (from 0x0105 hex={dec.hex(' ')})")
            self.state = "laying_out"      # 等玩家手动点「准备」
            return {"t":"game_start","team":self.team}
        if off == 0x0104:
            return {"t":"room_change"}
        if off == OFF_BATTLE_START:
            self.state = "playing"
            self.battle_started = True
            return {"t":"battle_start"}
        if off == OFF_LAYOUT_ACK:
            if self.state != "playing":     # ★ 已进入战斗就不要回退
                self.state = "waiting_battle"
            return {"t":"layout_ack"}
        if off == 0x010e and len(dec) >= 10:
            # 提取所有 GBK 昵称片段
            try:
                parts = dec.split(b"\x00")
                cands = []
                for seg in parts:
                    try:
                        t = seg.decode("gbk", "ignore").strip()
                    except Exception:
                        continue
                    if t and any('\u4e00' <= ch <= '\u9fff' for ch in t):
                        cands.append(t)
                for t in cands:
                    if t != self.nick:
                        self.opponent = t
                        break
            except Exception:
                pass
            return {"t":"opponent","name":self.opponent}
        if off == 0x0118:
            # 未知帧：可能是走子被拒原因 / 对局快照
            return {"t":"frame","off":"0x0118","len":len(dec),"hex":dec.hex()}
        if off == 0x0109 and len(dec) >= 1:
            pos = dec[0]
            self.flag_pos = pos
            # 把这个位置在对手棋盘上标为军旗
            if pos >= 30:
                oi = 59 - pos if self.team == 0x01 else None   # 对手蓝
                if oi is None: oi = pos - 30
            else:
                oi = pos if self.team == 0x00 else None        # 对手红
                if oi is None: oi = 29 - pos
            if oi is not None and 0 <= oi < 30:
                self.opp_board[oi] = 12
            _flog(f"FLAG {self.nick} pos={pos} -> opp_board[{oi}]")
            return {"t":"flag_exposed","pos":pos,"idx":oi}
        if off == 0x0119 and len(dec) >= 3:
            self.countdown = max(dec[0], dec[1])       # 倒计时（第1或第2字节）
            return {"t":"countdown","sec":self.countdown,"raw":dec.hex()}
        if off == 0x0109 and len(dec) >= 1:
            self.countdown = dec[0]
            return {"t":"countdown","sec":self.countdown}
        if off == OFF_MOVE_ACK and len(dec) >= 2:
            f_, t_ = dec[0], dec[1]
            code = dec[2] if len(dec) > 2 else 1
            self.last_move = (f_, t_)
            mv = self._apply_move(f_, t_, code)
            return {"t":"move","from":mv["from"],"to":mv["to"],"code":code,
                    "mine":mv.get("mine"),"my_piece":mv.get("my_piece",0),"eaten_piece":mv.get("eaten_piece",0),
                    "skip":mv.get("skip",False)}
        if off == OFF_RESULT:
            self.settle = self.parse_settle(dec)
            self.state = "settled"
            return {"t":"settle","data":self.settle}
        return None

    # ---------- 业务 ----------
    def login_guest(self, nick):
        self.s.sendall(pack(0x0001, bytes([0x9E,0x00,0x01])))
        r = self.recv_frame(5.0)
        if not r or r[0] != 0x0102: raise RuntimeError("握手失败")
        pl = r[1]
        self.token = "".join(chr(x) for x in pl[5:37] if 32 <= x < 127)
        self.raw = ((pl[1] | (pl[2] << 8)) ^ XOR_CMD) & 0xFFFF
        self.key = pl[3:5] + bytes([(self.raw & 0xFF) ^ KEY_X2, (self.raw >> 8) & 0xFF])
        self.nick = nick
        body = bytearray(make_header(self.token)) + b"\x00" + nick.encode("gbk")
        body += b"\x00" * (24 - len(body))
        self.send(OFF_LOGIN, bytes(body))
        t0 = time.time()
        while time.time() - t0 < 8:
            f = self.recv_frame(2.0)
            if not f: continue
            c, d = f
            if c == 0 and not d: continue
            if (c ^ self.raw) == OFF_PROFILE and b"user" in xor_crypt(d, self.key):
                self.state = "logged_in"
                return True
        raise RuntimeError("登录无响应")

    def enter_room(self):
        self.send(OFF_ENTER, bytes([0x03, 0x00]))
        self.state = "in_room"
        time.sleep(0.8)

    def start_match(self):
        self.send(OFF_START, b"")
        self.state = "matching"

    def leave(self):
        try: self.send(OFF_LEAVE, b"")
        except Exception: pass
        self.state = "logged_in"
        self.opponent = ""          # 换桌清空对手
        self.countdown = -1

    def submit_layout(self, layout=None):
        layout = layout or DEFAULT_LAYOUT
        if self.team == 0xFF:
            raise RuntimeError("阵营未知（team=0xFF），还没收到 0x0105，不能布阵")
        lay = bytes(layout) if self.team == 0x01 else bytes((v+12 if v>0 else 0) for v in layout)
        self.my_side = list(layout)
        self.board = list(layout)   # 同步到 board 供前端渲染
        self.my_out = {}
        self.send(OFF_LAYOUT, lay)
        return lay

    def move_abs(self, f_, t_):
        """发送绝对坐标（调用方已按阵营转换好）"""
        self.send(OFF_MOVE, bytes([f_, t_]))
        self.dbg = f"send_move_abs team={self.team} ({f_},{t_})"
        return self.dbg

    def move(self, f_, t_):
        # 游戏前端传的是 [from, to]；蓝方坐标 = 红方 + 30（不做交换）
        ma, mb = (f_, t_) if self.team == 0x01 else (f_+30, t_+30)
        self.send(OFF_MOVE, bytes([ma, mb]))
        self.dbg = f"send_move team={self.team} ({f_},{t_}) => ({ma},{mb})"
        return self.dbg

    def surrender(self):
        self.send(OFF_SURRENDER, b"")

    # ---------- 棋盘索引辅助 ----------
    def _idx(self, owner, n):
        """绝对坐标 n -> 数组索引。
           我方：索引 = 29 - 我方相对坐标
           对方：索引 = 对方绝对坐标（红 0-29 / 蓝 30-59 → 减 30 成 0-29）
        """
        if self.team == 0x01:            # 我是红：0-29 我方, 30-59 对方(蓝)
            if owner == "me":
                return (29 - n) if n < 30 else None
            else:
                return (59 - n) if n >= 30 else None    # 对手蓝：180° 镜像
        else:                            # 我是蓝：30-59 我方, 0-29 对方(红)
            if owner == "me":
                return (n - 30) if n >= 30 else None
            else:
                return n if n < 30 else None            # 对手红：直连

    def _piece_at(self, n):
        """返回 (归属, 值)。归属 None=空/未知；值 0=空，-1=未知，1-12=已知"""
        if self.team == 0x01:
            in_my = n < 30
        else:
            in_my = n >= 30
        if in_my:
            i = self._idx("me", n)
            if i is None: return (None, 0)
            v = self.board[i]
            if v == -1: return ("opp", None)      # 对方棋子占据我方格
            if v: return ("me", v)
            return (None, 0)
        else:
            if n in self.my_out: return ("me", self.my_out[n])
            i = self._idx("opp", n)
            if i is None: return (None, 0)
            v = self.opp_board[i]
            if v == -1: return ("opp", None)
            if v > 0: return ("opp", v)
            return (None, 0)

    def _set_at(self, n, owner, value):
        """在绝对坐标 n 放置。owner 'me' -> 我方棋子；'opp_unknown' 占位；'none' 清空"""
        if self.team == 0x01:
            in_my = n < 30
        else:
            in_my = n >= 30
        if in_my:
            i = self._idx("me", n)
            if i is None: return
            self.board[i] = value
            if n in self.my_out: self.my_out.pop(n, None)
        else:
            self.my_out.pop(n, None)
            i = self._idx("opp", n)
            if i is None: return
            if owner == "me":
                self.opp_board[i] = -2            # 我方棋子占据
            else:
                self.opp_board[i] = value

    def _apply_move(self, f_, t_, code=1):
        """code: 1=走成功(可吃子)  2=自己死  3=同归于尽"""
        fa, fv = self._piece_at(f_)
        ta, tv = self._piece_at(t_)
        mine_side = (fa == "me")
        my_piece = fv if mine_side else 0
        eaten = tv if (ta == "me" and not mine_side) else 0   # 对方吃了我方哪颗
        res = {"from": f_, "to": t_, "code": code, "mine": mine_side,
               "my_piece": my_piece, "eaten_piece": eaten, "effect": ""}

        if mine_side:
            if code == 1:
                # 我方成功：起点清空，落点放我方棋子（吃掉原地的对方棋子）
                self._set_at(f_, "none", 0)
                if t_ in [k for k in self.my_out]: pass
                self._set_at(t_, "me", fv if fv is not None else 0)
                if fv and (self.team == 0x01 and t_ >= 30 or self.team != 0x01 and t_ < 30):
                    self.my_out[t_] = fv
                res["effect"] = "move_ok"
            elif code == 2:
                self._set_at(f_, "none", 0)
                res["effect"] = "my_die"
            elif code == 3:
                self._set_at(f_, "none", 0)
                self._set_at(t_, "none", 0)
                res["effect"] = "both_die"
            else:
                self._set_at(f_, "none", 0)
                res["effect"] = "unknown"
        else:
            if code == 1:
                self._set_at(f_, "none", 0)
                if ta == "me":
                    pass
                self._set_at(t_, "opp_unknown", -1)
                res["effect"] = "opp_move_ok"
            elif code == 2:
                self._set_at(f_, "none", 0)
                res["effect"] = "opp_die"
            elif code == 3:
                self._set_at(f_, "none", 0)
                self._set_at(t_, "none", 0)
                res["effect"] = "both_die"
            else:
                self._set_at(f_, "none", 0)
                res["effect"] = "unknown"
        return res

    def parse_settle(self, dec):
        try:
            i = 5
            n1 = dec[5:dec.find(b"\x00",5)].decode("gbk","ignore")
            i = dec.find(b"\x00",5)+1
            s1 = dec[i] | (dec[i+1]<<8); i += 2
            n2 = dec[i:dec.find(b"\x00",i)].decode("gbk","ignore")
            i = dec.find(b"\x00",i)+1
            s2 = dec[i] | (dec[i+1]<<8); i += 2
            rest = dec[i:]
            L1 = list(reversed([v-12 if v>12 else v for v in rest[8:38]]))
            L2 = [v-12 if v>12 else v for v in rest[38:68]]
            return {"n1":n1,"s1":s1,"n2":n2,"s2":s2,"lay1":L1,"lay2":L2}
        except Exception:
            return {"raw": dec.hex()}
