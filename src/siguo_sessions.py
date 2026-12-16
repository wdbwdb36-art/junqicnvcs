#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""四国会话采集 / 解析工具

- 从 captures/siguo_1216_8635.log 里解析所有 (handshake, 首帧 wire cmd, S8) 会话记录
- 可选：自动重启 app 并登录抓新会话（adb UI 自动化）

用法:
  python3 src/siguo_sessions.py parse          # 解析日志 → data/siguo_sessions.jsonl
  python3 src/siguo_sessions.py capture N      # 自动抓 N 个新会话后 parse
"""
import os, re, sys, json, time, subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG = os.path.join(ROOT, "captures", "siguo_1216_8635.log")
OUT = os.path.join(ROOT, "data", "siguo_sessions.jsonl")
ADB = os.path.join(ROOT, "sdk", "platform-tools", "adb")
ENV = dict(os.environ, HOME=os.path.join(ROOT, "android-home"))
DEV = "emulator-5560"


def adb(*args):
    return subprocess.run([ADB, "-s", DEV] + list(args), env=ENV,
                          capture_output=True, text=True).stdout


def derive_s8_from_frame(frame_body_after_cmd):
    """用 0x0105 里已知明文 userName 反推该会话的 S8（cmd 首字节起的 8 字节流）"""
    data = frame_body_after_cmd
    for o in range(0, len(data) - 8):
        S = [None] * 8
        for j, b in enumerate(b"userName"):
            S[(2 + o + j) % 8] = data[o + j] ^ b
        if any(x is None for x in S):
            continue
        dec = bytes(x ^ S[(2 + i) % 8] for i, x in enumerate(data))
        if dec[:5] == b"user\x00":
            return bytes(S)
    return None


def parse_log():
    lines = open(LOG, encoding="utf-8", errors="ignore").read().splitlines()
    rows = []
    for i, l in enumerate(lines):
        m = re.search(r"^(\d\d:\d\d:\d\d) RECDETAIL S>C t=[\d.]+ n=46 raw=([0-9a-f ]+)", l)
        if not m:
            continue
        b = bytes.fromhex(m.group(2).strip())
        if b[4:6] != b"\x02\x01" or len(b) != 46:
            continue
        ts = m.group(1)
        hs = b[6:]
        if len(hs) != 40 or hs[0] != 1:
            continue
        # 之后第一条 C>S 非心跳帧 → 首帧 wire cmd
        wire = None
        for j in range(i + 1, min(i + 30, len(lines))):
            mm = re.search(r"RECDETAIL C>S t=[\d.]+ n=(\d+) raw=([0-9a-f ]+)", lines[j])
            if mm:
                fb = bytes.fromhex(mm.group(2).strip())
                if len(fb) >= 6:
                    wire = fb[4] | (fb[5] << 8)
                    break
        # 找该会话后面的 S>C 大帧，用 userName 反推 S8
        S8 = None
        for j in range(i + 1, min(i + 40, len(lines))):
            mm = re.search(r"RECDETAIL S>C t=[\d.]+ n=(\d+) raw=([0-9a-f ]+)", lines[j])
            if not mm:
                continue
            fb = bytes.fromhex(mm.group(2).strip())
            if len(fb) < 100:
                continue
            s = derive_s8_from_frame(fb[6:])
            if s:
                S8 = s
                break
        if S8 is None:
            continue
        rows.append({
            "ts": ts,
            "seed": hs[1] | (hs[2] << 8),
            "k0": hs[3], "k1": hs[4],
            "token": hs[5:37].decode(),
            "wire_cmd": wire,
            "S8": S8.hex(),
        })
    # 去重（同一 ts 重复解析）
    seen = set()
    uniq = []
    for r in rows:
        if r["ts"] in seen:
            continue
        seen.add(r["ts"])
        uniq.append(r)
    return uniq


def save(rows):
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print("saved", len(rows), "sessions ->", OUT)


def new_session():
    adb("shell", "am force-stop com.cnvcs.junqi"); time.sleep(1)
    adb("shell", "monkey -p com.cnvcs.junqi -c android.intent.category.LAUNCHER 1"); time.sleep(6)
    adb("shell", "input tap 359 1094"); time.sleep(3)
    adb("shell", "input tap 128 786"); time.sleep(5)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "parse"
    if cmd == "capture":
        n = int(sys.argv[2]) if len(sys.argv) > 2 else 1
        for _ in range(n):
            new_session()
        save(parse_log())
    else:
        rows = parse_log()
        save(rows)
        for r in rows:
            print(r["ts"], hex(r["seed"]), "%02x%02x" % (r["k0"], r["k1"]), r["S8"], hex(r["wire_cmd"] or 0))
