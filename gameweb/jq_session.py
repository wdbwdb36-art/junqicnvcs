#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
军棋会话层（gameweb 后端核心）
==============================
一条 GameSession == 一条到 JUNQI_SERVER_HOST:8500 的 TCP 连接 + 一个线程。

浏览器 ⇄ (HTTP/SSE) ⇄ server.py ⇄ GameSession ⇄ 军棋服务器

对外：
    session.start()                    启动线程（连接 + 登录）
    session.op('enter'|'start'|'deploy'|'move'|'resign'|'leave'|'refresh'|'close', ...)
    session.events_since(seq)          取事件（SSE 用）
    session.snapshot()                 当前完整状态（JSON 可用）

线程内：
    每 10s 心跳 00 00 00 00；读帧 → 解密 → 更新状态 → 广播事件
"""
import queue
import socket
import time
import traceback

import jq_proto as P
import rules as R

HB_INTERVAL = 10.0
RECV_TIMEOUT = 0.5


class GameSession:
    def __init__(self, sid, account=None, password=None, guest=True, nick=None,
                 auto_deploy=True):
        self.sid = sid
        self.account = account
        self.password = password
        self.guest = guest
        self.nick = nick or ("玩家 %05d" % (70000 + (abs(hash(sid)) % 9999)))
        self.auto_deploy = auto_deploy

        self.thread = None
        self.alive = False
        self.sock = None
        self.framer = None
        self.raw = 0
        self.key = b""
        self.token = ""
        self.session_id = ""
        self.my_layout_local = list(R.DEFAULT_LAYOUT)
        self.pending_move = None
        self.last_error = ""

        self.ops = queue.Queue()
        self.lock = __import__("threading").Lock()
        self.cv = __import__("threading").Condition(self.lock)

        self.seq = 0
        self.events = []
        self.logs = []
        self.traffic = []
        self.last_hb = time.time()

        self.phase = "init"          # init/connecting/login/lobby/deploy/battle/over/error
        self.team = None             # 1=红 0=蓝
        self.profile = {}
        self.players = []
        self.opponent = {}
        self.mine = {}               # abs -> piece
        self.opp = {}                # abs -> 1（未知棋子）
        self.contested = {}          # abs -> True（发生过战斗，结果未知）
        self.turn = None             # 'me' / 'opp'
        self.timer = None
        self.layout_sent = False
        self.layout_acked = False
        self.battle_started = False
        self.result = None
        self.moves = []              # [(t, side, from, to, flags)]

    # ------------------------------------------------------------ 事件
    def _emit(self, etype, msg="", level="info", extra=None):
        with self.cv:
            self.seq += 1
            ev = {"seq": self.seq, "t": time.time(), "type": etype, "level": level,
                  "msg": msg, "state": self._snapshot_locked()}
            if extra:
                ev["extra"] = extra
            self.events.append(ev)
            if len(self.events) > 3000:
                del self.events[:1500]
            self.cv.notify_all()
        return ev

    def log(self, msg, level="info"):
        with self.lock:
            self.logs.append({"t": time.time(), "level": level, "msg": msg})
            if len(self.logs) > 400:
                del self.logs[:-400]
        self._emit("log", msg, level)

    def events_since(self, seq, timeout=20.0):
        with self.cv:
            if not any(e["seq"] > seq for e in self.events) and self.alive:
                self.cv.wait(timeout)
            return [e for e in self.events if e["seq"] > seq]

    # ------------------------------------------------------------ 状态
    def _cells_locked(self):
        cells = []
        for a in range(60):
            cells.append({
                "abs": a, "row": a // 5, "col": a % 5,
                "mine": self.mine.get(a, 0),
                "opp": 1 if a in self.opp else 0,
                "camp": a in R.CAMPS,
                "contested": bool(self.contested.get(a)),
            })
        return cells

    def _snapshot_locked(self):
        return {
            "sid": self.sid,
            "phase": self.phase,
            "team": self.team,
            "seat": {1: "red", 0: "blue"}.get(self.team),
            "nick": self.nick,
            "account": self.account,
            "guest": self.guest,
            "profile": self.profile,
            "players": self.players,
            "opponent": self.opponent,
            "cells": self._cells_locked(),
            "turn": self.turn,
            "timer": self.timer,
            "layout_sent": self.layout_sent,
            "layout_acked": self.layout_acked,
            "battle_started": self.battle_started,
            "result": self.result,
            "moves": self.moves[-40:],
            "logs": self.logs[-80:],
            "traffic": self.traffic[-60:],
            "alive": self.alive,
            "error": self.last_error,
        }

    def snapshot(self):
        with self.lock:
            return self._snapshot_locked()

    # ------------------------------------------------------------ 流量日志
    def _traffic(self, direction, off, data):
        item = {"t": time.time(), "dir": direction, "off": off,
                "len": len(data), "hex": data[:80].hex()}
        with self.lock:
            self.traffic.append(item)
            if len(self.traffic) > 400:
                del self.traffic[:-400]

    # ------------------------------------------------------------ 命令
    def op(self, name, **kw):
        self.ops.put((name, kw))

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.alive = True
        self.thread = __import__("threading").Thread(target=self._run, daemon=True)
        self.thread.start()

    # ------------------------------------------------------------ 连接 + 登录
    def _connect(self):
        self.phase = "connecting"
        self._emit("state", "正在连接 %s:%d" % P.SERVER)
        sock = socket.create_connection(P.SERVER, timeout=10)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.sock = sock
        self.framer = P.Framer(sock)
        self._traffic("C>S", 0x0001, b"\x9e\x00\x01")
        sock.sendall(P.pack(0x0001, bytes([0x9E, 0x00, 0x01])))
        t0 = time.time()
        payload = None
        while time.time() - t0 < 8:
            fr = self.framer.frame(1.0)
            if fr is None:
                continue
            cmd, data = fr
            if cmd == 0:
                continue
            if cmd == 0x0102 and len(data) == 40:
                payload = data
                break
            raise ConnectionError("握手应答异常 cmd=0x%04x" % cmd)
        if payload is None:
            raise ConnectionError("握手超时")
        self.token = payload[5:37].decode("ascii", "replace")
        self.raw = P.raw_from(payload)
        if self.guest:
            self.key = P.guest_key(payload, self.raw)
            body = P.guest_login_body(self.token, self.nick)
            cmd = self.raw
        else:
            self.key = P.account_key(payload, self.raw)
            body = P.account_login_body(self.token, self.account, self.password, self.nick)
            cmd = (self.raw ^ P.CMD_MASK) & 0xFFFF
        self._send(cmd, body)
        self.phase = "login"
        self._emit("state", "握手完成 token=%s，已发送登录帧" % self.token)

        t0 = time.time()
        while time.time() - t0 < 6:
            fr = self.framer.frame(1.0)
            if fr is None:
                continue
            cmd, data = fr
            if cmd == 0:
                continue
            off = (cmd ^ self.raw) & 0xFFFF
            dec = P.xc(data, self.key)
            self._traffic("S>C", off, data)
            if off == P.OFF_PROFILE and b"user" in dec:
                self._on_profile(dec)
            if off == P.OFF_PROFILE and dec.startswith(b"session\x00"):
                try:
                    self.session_id = dec.split(b"\x00")[1].decode("ascii", "replace")
                except Exception:
                    pass
            if off == P.OFF_STATUS:
                if self.profile or self.session_id:
                    self.phase = "lobby"
                    self._emit("state", "登录成功")
                    return
            if off == P.OFF_LOGIN_OK and dec[:1] == b"\x01":
                self._emit("log", "账号凭据通过 (0x0114=01)")
            if off == P.OFF_LOGIN_END:
                self.phase = "lobby"
                self._emit("state", "登录完成，进入大厅")
                return
            if off == P.OFF_KICK:
                raise ConnectionError("被服务器踢下线: %s" % dec.decode("gbk", "replace").strip("\x00"))
        if not self.profile:
            raise ConnectionError("登录无应答（%s）" % ("账号已在他处登录？" if not self.guest else "游客通道无响应"))

    def _send(self, cmd, data=b""):
        """注意：握手之后所有上行帧都要用会话 key 加密"""
        self.sock.sendall(P.pack(cmd, P.xc(data, self.key)))
        off = (cmd ^ self.raw) & 0xFFFF
        self._traffic("C>S", off, data)

    def _send_off(self, off, data=b""):
        self._send((self.raw ^ off) & 0xFFFF, data)

    def _on_profile(self, dec):
        prof = P.parse_tlv(dec)
        self.profile = prof
        if prof.get("name"):
            self.nick = prof["name"]

    # ------------------------------------------------------------ 线程主循环
    def _run(self):
        attempts = 0
        while self.alive and attempts < 4:
            attempts += 1
            try:
                self._connect()
                break
            except Exception as e:
                self.last_error = str(e)
                self.log("连接/登录失败（第 %d 次）：%s" % (attempts, e), "error")
                self.phase = "error"
                self._emit("state", "连接失败：%s" % e, "error")
                try:
                    if self.sock:
                        self.sock.close()
                except Exception:
                    pass
                if attempts >= 4:
                    self.alive = False
                    return
                time.sleep(3)
        if not self.alive:
            return

        self.log("已登录：%s（%s）" % (self.nick, "游客" if self.guest else "账号"))
        self._emit("state", "登录成功：%s" % self.nick)

        try:
            while self.alive:
                self._drain_ops()
                fr = None
                try:
                    fr = self.framer.frame(RECV_TIMEOUT)
                except (ConnectionError, OSError) as e:
                    self.last_error = str(e)
                    if self.result:
                        self.log("本局结束，连接已关闭（%s）" % e)
                        self.phase = "over"
                        self._emit("state", "本局结束，连接已关闭")
                    else:
                        self.log("连接断开：%s" % e, "error")
                        self.phase = "error"
                        self._emit("state", "连接断开：%s" % e, "error")
                    break
                if time.time() - self.last_hb >= HB_INTERVAL:
                    try:
                        self.sock.sendall(b"\x00\x00\x00\x00")
                    except Exception:
                        break
                    self.last_hb = time.time()
                if fr is None:
                    continue
                cmd, data = fr
                if cmd == 0:
                    continue
                off = (cmd ^ self.raw) & 0xFFFF
                dec = P.xc(data, self.key)
                self._traffic("S>C", off, data)
                try:
                    self._handle(off, dec)
                except Exception:
                    self.log("处理帧 0x%04x 异常：%s" % (off, traceback.format_exc(limit=2)), "error")
        finally:
            self.alive = False
            try:
                self.sock.close()
            except Exception:
                pass
            self._emit("state", "会话结束")

    def _drain_ops(self):
        while True:
            try:
                name, kw = self.ops.get_nowait()
            except queue.Empty:
                return
            try:
                self._do_op(name, kw)
            except Exception as e:
                self.log("执行 %s 失败：%s" % (name, e), "error")

    def _do_op(self, name, kw):
        if name == "close":
            self.alive = False
            try:
                self.sock.close()
            except Exception:
                pass
            return
        if not self.alive or self.sock is None:
            self.log("连接未就绪，忽略 %s" % name, "warn")
            return
        if name == "enter":
            self._send_off(P.OFF_ENTER, bytes([0x03, 0x00]))
            self.phase = "lobby"
            self.log("进区 0x0007 [03 00]")
            self._emit("state", "已进区（新手区）")
        elif name == "refresh":
            self._send_off(P.OFF_REFRESH)
            self.log("刷新 0x0004")
        elif name == "start":
            self._send_off(P.OFF_START)
            self.phase = "matching"
            self.log("开始匹配 0x000a")
            self._emit("state", "已进入匹配队列")
        elif name == "leave":
            self._send_off(P.OFF_LEAVE)
            self.mine, self.opp, self.contested = {}, {}, {}
            self.team = None
            self.turn = None
            self.layout_sent = self.layout_acked = self.battle_started = False
            self.result = None
            self.phase = "lobby"
            self.log("离开房间 0x0005")
            self._emit("state", "已离开房间")
        elif name == "deploy":
            lay = kw.get("layout") or self.my_layout_local
            ok, msg = R.validate_layout(lay)
            if not ok:
                self.log("布阵非法：%s" % msg, "error")
                self._emit("state", "布阵非法：%s" % msg, "error")
                return
            self._deploy(lay)
        elif name == "move":
            self._do_move(int(kw["from"]), int(kw["to"]))
        elif name == "resign":
            self._send_off(P.OFF_RESIGN)
            self.log("认输 0x000f")
            self._emit("state", "已认输")
        elif name == "autodeploy":
            self.auto_deploy = bool(kw.get("on", True))
        else:
            self.log("未知操作 %s" % name, "warn")

    def _deploy(self, lay):
        if self.team is None:
            self.log("尚未收到 0x0105（未分配阵营），不能布阵", "warn")
            return
        self.my_layout_local = [int(v) for v in lay]
        payload = P.layout_payload(self.my_layout_local, self.team)
        self._send_off(P.OFF_LAYOUT, payload)
        self.layout_sent = True
        # 自己的棋子上盘（本地 → 绝对）
        self.mine = {}
        for i, v in enumerate(self.my_layout_local):
            if v:
                self.mine[P.local_to_abs(i, self.team)] = v
        if not self.battle_started:
            self.phase = "deploy"     # 战斗已开始就别回退阶段
        self.log("布阵 0x000b 已发送（%s，%d 子）" % ("红方原值" if self.team == 1 else "蓝方+12",
                                              sum(1 for v in self.my_layout_local if v)))
        self._emit("state", "布阵已发送，等待确认")

    def _do_move(self, a, b):
        if not self.battle_started and self.phase != "battle":
            self.log("战斗尚未开始", "warn")
            return
        if self.turn != "me":
            self.log("还没轮到你走", "warn")
            self._emit("state", "还没轮到你走", "warn")
            return
        piece = self.mine.get(a)
        if not piece:
            self.log("起点没有你的棋子", "warn")
            self._emit("state", "起点没有你的棋子", "warn")
            return
        my_abs = set(self.mine.keys())
        enemy_abs = set(self.opp.keys())
        board = dict(self.mine)
        for x in self.opp:
            board[x] = -1
        legal = R.legal_moves(board, a, my_abs, enemy_abs, self.team)
        if b not in legal:
            self.log("这一步不合法（%d → %d）" % (a, b), "warn")
            self._emit("state", "这一步不合法：%d → %d" % (a, b), "warn")
            return
        self.pending_move = (a, b)
        self._send_off(P.OFF_MOVE, P.move_payload(a, b))
        self.turn = None
        self.log("走子 0x0008 %d → %d（%s）" % (a, b, R.NAMES.get(piece, "?")))
        self._emit("state", "已发出走子 %d → %d" % (a, b))

    # ------------------------------------------------------------ 帧处理
    def _handle(self, off, dec):
        if off == P.OFF_PROFILE:
            if b"user" in dec:
                self._on_profile(dec)
                self._emit("state", "收到用户资料")
            elif dec.startswith(b"session\x00"):
                try:
                    self.session_id = dec.split(b"\x00")[1].decode("ascii", "replace")
                except Exception:
                    pass
            return
        if off == P.OFF_STATUS:
            if self.phase in ("login",):
                self.phase = "lobby"
            return
        if off == P.OFF_KICK:
            self.log("服务器消息：%s" % dec.decode("gbk", "replace").strip("\x00"), "error")
            self._emit("state", dec.decode("gbk", "replace").strip("\x00"), "error")
            return
        if off == P.OFF_ROOM:
            if self.phase in ("lobby", "matching"):
                self._emit("state", "房间状态变化")
            return
        if off == P.OFF_PLAYERS:
            self.players = P.parse_players(dec)
            self._emit("state", "玩家列表：%d 人" % len(self.players))
            return
        if off == P.OFF_GAME_START:
            self.team = dec[0] if dec else 0
            self.phase = "deploy"
            self.layout_sent = self.layout_acked = False
            self.turn = None
            self.mine, self.opp, self.contested = {}, {}, {}
            self.log("★ 对局开始，阵营=%s" % ("红方（先手）" if self.team == 1 else "蓝方（后手）"))
            self._emit("state", "对局开始：%s，请布阵" % ("红方" if self.team == 1 else "蓝方"))
            if self.auto_deploy:
                import threading
                threading.Timer(1.6, lambda: self.op("deploy")).start()
            return
        if off == P.OFF_LAYOUT_ACK:
            self.layout_acked = True
            self.log("布阵确认 0x010b")
            self._emit("state", "布阵确认")
            return
        if off == P.OFF_BATTLE:
            self.battle_started = True
            self.phase = "battle"
            self.turn = "me" if self.team == 1 else "opp"
            self.log("战斗开始 0x010a，%s" % ("轮到你走" if self.turn == "me" else "等对方先走"))
            self._emit("state", "战斗开始")
            return
        if off == P.OFF_MOVE_ECHO:
            self._on_move(dec)
            return
        if off == P.OFF_OPP_INFO:
            self._on_opp_info(dec)
            return
        if off == P.OFF_TIMER or off == P.OFF_COUNTDOWN:
            self.timer = dec[-2] if len(dec) >= 2 else (dec[0] if dec else None)
            if off == P.OFF_COUNTDOWN and len(dec) >= 2:
                self.timer = dec[1]
            self._emit("timer", "倒计时 %s" % self.timer)
            return
        if off == P.OFF_SETTLE:
            self._on_settle(dec)
            return
        if off == P.OFF_HB_ACK:
            return
        # 其它帧原样记录，便于后续扩展
        self.traffic.append({"t": time.time(), "dir": "S>C?", "off": off, "len": len(dec), "hex": dec[:80].hex()})

    def _on_move(self, dec):
        if len(dec) < 2:
            return
        a, b = dec[0], dec[1]
        flags = dec[2:4].hex() if len(dec) >= 4 else ""
        mine_echo = self.pending_move == (a, b)
        if mine_echo:
            piece = self.mine.pop(a, 0)
            if b in self.opp:
                self.opp.pop(b, None)
                self.contested[b] = True
                self.log("我方 %d → %d 与敌子相遇（%s），战斗结果服务器不下发" % (a, b, R.NAMES.get(piece, "?")), "warn")
            if piece:
                self.mine[b] = piece
            self.pending_move = None
            self.turn = "opp"
            self.moves.append({"t": time.time(), "side": "me", "from": a, "to": b, "flags": flags})
            self.log("我方走子被接受：%d → %d" % (a, b))
            self._emit("state", "我方走子确认 %d → %d" % (a, b))
            return
        # 对方走子
        self.opp.pop(a, None)
        self.opp[b] = 1
        if b in self.mine:
            piece = self.mine.pop(b, 0)
            self.contested[b] = True
            self.log("对方 %d → %d 吃掉/撞上我方%s（结果未下发）" % (a, b, R.NAMES.get(piece, "棋子")), "warn")
        self.turn = "me"
        self.moves.append({"t": time.time(), "side": "opp", "from": a, "to": b, "flags": flags})
        self.log("对方走子 %d → %d，轮到你了" % (a, b))
        self._emit("state", "对方走子 %d → %d" % (a, b))

    def _on_opp_info(self, dec):
        try:
            i = 1 if dec[:1] and dec[0] <= 4 else 0
            j = dec.find(b"\x00", i)
            name = dec[i:j].decode("gbk", "replace") if j > i else ""
            self.opponent = {"name": name}
            self.log("对手：%s" % name)
            self._emit("state", "对手：%s" % name)
        except Exception:
            pass

    def _on_settle(self, dec):
        res = P.parse_settle(dec)
        self.phase = "over"
        self.battle_started = False
        self.turn = None
        if not res:
            self.result = {"raw": dec.hex()}
            self.log("收到结算帧（解析失败）", "warn")
            self._emit("state", "对局结束")
            return
        me = self.profile.get("name") or self.nick
        mine_is_1 = (res["n1"] == me)
        my_layout = res["L1"] if mine_is_1 else res["L2"]
        opp_layout = res["L2"] if mine_is_1 else res["L1"]
        self.result = {
            "n1": res["n1"], "s1": res["s1"], "n2": res["n2"], "s2": res["s2"],
            "me": me,
            "my_score": res["s1"] if mine_is_1 else res["s2"],
            "opp_score": res["s2"] if mine_is_1 else res["s1"],
            "my_layout": my_layout,
            "opp_layout": opp_layout,
            "my_layout_abs": self._layout_abs(my_layout, self.team if self.team is not None else 1),
            "opp_layout_abs": self._layout_abs(opp_layout, 0 if (self.team in (None, 1)) else 1),
        }
        self.log("★ 结算：%s %d : %s %d" % (res["n1"], res["s1"], res["n2"], res["s2"]))
        self._emit("state", "对局结算")
        # 用真实布局刷新棋盘（结算后双方布局全公开）
        self.mine = {}
        for a, v in (self.result["my_layout_abs"] or {}).items():
            if v:
                self.mine[a] = v
        self.opp = {a: 1 for a, v in (self.result["opp_layout_abs"] or {}).items() if v}

    def _layout_abs(self, lay, team):
        """把结算帧里的本地布局换成绝对坐标（红蓝映射不同）"""
        if not lay:
            return {}
        out = {}
        for i, v in enumerate(lay):
            if v:
                out[P.local_to_abs(i, team)] = v
        return out
