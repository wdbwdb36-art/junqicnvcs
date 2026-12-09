#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gameweb 服务端
=============
浏览器网页 ⇄ 本服务（HTTP/JSON + SSE）⇄ 军棋服务器 JUNQI_SERVER_HOST:8500

接口：
    POST /api/login   {guest,account,password,nick,auto_deploy}  → {ok,sid}
    POST /api/cmd     {sid,op,layout?,from?,to?}                 → {ok}
    POST /api/logout  {sid}
    GET  /api/state?sid=            → 状态快照（轮询兜底）
    GET  /api/events?sid=&since=    → SSE 事件流
    GET  /api/layout?kind=default|random&team=1|0
    GET  /                          → 网页

启动：
    PORT=8790 python3 server.py
"""
import json
import os
import sys
import threading
import time
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import jq_session
import rules as R

ROOT = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(ROOT, "static")

SESSIONS = {}
LOCK = threading.Lock()
START_TS = time.time()


def get_session(sid):
    with LOCK:
        return SESSIONS.get(sid)


def new_session(payload):
    sid = uuid.uuid4().hex[:12]
    guest = bool(payload.get("guest", True))
    nick = (payload.get("nick") or "").strip() or None
    s = jq_session.GameSession(
        sid,
        account=(payload.get("account") or "").strip(),
        password=payload.get("password") or "",
        guest=guest,
        nick=nick,
        auto_deploy=bool(payload.get("auto_deploy", True)),
    )
    with LOCK:
        SESSIONS[sid] = s
    s.start()
    return s


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    # ---------------------------------------------------------- 工具
    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _read_json(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        raw = self.rfile.read(n) if n else b"{}"
        try:
            return json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            return {}

    def log_message(self, fmt, *args):
        if os.environ.get("GAMEWEB_QUIET") != "1":
            sys.stderr.write("[http] %s - %s\n" % (self.address_string(), fmt % args))

    # ---------------------------------------------------------- GET
    def do_GET(self):
        u = urlparse(self.path)
        path = u.path
        qs = parse_qs(u.query)
        if path == "/" or path == "/index.html":
            return self._file("index.html", "text/html; charset=utf-8")
        if path.startswith("/static/"):
            name = os.path.basename(path)
            ctype = {"js": "application/javascript; charset=utf-8",
                     "css": "text/css; charset=utf-8",
                     "html": "text/html; charset=utf-8",
                     "png": "image/png", "svg": "image/svg+xml"}.get(
                name.rsplit(".", 1)[-1], "application/octet-stream")
            return self._file(name, ctype)
        if path == "/api/state":
            s = get_session((qs.get("sid") or [""])[0])
            if not s:
                return self._json({"ok": False, "msg": "会话不存在"})
            return self._json({"ok": True, "state": s.snapshot()})
        if path == "/api/events":
            return self._sse((qs.get("sid") or [""])[0],
                             int((qs.get("since") or ["0"])[0] or 0))
        if path == "/api/layout":
            kind = (qs.get("kind") or ["default"])[0]
            team = int((qs.get("team") or ["1"])[0] or 1)
            lay = list(R.DEFAULT_LAYOUT) if kind != "random" else R.random_layout()
            return self._json({"ok": True, "layout": lay, "team": team,
                               "valid": R.validate_layout(lay)})
        if path == "/api/sessions":
            with LOCK:
                items = [{"sid": k, "nick": v.nick, "phase": v.phase, "alive": v.alive}
                         for k, v in SESSIONS.items()]
            return self._json({"ok": True, "sessions": items, "uptime": int(time.time() - START_TS)})
        return self._json({"ok": False, "msg": "not found"}, 404)

    def _file(self, name, ctype):
        p = os.path.join(STATIC, name)
        if not os.path.isfile(p):
            return self._json({"ok": False, "msg": "missing " + name}, 404)
        data = open(p, "rb").read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        try:
            self.wfile.write(data)
        except Exception:
            pass

    # ---------------------------------------------------------- SSE
    def _sse(self, sid, since):
        s = get_session(sid)
        if not s:
            return self._json({"ok": False, "msg": "会话不存在"}, 404)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        last_ping = time.time()
        try:
            # 先推一次完整状态
            self._sse_send({"seq": since, "type": "hello", "state": s.snapshot()})
            while True:
                evs = s.events_since(since, timeout=10.0)
                for ev in evs:
                    since = ev["seq"]
                    self._sse_send(ev)
                if not evs and time.time() - last_ping > 15:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    last_ping = time.time()
                if not s.alive and not evs:
                    self._sse_send({"seq": since, "type": "closed", "msg": "会话已结束",
                                    "state": s.snapshot()})
                    break
        except Exception:
            return

    def _sse_send(self, obj):
        payload = json.dumps(obj, ensure_ascii=False)
        self.wfile.write(("data: " + payload + "\n\n").encode("utf-8"))
        self.wfile.flush()

    # ---------------------------------------------------------- POST
    def do_POST(self):
        u = urlparse(self.path)
        path = u.path
        try:
            if path == "/api/login":
                body = self._read_json()
                s = new_session(body)
                return self._json({"ok": True, "sid": s.sid, "nick": s.nick})
            if path == "/api/cmd":
                body = self._read_json()
                s = get_session(body.get("sid"))
                if not s:
                    return self._json({"ok": False, "msg": "会话不存在"})
                op = body.get("op")
                kw = {}
                if op == "deploy":
                    kw["layout"] = body.get("layout")
                elif op == "move":
                    kw["from"] = body.get("from")
                    kw["to"] = body.get("to")
                elif op == "autodeploy":
                    kw["on"] = body.get("on", True)
                s.op(op, **kw)
                return self._json({"ok": True})
            if path == "/api/logout":
                body = self._read_json()
                with LOCK:
                    s = SESSIONS.pop(body.get("sid"), None)
                if s:
                    s.op("close")
                return self._json({"ok": True})
            return self._json({"ok": False, "msg": "not found"}, 404)
        except Exception:
            return self._json({"ok": False, "msg": traceback.format_exc(limit=3)}, 500)


def main():
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8790"))
    srv = ThreadingHTTPServer((host, port), H)
    srv.daemon_threads = True
    print("gameweb 已启动： http://%s:%d/   （军棋服务器 %s:%d）" %
          (host, port, jq_session.P.SERVER[0], jq_session.P.SERVER[1]))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n停止服务")


if __name__ == "__main__":
    main()
