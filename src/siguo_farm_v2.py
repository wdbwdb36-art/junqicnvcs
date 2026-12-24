#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""四国军棋 采集员 V2（独立逻辑，不改 V1: siguo_farm.py）

- 固定序列号 44401~44409（SIGUO_NICK=棋手 44401）
- 开局后按座位坐标在本地 11<->12 之间来回走子：0x0008 [x1 y1 x2 y2]
- 走满 6 步后（下一回合）主动投降 0x000C，留在局内等 0x0116 清算
- 不用队列缓存锁（前期不启用）
- 走代理（SOCKS5，独立端口段 10100+，session sgv2*）
"""
import os, sys, time, json

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import siguo_farm as sf      # 只读复用：keystream/sign/make_frame/parse_010a/parse_0116 等

from jq_config import CFG
_S = CFG.get("siguo", {})
_P = CFG.get("proxy", {})
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG_FILE = os.environ.get("SIGUO_V2_LOG", os.path.join(BASE, _S.get("v2_log_file", "logs/siguov2.log")))
MOVE_CMD = 0x0008
SURRENDER_CMD = 0x000C   # 实测：0x000F 无反应，0x000C 触发 0x0111 seat event=03（认输出局）
MOVE_TARGET = 6
SEAT_ZONE = {0: "上", 1: "右", 2: "下", 3: "左"}


def _abs_coord(seat, i):
    """出征布阵 local 索引 i(0..29, row0=前线) -> 绝对棋盘坐标 (x,y)"""
    r, c = divmod(i, 5)
    if seat == 0: return (10 - c, 5 - r)
    if seat == 1: return (11 + r, 10 - c)
    if seat == 2: return (6 + c, 11 + r)
    return (5 - r, 6 + c)


def _log(msg):
    line = "[%s] [V2-%s] %s" % (time.strftime("%H:%M:%S"), sf.NICK.split()[-1], msg)
    print(line, flush=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


class V2Client(sf.SiguoClient):
    def _select_proxy(self):
        """V2 自己的代理选择：端口段 10100+，session sgv2{idx}k{k}"""
        ph = os.environ.get("SIGUO_PROXY_HOST", _P.get("host", "")).strip()
        self.proxy_host = ph
        if not ph:
            self.proxy_port = None
            return
        pw = os.environ.get("SIGUO_PROXY_PASS", _P.get("password", ""))
        self.proxy_pass = pw
        acct = os.environ.get("SIGUO_PROXY_ACCOUNT", _P.get("account", ""))
        try:
            idx = int(self.worker) - 44400
        except Exception:
            idx = 1
        if idx < 1:
            idx = 1
        base = int(_P.get("v2_port_base", 10100))
        country = _P.get("country", "_c_US")
        ttl = _P.get("ttl", "30m")
        sprefix = _P.get("v2_session_prefix", "sgv2")
        for k in range(0, 60):
            port = base + ((idx - 1 + k * 9) % 800)
            login = "%s%s_s_%s%dk%d_ttl_%s" % (acct, country, sprefix, idx, k, ttl)
            ip = sf._proxy_egress(port, login, pw)
            if not ip:
                continue
            if sf._ip_recent(ip):
                continue
            self.proxy_port = port
            self.proxy_login = login
            self.exit_ip = ip
            sf._ip_record(ip)
            self.log("V2 选中代理端口 %d 出口 %s" % (port, ip))
            return
        raise RuntimeError("V2 找不到未被 24h 历史占用的新代理 IP")

    def my_seat(self):
        for s, n in self.seats.items():
            if n and n.strip() == sf.NICK.strip():
                return s
        return None

    def run(self, once=False):
        self.connect()
        self.send_zhengchu()
        my = None
        pending = None
        moves = 0
        surrendered = False
        last_wait = 0.0
        last_turn = None
        acted = True
        while True:
            if time.time() - self.last_hb >= sf.HB_INTERVAL:
                self.heartbeat()
            r = self.read_plain(timeout=1.0)
            if r is None:
                if not self.in_game and time.time() - last_wait >= 10:
                    last_wait = time.time()
                    self.log("V2 等待对局中…")
                continue
            cmd, data = r
            if cmd == 0:
                continue
            if cmd == 0x010A:
                self.parse_010a(data)
                my = self.my_seat()
                if my is not None:
                    self.log("座位 seat=%d 区域=%s" % (my, SEAT_ZONE.get(my, "?")))
            elif cmd == 0x0109:
                self.in_game = True
                self.log("V2 开局 0x0109 (%d 字节) seat=%s" % (len(data), my))
            elif cmd == 0x010D and len(data) >= 2:
                last_turn = data[0]
                acted = False
            if my is not None and last_turn == my and not acted:
                acted = True
                if surrendered:
                    pass
                elif moves < MOVE_TARGET:
                    a, b = (11, 12) if moves % 2 == 0 else (12, 11)
                    A = _abs_coord(my, a); B = _abs_coord(my, b)
                    pending = bytes([A[0], A[1], B[0], B[1]]) + b"\x01"
                    self.sock.sendall(sf.make_frame(MOVE_CMD, bytes([A[0], A[1], B[0], B[1]]), self.ks))
                    self.last_hb = time.time()
                    self.log("走子 %d/%d: local %d->%d 坐标 (%d,%d)->(%d,%d)" %
                             (moves + 1, MOVE_TARGET, a, b, A[0], A[1], B[0], B[1]))
                else:
                    self.sock.sendall(sf.make_frame(SURRENDER_CMD, b"", self.ks))
                    self.last_hb = time.time()
                    surrendered = True
                    self.log("已走满 %d 步 → 发投降 0x000C" % moves)
            elif cmd == 0x010F:
                if pending and data == pending:
                    moves += 1
                    pending = None
                    self.log("走子确认 %d/%d" % (moves, MOVE_TARGET))
                else:
                    self.log("旁观走子 %s" % data.hex())
            elif cmd == 0x0103:
                self.log("提示(0x0103): %s" % data.decode("gbk", "ignore"))
            elif cmd == 0x0101:
                self.log("提示(0x0101): %s" % data.decode("gbk", "ignore"))
            elif cmd == 0x0111:
                if len(data) >= 2:
                    self.log("出局事件 seat=%d event=%02x" % (data[0], data[1]))
            elif cmd == 0x0116:
                self.log("终局 0x0116 (%d 字节) 清算" % len(data))
                try:
                    with open(os.path.join(BASE, "captures",
                                           "siguov2_0116_%s.bin" % time.strftime("%Y%m%d_%H%M%S")), "wb") as f:
                        f.write(data)
                except Exception as e:
                    self.log("保存 0x0116 失败: %s" % e)
                self.log("终局 0x0116 全量HEX: " + data.hex())
                try:
                    self.handle_0116(data)
                except Exception as e:
                    self.log("解析/入库 0x0116 失败: %s" % e)
                return


def main():
    guest = "--guest" in sys.argv
    while True:
        c = V2Client(log=_log, guest=guest)
        try:
            c.run()
        except Exception as e:
            _log("连接/运行异常: %r; 5s 后重连" % e)
            try:
                c.sock.close()
            except Exception:
                pass
            time.sleep(5)


if __name__ == "__main__":
    main()
