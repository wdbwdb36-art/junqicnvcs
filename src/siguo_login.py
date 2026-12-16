#!/usr/bin/env python3
"""四国军棋（YOUR_SIGUO_HOST:8635）登录客户端

已打通：
  hello → 0x0102 握手 → 算出 8 字节 keystream → 发 0x1002 账号登录 → 收到 0x0105 资料 TLV

8 字节 keystream 公式（10/10 抓包 + oracle 实测验证，逐字节可重建原始密文）：
    kword = k0 | (k1 << 8)                       # payload[3] | payload[4]<<8
    V     = ((seed | (kword << 16)) ^ 0xE135B3D9) & 0xFFFFFFFF
    P     = (3 * V) & 0xFFFFFFFF
    vb, pb = V.to_bytes(4,'little'), P.to_bytes(4,'little')
    K = bytes([pb[0], vb[3], vb[1], pb[2], vb[2], pb[1], pb[3], vb[0]])

帧：所有帧（含 cmd 字段）按 K 循环 XOR，位置从 cmd 第 0 字节起算：
    plain[j] = cipher[j] ^ K[j % 8]

唯一未解：登录明文前 4 字节的 header = f(token)（只依赖握手 token，与 seed/k 无关）。
目前通过「app oracle」取值：
    - 本脚本连真服务器拿 handshake → 写 /tmp/siguo_params.txt
    - 让模拟器里的 app 走 8636 的 oracle（DNAT 把 8635 → host:8636）
    - oracle 用同样的 seed/k/token 回一个假握手，app 会算出 header 并回 login 帧
    - oracle 把 header 写到 /tmp/siguo_hdr.txt，本脚本读走后登录真服务器
时序很关键：握手后必须在几秒内发登录，否则服务器直接断连。
"""
import socket, struct, time, os, sys, subprocess, json

SRV = ('YOUR_SIGUO_HOST', 8635)
ADB = '/Users/newsbot/Desktop/wg/jq/sdk/platform-tools/adb'
ANDROID_HOME = '/Users/newsbot/Desktop/wg/jq/android-home'
EMU = 'emulator-5560'
PARAMS = '/tmp/siguo_params.txt'
HDRFILE = '/tmp/siguo_hdr.txt'


def key8(seed, k0, k1):
    kword = k0 | (k1 << 8)
    V = ((seed | (kword << 16)) ^ 0xE135B3D9) & 0xFFFFFFFF
    P = (3 * V) & 0xFFFFFFFF
    vb, pb = V.to_bytes(4, 'little'), P.to_bytes(4, 'little')
    return bytes([pb[0], vb[3], vb[1], pb[2], vb[2], pb[1], pb[3], vb[0]])


_BUFS = {}


def recv_frame(s, timeout=5):
    """带粘包余量保留的帧读取（同一 TCP 段里可能有多帧）"""
    s.settimeout(timeout)
    buf = _BUFS.get(s, b'')
    while True:
        while len(buf) >= 4:
            ln = struct.unpack_from('<I', buf, 0)[0]
            if ln == 0:
                buf = buf[4:]
                continue
            if len(buf) < 4 + ln:
                break
            _BUFS[s] = buf[4 + ln:]
            return buf[:4 + ln]
        d = s.recv(65536)
        if not d:
            return None
        buf += d


def build_login(account, md5hex, nick_gbk, header):
    return (header + account.encode() + b'\0' + md5hex.encode() + b'\0'
            + nick_gbk + b'\0' + b'YOUR_DEVICE_HEX' + b'\0')


def main():
    import hashlib
    account = sys.argv[1] if len(sys.argv) > 1 else 'YOUR_ACCOUNT'
    password = sys.argv[2] if len(sys.argv) > 2 else 'YOUR_PASSWORD'
    md5hex = hashlib.md5(password.encode()).hexdigest()
    nick_gbk = '棋手 83259'.encode('gbk')

    t0 = time.time()
    for f in (HDRFILE,):
        try: os.remove(f)
        except: pass

    s = socket.create_connection(SRV, timeout=8)
    s.sendall(bytes.fromhex('0500000001009e0001'))
    f = recv_frame(s, 5)
    ln = struct.unpack_from('<I', f, 0)[0]
    p = f[6:4 + ln]
    seed = p[1] | p[2] << 8
    k0, k1 = p[3], p[4]
    tok = p[5:37].decode()
    K = key8(seed, k0, k1)
    print('handshake: seed=%04x k0=%02x k1=%02x token=%s' % (seed, k0, k1, tok))
    print('K =', K.hex())

    # 让 app oracle 给出该 token 的 header
    open(PARAMS, 'w').write('%04x %02x %02x %s' % (seed, k0, k1, tok))
    env = dict(os.environ, HOME=ANDROID_HOME)
    subprocess.run([ADB, '-s', EMU, 'shell', 'input', 'tap', '117', '781'], env=env, timeout=10)
    hdr = None
    while time.time() - t0 < 12:
        if os.path.exists(HDRFILE):
            hh = open(HDRFILE).read().strip()
            if len(hh) == 8:
                hdr = hh
                break
        time.sleep(0.02)
    if not hdr:
        print('no header from oracle'); sys.exit(1)
    header = bytes.fromhex(hdr)
    print('header =', hdr, '(t=%.2fs)' % (time.time() - t0))

    plain = build_login(account, md5hex, nick_gbk, header)
    wc = 0x1002 ^ (K[0] | K[1] << 8)
    body = bytes(b ^ K[(2 + i) % 8] for i, b in enumerate(plain))
    s.sendall(struct.pack('<IH', len(plain) + 2, wc) + body)
    print('login sent (%.2fs)' % (time.time() - t0))

    for i in range(4):
        try:
            f = recv_frame(s, 4)
        except socket.timeout:
            print('no more frames (timeout)')
            return
        if not f:
            print('closed'); return
        ln = struct.unpack_from('<I', f, 0)[0]
        w = struct.unpack_from('<H', f, 4)[0]
        d = f[6:4 + ln]
        pc = w ^ (K[0] | K[1] << 8)
        pt = bytes(b ^ K[(2 + i) % 8] for i, b in enumerate(d))
        print('RECV cmd=0x%04x len=%d' % (pc, len(pt)))
        print('  ', pt[:200])
        if pc == 0x0105:
            print('  ==> 资料 TLV 已收到')
        if pc == 0x0103 and pt == b'\x01':
            print('  ==> 登录成功 (0x0103 status=01)')


if __name__ == '__main__':
    main()
