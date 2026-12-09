#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
军棋协议原语（gameweb 版）
==========================
与 versions/v1/src/farm_v2.py 同源，抽成可复用模块：

    帧:      [u32 len][u16 cmd][data]      len = len(data) + 2
    握手:    C>S 05 00 00 00 | 01 00 | 9e 00 01
             S>C 0x0102 | 01 r1 r2 k1 k2 token(32) 00 1e 0f
    raw:     ((r1 | r2<<8) ^ 0xC7B1) & 0xFFFF
    账号:    cmd = raw ^ 0x1000（首帧）；key[2]=(cmd&0xff)^2, key[3]=(cmd>>8)^0x10
    游客:    cmd = raw；        key[2]=(raw&0xff)^2, key[3]=(raw>>8)
    密钥:    key = payload[3:5] + [..]
    加密:    cipher[i] = plain[i] ^ key[i%4]
    首帧头:  le32( adler32(token) ^ 0x2713 )

坐标（绝对坐标，12 行 × 5 列，abs = row*5 + col）：
    红方（team=1）占 abs 0..29，本地行 0(前线) 对应 abs 行 5，本地 (r,c) → (5-r)*5+c
    蓝方（team=0）占 abs 30..59，本地行 0(前线) 对应 abs 行 6，本地 (r,c) → (6+r)*5+c
"""
import hashlib, socket, struct, zlib

import os as _os
_default = _os.environ.get("JQ_SERVER", "JUNQI_SERVER_HOST:8500")
_host, _, _port = _default.partition(":")
SERVER = (_host, int(_port or "8500"))   # 可用 JQ_SERVER=127.0.0.1:18500 走 SSH 隧道

XOR_CMD = 0xC7B1
CMD_MASK = 0x1000
KEY_X2 = 0x02
KEY_X3 = 0x10
HDR_XOR = 0x2713

# 上行 cmd 偏移（相对 raw）
OFF_LOGIN_RESUME = 0x0006   # [4B 头][session 32][00]
OFF_ENTER = 0x0007          # [03 00] 进区
OFF_REFRESH = 0x0004        # 刷新
OFF_START = 0x000a          # 开始 / 匹配
OFF_LAYOUT = 0x000b         # 30B 布阵
OFF_MOVE = 0x0008           # [from_abs, to_abs]
OFF_LEAVE = 0x0005          # 离开房间
OFF_RESIGN = 0x000f         # 认输

# 下行 cmd 偏移（相对 raw）
OFF_STATUS = 0x0101
OFF_KICK = 0x0103
OFF_ROOM = 0x0104
OFF_GAME_START = 0x0105
OFF_PLAYERS = 0x0106
OFF_HB_ACK = 0x0107
OFF_MOVE_ECHO = 0x0108
OFF_TIMER = 0x0109
OFF_BATTLE = 0x010a
OFF_LAYOUT_ACK = 0x010b
OFF_OPP_INFO = 0x010e
OFF_PROFILE = 0x0110
OFF_LOGIN_END = 0x0113
OFF_LOGIN_OK = 0x0114
OFF_COUNTDOWN = 0x0119
OFF_SETTLE = 0x0120

PIECES = {0: "空", 1: "司令", 2: "军长", 3: "师长", 4: "旅长", 5: "团长",
          6: "营长", 7: "连长", 8: "排长", 9: "工兵", 10: "炸弹", 11: "地雷", 12: "军旗"}


# ---------------------------------------------------------------- 帧
def pack(cmd, data=b"", raw=None):
    """raw 不为 None 时按 off 语义处理；这里直接给最终 cmd"""
    return struct.pack("<I", len(data) + 2) + struct.pack("<H", (cmd if raw is None else raw ^ cmd) & 0xFFFF) + data


def pack_off(raw, off, data=b""):
    return pack((raw ^ off) & 0xFFFF, data)


class Framer:
    """带缓冲的帧读取器：一次 recv 可能多帧，也可能半帧"""

    def __init__(self, sock):
        self.sock = sock
        self.buf = b""

    def frame(self, timeout):
        """返回 (cmd, data) / (0,b'') 心跳 / None 超时；连接断开抛 ConnectionError"""
        self.sock.settimeout(timeout)
        while True:
            if len(self.buf) >= 4:
                total = struct.unpack("<I", self.buf[:4])[0]
                if total == 0:
                    self.buf = self.buf[4:]
                    return (0, b"")
                if len(self.buf) >= 4 + total:
                    cmd = struct.unpack_from("<H", self.buf, 4)[0]
                    data = self.buf[6:4 + total]
                    self.buf = self.buf[4 + total:]
                    return (cmd, data)
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout:
                return None
            if not chunk:
                raise ConnectionError("对端关闭")
            self.buf += chunk


# ---------------------------------------------------------------- 密钥
def xc(data, key):
    return bytes(b ^ key[i % 4] for i, b in enumerate(data))


def header_for(token):
    return struct.pack("<I", (zlib.adler32(token.encode("ascii")) & 0xFFFFFFFF) ^ HDR_XOR)


def raw_from(payload):
    return ((payload[1] | (payload[2] << 8)) ^ XOR_CMD) & 0xFFFF


def account_key(payload, raw):
    cmd = raw ^ CMD_MASK
    return bytes(payload[3:5]) + bytes([(cmd & 0xFF) ^ KEY_X2, ((cmd >> 8) & 0xFF) ^ KEY_X3])


def guest_key(payload, raw):
    return bytes(payload[3:5]) + bytes([(raw & 0xFF) ^ KEY_X2, (raw >> 8) & 0xFF])


def account_login_body(token, account, password, nick):
    md5 = hashlib.md5(password.encode("utf-8")).hexdigest().encode("ascii")
    return header_for(token) + account.encode("ascii") + b"\x00" + md5 + b"\x00" + nick.encode("gbk") + b"\x00"


def guest_login_body(token, nick):
    body = bytearray(header_for(token)) + b"\x00" + nick.encode("gbk")
    if len(body) > 24:
        body = body[:24]
    body += b"\x00" * (24 - len(body))
    return bytes(body)


def resume_login_body(token, session):
    return header_for(session) + session.encode("ascii") + b"\x00"


# ---------------------------------------------------------------- 坐标
def local_to_abs(idx, team):
    """本地 0..29（行优先，行0=前线）→ 绝对 0..59"""
    r, c = divmod(idx, 5)
    return ((5 - r) if team == 1 else (6 + r)) * 5 + c


def abs_to_local(a, team):
    r, c = divmod(a, 5)
    return ((5 - r) if team == 1 else (r - 6)) * 5 + c


def move_payload(from_abs, to_abs):
    """上行走子：抓包实证 data = [from_abs, to_abs]（0..59）"""
    return bytes([from_abs, to_abs])


def layout_payload(local30, team):
    """红方原值；蓝方每个非零 +12"""
    lay = [int(v) for v in local30]
    if team == 0:
        lay = [(v + 12 if v > 0 else 0) for v in lay]
    return bytes(lay)


# ---------------------------------------------------------------- 解析
def parse_tlv(blob):
    """资料区：key\\0 [tag][value]，tag 1=u8 2=u16 3=u32 6=GBK 字符串"""
    sizes = {1: 1, 2: 2, 3: 4, 4: 4, 5: 8}
    out, i, n = {}, 0, len(blob)
    while i < n:
        j = blob.find(b"\x00", i)
        if j < 0:
            break
        key = blob[i:j].decode("latin-1")
        i = j + 1
        if not key or i >= n:
            break
        tag = blob[i]
        i += 1
        if tag == 6:
            k = blob.find(b"\x00", i)
            k = n if k < 0 else k
            out[key] = blob[i:k].decode("gbk", "replace")
            i = k + 1
        elif tag in sizes:
            out[key] = int.from_bytes(blob[i:i + sizes[tag]], "little")
            i += sizes[tag]
        else:
            i += 1
    return out


def parse_settle(dec):
    """0x0120 结算帧 → 昵称/积分/双方布局（本地坐标）"""
    try:
        i = 5
        res = {}
        names = []
        for _ in range(2):
            j = dec.find(b"\x00", i)
            if j < 0 or j - i > 24:
                return None
            names.append(dec[i:j].decode("gbk", "replace"))
            i = j + 1
            scores = dec[i] | (dec[i + 1] << 8)
            i += 2
            res["s%d" % (len(names))] = scores
        res["n1"], res["n2"] = names
        rest = dec[i:]
        if len(rest) < 68:
            return None
        L1 = [v - 12 if v > 12 else v for v in rest[8:38]]
        L2 = [v - 12 if v > 12 else v for v in rest[38:68]]
        res["L1"] = list(reversed(L1))   # 布局1 是底线→前线
        res["L2"] = L2                    # 布局2 是前线→底线
        return res
    except Exception:
        return None


def parse_players(dec):
    """0x0106 玩家列表：昵称GBK\\0 + 分数 u16 ..."""
    out = []
    i = 0
    while i < len(dec):
        j = dec.find(b"\x00", i)
        if j < 0:
            break
        name = dec[i:j].decode("gbk", "replace")
        if not name:
            i = j + 1
            continue
        score = int.from_bytes(dec[j + 1:j + 3], "little") if j + 3 <= len(dec) else 0
        out.append({"name": name, "score": score})
        i = j + 3
    return out
