#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""四国军棋协议解析（2026-12-16 抓包实测，见 PROTOCOL-SIGUO.md）

帧:   [u32 len][u16 cmd][data]     len = len(data)+2
加密: 握手之后 cmd+data 整体 XOR 一个 8 字节循环流
      plain[j] = cipher[j] ^ KS[j % 8]     (j 从 cmd 第 0 字节起)
      KS: 本次会话 = 20 b8 52 31 bb f7 2a 60
          每会话不同（如何从握手字段推导未知，先用已知明文反推）

用法:
    from siguo_parse import dec_frame, parse_0116
    cmd, data = dec_frame(frame_bytes, KS8)
    lays = parse_0116(data)     # {0: [...], 1: [...], 2: [...], 3: [...]}
"""
import struct

# 本次会话（14:43 那局）的 keystream，从 cmd 第 0 字节起
KS8 = bytes.fromhex("20b85231bbf72a60")

# 四国 2v2 布局：每座席 30 格（5 列 × 6 行，行 0 = 前线）
# 每方 25 枚棋子 + 5 个空行营（下标 6,8,12,16,18）
COUNTS = {1: 1, 2: 1, 3: 2, 4: 2, 5: 2, 6: 2, 7: 3, 8: 3, 9: 3, 10: 2, 11: 3, 12: 1}
CAMPS = {6, 8, 12, 16, 18}          # 本地（行0=前线）布局里的行营
SEAT_MARK = {0: 0x00, 1: 0x1d, 2: 0x2d, 3: 0x3d}   # 未知棋子标记 = 13 + 16*seat


def dec_frame(frame, ks=KS8):
    """密文整帧 → (cmd, data)"""
    body = frame[4:]
    plain = bytes(b ^ ks[i % 8] for i, b in enumerate(body))
    return int.from_bytes(plain[:2], "little"), plain[2:]


def enc_frame(cmd, data, ks=KS8):
    """(cmd, data) → 密文整帧（用于正向构造）"""
    body = struct.pack("<H", cmd) + bytes(data)
    cipher = bytes(b ^ ks[i % 8] for i, b in enumerate(body))
    return struct.pack("<I", len(body)) + cipher


def _legal(lay):
    """校验 30 格布局是否合法（数量/行营/军旗/地雷）"""
    if len(lay) != 30:
        return False
    cnt = {}
    for v in lay:
        if v:
            cnt[v] = cnt.get(v, 0) + 1
    if cnt != COUNTS:
        return False
    if any(lay[i] != 0 for i in CAMPS):
        return False
    if 12 not in lay[25:30]:
        return False
    if any(lay[i] == 11 for i in range(0, 20)):
        return False
    if any(lay[i] == 10 for i in range(0, 5)):
        return False
    return True


def parse_0116(data):
    """终局大帧（cmd=0x0116）→ {seat: 30 格布局，标准方向（与出征同向）}

    data 结构:
      [19:49]   seat0 布局（标准布局 = 该 30B rot180）
      [49:118]  69B: seat3 / seat1 的列式交错区
                for c in 0..4: seat3列(6) [+若c偶: 3个0] seat1列(6)
                seat1 值 = 16+棋子；seat3 值 = 48+棋子
                转置成 6x5 后：seat1 每行水平镜像；seat3 整体 rot180
      [118:148] seat2 布局（值 -32）
      [148:]    走子记录 10B/条
    """
    seat0 = list(data[19:49])[::-1]
    seat2 = [(v - 32 if v else 0) for v in data[118:148]]

    reg = data[49:118]
    s3cols, s1cols = [], []
    i = 0
    for c in range(5):
        s3cols.append(list(reg[i:i + 6])); i += 6
        if reg[i:i + 3] == b"\x00\x00\x00":
            i += 3
        s1cols.append(list(reg[i:i + 6])); i += 6

    m1 = [[(s1cols[c][r] - 16 if s1cols[c][r] else 0) for c in range(5)] for r in range(6)]
    seat1 = [v for r in m1 for v in reversed(r)]

    m3 = [[(s3cols[c][r] - 48 if s3cols[c][r] else 0) for c in range(5)] for r in range(6)]
    seat3 = [v for row in m3 for v in row][::-1]
    # 实测 seat3 的转置+rot180 得到的是"镜像"（hflip）版本，再 hflip 一次才是标准方向（与出征同向）
    seat3 = [v for r in range(6) for v in reversed(seat3[r*5:(r+1)*5])]

    out = {0: seat0, 1: seat1, 2: seat2, 3: seat3}
    return out


def parse_0113_seats(data, name_len=0):
    """0x0109 开局快照：返回 (seat0 布局, 其他三家未知标记的原始 106B)"""
    # data[7:37] = 我方(seat0)布局，标准方向 = rot180
    seat0 = list(data[7:37])[::-1]
    return seat0, data[37:143]


def parse_010a(data):
    """座位/玩家信息（0x010A）"""
    seat = data[0]
    # 昵称是 GBK '棋手 xxxxx'
    try:
        j = data.find(b"\x00", 2)
        i = data.find(b"\xc6\xe5\xca\xd6")
        if i >= 0:
            e = data.find(b"\x00", i)
            nick = data[i:e].decode("gbk", "ignore")
        else:
            nick = None
    except Exception:
        nick = None
    return seat, nick, data


def parse_0110(data):
    """明牌列表: [count] + (x,y,piece)*count"""
    if not data:
        return []
    n = data[0]
    out = []
    for k in range(n):
        p = 1 + 3 * k
        if p + 2 >= len(data + b"\x00\x00"):
            break
        x, y, piece = data[p], data[p + 1], data[p + 2]
        out.append((x, y, piece))
    return out


def parse_0111(data):
    """出局事件: [seat, event]  (event: 04=超时5次自动认输, 03=?, 01=?)"""
    if len(data) >= 2:
        return data[0], data[1]
    return None


def parse_0112(data):
    """提示文本: [seat] + GBK 文本"""
    if not data:
        return None, ""
    return data[0], data[1:].decode("gbk", "ignore").strip("\x00 \r\n")


def parse_0116_record(data, start=148):
    """0x0116 的走子记录区（10B/条）：[seat 1B][00 00][x1 y1 x2 y2][3B 判定]"""
    recs = []
    i = start
    while i + 10 <= len(data):
        chunk = data[i:i + 10]
        recs.append(chunk)
        i += 10
    return recs


if __name__ == "__main__":
    import sys
    # 自测：从抓包日志重放 0x0116
    import re
    path = sys.argv[1] if len(sys.argv) > 1 else "captures/siguo_1216_8635.log"
    for line in open(path, encoding="utf-8", errors="ignore"):
        m = re.search(r"RECDETAIL S>C t=[\d.]+ n=(\d+) raw=([0-9a-f ]+)", line)
        if not m:
            continue
        n = int(m.group(1)); b = bytes.fromhex(m.group(2))
        if n not in (464, 554):
            continue
        cmd, data = dec_frame(b)
        lays = parse_0116(data)
        print("cmd=0x%04X len=%d seat0..3 合法: %s" %
              (cmd, len(data), [_legal(lays[s]) for s in range(4)]))
        for s in range(4):
            print("  seat%d: %s" % (s, lays[s]))
