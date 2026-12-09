#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
jq_live.py —— 军棋(com.cnvcs.junqi) 联网对局「对手布局」实时提取

原理（已实测验证）：
  对局开始时，双方 30 字节布局（6行×5列，1字节/格，0=空 1..12=兵种）以明文
  存在于本进程 libc 堆；我方会同时保存「正常 + 行序反转镜像」两份，
  对手只有一份 —— 据此区分归属。

用法：
  python3 jq_live.py            # 单次扫描
  python3 jq_live.py --watch    # 每 3 秒扫描一次，直到检测到对局
"""
import subprocess, sys, time, os, collections, struct

ADB = "./sdk/platform-tools/adb"
SERIAL = "-s emulator-5554"
NAMES = {0: "空", 1: "司令", 2: "军长", 3: "师长", 4: "旅长", 5: "团长",
         6: "营长", 7: "连长", 8: "排长", 9: "工兵", 10: "炸弹", 11: "地雷", 12: "军旗"}
TARGET = collections.Counter({0: 5, 1: 1, 2: 1, 3: 2, 4: 2, 5: 2, 6: 2,
                              7: 3, 8: 3, 9: 3, 10: 2, 11: 3, 12: 1})
ENV = dict(os.environ, HOME=os.path.abspath("home"))

def sh(cmd, timeout=25):
    return subprocess.run(f"{ADB} {SERIAL} {cmd}", shell=True, capture_output=True,
                          text=True, env=ENV, timeout=timeout).stdout

def pid():
    return sh("shell pidof com.cnvcs.junqi").strip()

def regions(p):
    out = sh(f"shell cat /proc/{p}/maps")
    regs = []
    for line in out.splitlines():
        f = line.split()
        if len(f) < 2 or "rw" not in f[1]:
            continue
        name = f[5] if len(f) > 5 else "[anon]"
        if not name.startswith("[anon:libc_malloc]"):
            continue
        a, b = f[0].split("-")
        s, e = int(a, 16), int(b, 16)
        if e - s >= 65536:
            regs.append((s, e, name))
    regs.sort(key=lambda r: r[1] - r[0])   # 小段优先，通常布局在 1-6MB 段里
    return regs

def dump(p, s, e, path):
    sh(f"shell \"dd if=/proc/{p}/mem of=/data/local/tmp/lz.bin bs=4096 "
       f"skip={s//4096} count={(e-s)//4096} 2>/dev/null\"", timeout=40)
    r = subprocess.run(f"{ADB} {SERIAL} pull /data/local/tmp/lz.bin {path}",
                       shell=True, capture_output=True, text=True, env=ENV, timeout=40)
    return os.path.exists(path) and os.path.getsize(path) > 0

def scan(path, base):
    import numpy as np
    raw = np.fromfile(path, dtype=np.uint8)
    if not len(raw):
        return []
    cs = np.concatenate([[0], np.cumsum(raw == 0)])
    if len(cs) <= 30:
        return []
    idx = np.nonzero(cs[30:] - cs[:-30] == 5)[0]
    out = []
    for i in idx:
        seg = raw[i:i + 30]
        if not all(v <= 12 for v in seg):
            continue
        if collections.Counter(seg.tolist()) == TARGET and legal(seg.tolist()):
            out.append((base + int(i), seg.tolist()))
    return out

def legal(a):
    """军棋布局合法性：军旗必须在本方底线两行；地雷只能在最后两行"""
    rows = [a[i*5:i*5+5] for i in range(6)]
    flag_rows = [i for i, r in enumerate(rows) if 12 in r]
    mine_rows = [i for i, r in enumerate(rows) if 11 in r]
    if not flag_rows or min(flag_rows) < 4:
        return False
    if mine_rows and min(mine_rows) < 4:
        return False
    return True

def mirror(a):
    return a[25:30] + a[20:25] + a[15:20] + a[10:15] + a[5:10] + a[0:5]

def board(a):
    return "\n".join("      " + " ".join(f"{NAMES[v]:<2}" for v in a[r*5:r*5+5]) for r in range(6))

def one_pass():
    p = pid()
    if not p:
        return None
    cands = []
    for rg_s, rg_e, _ in regions(p):
        if dump(p, rg_s, rg_e, "/tmp/lz.bin"):
            cands += scan("/tmp/lz.bin", rg_s)
        tbl0 = {tuple(c[1]) for c in cands}
        if any(tuple(mirror(c[1])) in tbl0 for c in cands) and len(tbl0) >= 2:
            break
    if not cands:
        return None
    tbl = {tuple(c[1]) for c in cands}
    mine = opp = None
    for addr, lay in cands:
        if tuple(mirror(lay)) in tbl:
            mine = (addr, lay)
            break
    for addr, lay in cands:
        if mine and lay == mine[1]:
            continue
        if tuple(mirror(lay)) in tbl:
            continue
        opp = (addr, lay)
        break
    return {"mine": mine, "opp": opp, "n": len(cands)}

if __name__ == "__main__":
    watch = "--watch" in sys.argv
    base = None
    while True:
        r = one_pass()
        if r and r["opp"] and r["mine"]:
            ts = time.strftime("%H:%M:%S")
            print(f"[{ts}] 命中 {r['n']} 份布局")
            if r["mine"]:
                print(f"我方布局 @ {r['mine'][0]:#x}\n{board(r['mine'][1])}")
            a = r["opp"][1]
            print(f"\n对手布局 @ {r['opp'][0]:#x}（对手自身视角，底线在最后一行）\n{board(a)}")
            rows = [a[i*5:i*5+5] for i in range(6)][::-1]
            flat = [x for row in rows for x in row]
            print(f"\n对手布局（我方视角，对方底线在最上方，从上往下读）\n{board(flat)}")
            break
        if not watch:
            print("未检测到对局布局")
            break
        time.sleep(3)
