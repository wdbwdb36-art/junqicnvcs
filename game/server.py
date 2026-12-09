"""军棋网页版 —— 后端代理服务（端口 8790）"""
import json, os, sys, threading, time, uuid
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from proto import Conn, PIECES, LEVEL, ROWYING, ROWYING_MINE, ROWYING_OPP, DEFAULT_LAYOUT

# 农场数据库
_KNOWN_CACHE = {}      # 对手昵称 -> 农场是否有棋谱

def farm_has(nick):
    if not nick: return False
    if nick in _KNOWN_CACHE: return _KNOWN_CACHE[nick]
    try:
        import sqlite3
        con = sqlite3.connect(DB_PATH)
        r = con.execute("SELECT 1 FROM matches WHERE opp_nick=? LIMIT 1", (nick,)).fetchone()
        con.close()
        ok = bool(r)
    except Exception:
        ok = False
    _KNOWN_CACHE[nick] = ok
    return ok

DB_PATH = os.environ.get("FARM_DB",
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "farm.db"))
os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)

SESSIONS = {}          # sid -> Session
LOCK = threading.Lock()
HERE = os.path.dirname(os.path.abspath(__file__))

class Session:
    def __init__(self, sid):
        self.sid = sid
        self.conn = None
        self.events = []           # 待推给前端的事件
        self.state = "new"
        self.nick = ""
        self.team = 0xFF
        self.players = []
        self.board = [0]*30        # 我方视角棋盘（布阵后填充）
        self.last_move = None
        self.settle = None
        self.err = ""
        self.alive = True
        self.last_active = time.time()
        self.th = None

    def save_settle(self, d):
        """把对手布局录入 farm.db（只录对手）"""
        import sqlite3, time as _t
        if not d or "n1" not in d:
            return
        my_nick = self.conn.nick if self.conn else ""
        n1, n2 = d.get("n1",""), d.get("n2","")
        s1, s2 = d.get("s1",0), d.get("s2",0)
        lay1, lay2 = d.get("lay1",[]), d.get("lay2",[])
        if len(lay1) != 30 or len(lay2) != 30:
            return
        # 昵称前缀可能被服务器改写（「玩家 XX」→「棋手 XX」），用数字部分比对
        import re as _re
        def _key(nm):
            m = _re.search(r"(\d{3,})", nm or "")
            return m.group(1) if m else (nm or "").strip()
        my_key = _key(my_nick)
        if _key(n1) == my_key:
            opp_nick, opp_lay, my_lay = n2, lay2, lay1
            my_score, opp_score = s1, s2
        elif _key(n2) == my_key:
            opp_nick, opp_lay, my_lay = n1, lay1, lay2
            my_score, opp_score = s2, s1
        else:
            self.log({"t":"error","msg":f"结算昵称对不上: my={my_nick} n1={n1} n2={n2}"})
            return
        con = sqlite3.connect(DB_PATH)
        con.execute(
            "INSERT INTO matches(ts,my_nick,opp_nick,my_score,opp_score,my_layout,opp_layout,raw) VALUES(?,?,?,?,?,?,?,?)",
            (_t.strftime("%Y-%m-%d %H:%M:%S"), my_nick, opp_nick, my_score, opp_score,
             json.dumps(my_lay), json.dumps(opp_lay), ""))
        con.execute(
            "INSERT INTO opp_stats(opp_nick,total,flees,last_ts) VALUES(?,1,0,?) "
            "ON CONFLICT(opp_nick) DO UPDATE SET total=total+1, last_ts=excluded.last_ts",
            (opp_nick, _t.strftime("%Y-%m-%d %H:%M:%S")))
        con.commit(); con.close()
        self.log({"t":"info","msg":f"已录入对手布局: {opp_nick} ({','.join(map(str,opp_lay))})"})

    def log(self, ev):
        with LOCK:
            self.events.append(ev)
            if len(self.events) > 200: self.events = self.events[-200:]

    def pump_loop(self):
        """后台线程：持续读服务器帧 + 定时心跳"""
        last_hb = 0
        while self.alive:
            try:
                if not self.conn: break
                now = time.time()
                if now - last_hb >= 10:
                    self.conn.heartbeat(); last_hb = now
                evs = self.conn.pump(0.4)
                for ev in evs:
                    if ev["t"] == "game_start": self.team = ev["team"]
                    if ev["t"] == "move": self.last_move = (ev["from"], ev["to"])
                    if ev["t"] == "settle":
                        self.settle = ev["data"]
                        try: self.save_settle(ev["data"])
                        except Exception as e: self.log({"t":"error","msg":"save_settle: "+str(e)})
                    self.log(ev)
                self.state = self.conn.state
                if self.conn.state == "settled":
                    pass
            except Exception as e:
                self.err = str(e)
                self.log({"t":"error","msg":str(e)})
                break
        self.alive = False

    def close(self):
        self.alive = False
        try:
            if self.conn: self.conn.s.close()
        except Exception: pass

def get_session(sid, create=False):
    with LOCK:
        if sid in SESSIONS: return SESSIONS[sid]
        if create:
            s = Session(sid); SESSIONS[sid] = s; return s
        return None

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def _send(self, code, body, ctype="application/json", no_cache=False):
        if isinstance(body, str): body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype + ("; charset=utf-8" if "json" in ctype or "html" in ctype else ""))
        self.send_header("Content-Length", str(len(body)))
        if no_cache:
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
            self.send_header("Pragma", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False))

    def do_GET(self):
        u = urlparse(self.path); qs = parse_qs(u.query)
        if u.path in ("/", "/index.html"):
            p = os.path.join(HERE, "index.html")
            if os.path.exists(p):
                return self._send(200, open(p,'rb').read(), "text/html", no_cache=True)
            return self._send(404, "index.html missing", "text/plain")
        # ---- 作弊：查对手历史布局 ----
        if u.path == "/api/cheat":
            try:
                sid = (qs.get("sid",[""])[0] or "").strip()
                s = get_session(sid)
                if not s: return self._json({"ok":False,"msg":"会话不存在"}, 404)
                opp = s.conn.opponent if s.conn else ""
                if not opp:
                    return self._json({"ok":False,"msg":"还没识别到对手"}, 200)
                import sqlite3
                con = sqlite3.connect(DB_PATH)
                row = con.execute(
                    "SELECT opp_layout, ts FROM matches WHERE opp_nick=? ORDER BY id DESC LIMIT 1",
                    (opp,)).fetchone()
                con.close()
                if not row or not row[0]:
                    return self._json({"ok":False,"msg":f"农场里没有 {opp} 的棋谱"}, 200)
                raw_lay = (row[0] or "").strip()
                raw_lay = raw_lay.replace('"', '').replace("'", "").strip()
                if raw_lay.startswith("["):
                    lay = json.loads(raw_lay)
                else:
                    lay = [int(x) for x in raw_lay.split(",") if x.strip()]
                lay = [int(v) for v in lay]
                if len(lay) != 30:
                    return self._json({"ok":False,"msg":"棋谱长度异常"}, 200)
                return self._json({"ok":True,"opp":opp,"ts":row[1],"layout":lay})
            except Exception as e:
                return self._json({"ok":False,"msg":str(e)}, 200)

        if u.path == "/api/state":
            sid = (qs.get("sid",[""])[0] or "").strip()
            s = get_session(sid)
            if not s: return self._json({"ok":False,"msg":"会话不存在"}, 404)
            with LOCK:
                evs = s.events[:]; s.events = []
            s.last_active = time.time()
            return self._json({
                "ok": True, "state": s.state, "nick": s.nick, "team": s.team,
                "players": (s.conn.players[-8:] if s.conn else s.players), "board": (s.conn.board if (s.conn and s.conn.board and any(s.conn.board)) else s.board), "opp_board": (s.conn.opp_board if s.conn else [-1]*30), "opponent": (s.conn.opponent if s.conn else ""), "my_out": ({str(k):v for k,v in getattr(s.conn,"my_out",{}).items()} if s.conn else {}), "flag_pos": (getattr(s.conn,"flag_pos",-1) if s.conn else -1), "opp_known": (farm_has(s.conn.opponent) if s.conn else False), "countdown": (s.conn.countdown if s.conn else -1), "dbg": (getattr(s.conn,"dbg","") if s.conn else ""), "recv_log": (getattr(s.conn,"recv_log",[]) if s.conn else []),
                "last_move": s.last_move, "settle": s.settle,
                "events": evs, "err": s.err,
            })
        return self._send(404, "not found", "text/plain")

    def do_POST(self):
        u = urlparse(self.path)
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            body = {}

        # ---- 登录 ----
        if u.path == "/api/login":
            nick = (body.get("nick") or "").strip()
            if not nick: nick = "玩家 %05d" % (int.from_bytes(os.urandom(2),"big") % 100000)
            sid = uuid.uuid4().hex[:12]
            s = get_session(sid, create=True)
            try:
                s.conn = Conn()
                s.conn.login_guest(nick)
                s.nick = s.conn.nick
                s.state = s.conn.state
                s.th = threading.Thread(target=s.pump_loop, daemon=True); s.th.start()
                return self._json({"ok":True,"sid":sid,"nick":s.nick})
            except Exception as e:
                s.close()
                return self._json({"ok":False,"msg":str(e)}, 500)

        sid = (body.get("sid") or "").strip()
        s = get_session(sid)
        if not s: return self._json({"ok":False,"msg":"会话不存在，请重新登录"}, 404)

        # ---- 进区 ----
        if u.path == "/api/enter":
            try:
                s.conn.enter_room(); s.state = s.conn.state
                return self._json({"ok":True,"state":s.state})
            except Exception as e: return self._json({"ok":False,"msg":str(e)}, 500)

        # ---- 开始匹配 ----
        if u.path == "/api/start":
            try:
                s.conn.start_match(); s.state = s.conn.state
                return self._json({"ok":True,"state":s.state})
            except Exception as e: return self._json({"ok":False,"msg":str(e)}, 500)

        # ---- 换桌 ----
        if u.path == "/api/switch":
            try:
                s.conn.leave(); time.sleep(1.0)
                s.conn.enter_room()          # ★ 只进区，不自动准备
                s.state = s.conn.state       # → in_room
                s.conn.opponent = ""; s.conn.countdown = -1
                s.conn.board = [0]*30; s.conn.opp_board = [0 if i in ROWYING_OPP else -1 for i in range(30)]
                s.conn.my_out = {}
                s.conn.team = 0xFF
                s.log({"t":"info","msg":"换桌：team 重置为 0xFF"})
                s.players = []; s.conn.players = []
                return self._json({"ok":True,"state":s.state})
            except Exception as e: return self._json({"ok":False,"msg":str(e)}, 500)

        # ---- 布阵 ----
        if u.path == "/api/layout":
            try:
                layout = body.get("layout") or DEFAULT_LAYOUT
                s.conn.submit_layout(layout)
                s.board = list(layout)
                s.state = s.conn.state
                return self._json({"ok":True,"layout":layout,"team":s.conn.team})
            except Exception as e: return self._json({"ok":False,"msg":str(e)}, 500)

        # ---- 走子 ----
        if u.path == "/api/move":
            try:
                idx_f = int(body.get("from", -1)); idx_t = int(body.get("to", -1))
                if not (0 <= idx_f < 30 and 0 <= idx_t < 30):
                    return self._json({"ok":False,"msg":"坐标越界"}, 400)
                # ★ 屏幕索引 → 绝对坐标（按阵营）
                #   红方：coord = 29 - idx
                #   蓝方：coord = 30 + idx
                if s.conn.team == 0xFF:
                    return self._json({"ok":False,"msg":"阵营未知（未匹配到对手或已换桌），请先准备并等待开局"}, 409)
                if s.conn.team == 0x01:
                    f_ = 29 - idx_f; t_ = 29 - idx_t
                else:
                    f_ = 30 + idx_f; t_ = 30 + idx_t
                dbg = s.conn.move_abs(f_, t_)
                return self._json({"ok":True,"dbg":dbg,"team":s.conn.team,"abs_from":f_,"abs_to":t_})
            except Exception as e: return self._json({"ok":False,"msg":str(e)}, 500)

        # ---- 走子（绝对坐标）----
        if u.path == "/api/move3":
            try:
                fa = int(body.get("from", -1)); ta = int(body.get("to", -1))
                if not (0 <= fa < 60 and 0 <= ta < 60):
                    return self._json({"ok":False,"msg":"坐标越界(0-59)"}, 400)
                if s.conn.team == 0xFF:
                    return self._json({"ok":False,"msg":"阵营未知，请先匹配"}, 409)
                dbg = s.conn.move_abs(fa, ta)
                return self._json({"ok":True,"dbg":dbg,"team":s.conn.team,"abs_from":fa,"abs_to":ta})
            except Exception as e:
                return self._json({"ok":False,"msg":str(e)}, 500)

        # ---- 走子（跨棋盘版）----
        if u.path == "/api/move2":
            try:
                idx_f = int(body.get("from", -1)); raw_t = int(body.get("to", -1))
                if not (0 <= idx_f < 30):
                    return self._json({"ok":False,"msg":"起点越界"}, 400)
                if s.conn.team == 0xFF:
                    return self._json({"ok":False,"msg":"阵营未知（未匹配到对手或已换桌），请先准备并等待开局"}, 409)
                # 我方起点绝对坐标
                if s.conn.team == 0x01:
                    f_ = 29 - idx_f
                else:
                    f_ = 30 + idx_f
                # 目标：>=100 表示对方棋盘格
                if raw_t >= 100:
                    oi = raw_t - 100
                    if not (0 <= oi < 30):
                        return self._json({"ok":False,"msg":"目标越界"}, 400)
                    # 对方棋盘格索引 → 对方绝对坐标
                    #   oppBoard[29] 是对方前线（#30），oppBoard[0] 是对方底线（#59）
                    if s.conn.team == 0x01:      # 我是红，对方蓝(30-59)
                        t_ = 30 + (29 - oi)
                    else:                        # 我是蓝，对方红(0-29)
                        t_ = 29 - oi
                else:
                    t_ = raw_t
                dbg = s.conn.move_abs(f_, t_)
                return self._json({"ok":True,"dbg":dbg,"team":s.conn.team,"abs_from":f_,"abs_to":t_})
            except Exception as e: return self._json({"ok":False,"msg":str(e)}, 500)

        # ---- 认输 ----
        if u.path == "/api/surrender":
            try:
                s.conn.surrender()
                return self._json({"ok":True})
            except Exception as e: return self._json({"ok":False,"msg":str(e)}, 500)

        # ---- 退出 ----
        if u.path == "/api/logout":
            s.close()
            with LOCK: SESSIONS.pop(sid, None)
            return self._json({"ok":True})

        return self._json({"ok":False,"msg":"未知接口"}, 404)

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8790"))
    print(f"军棋网页版: http://127.0.0.1:{port}/")
    HTTPServer(("0.0.0.0", port), H).serve_forever()
