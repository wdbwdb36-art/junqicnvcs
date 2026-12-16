# 四国军棋登录 —— 解法（2026-12-16 16:20）

> 服务器 `YOUR_SIGUO_HOST:8635`，账号 `YOUR_ACCOUNT` / `YOUR_PASSWORD`
> 结果：**已打通登录**，收到 `0x0105` 资料 TLV + `0x0103 status=01` + `session`
> 脚本：`src/siguo_login.py`

## 1. 8 字节 keystream（原"难点"的唯一 blocker，已解出全部 8 字节）

握手 payload 40 字节：`[01][seed_lo][seed_hi][k0][k1][token 32][00 14 0a]`

```python
seed  = payload[1] | (payload[2] << 8)
k0, k1 = payload[3], payload[4]
kword = k0 | (k1 << 8)
V = ((seed | (kword << 16)) ^ 0xE135B3D9) & 0xFFFFFFFF
P = (3 * V) & 0xFFFFFFFF
vb, pb = V.to_bytes(4, 'little'), P.to_bytes(4, 'little')
K = bytes([pb[0], vb[3], vb[1], pb[2], vb[2], pb[1], pb[3], vb[0]])
```

- 验证：10 条抓包 **10/10 逐字节重建原始密文**；另用模拟器动态 oracle 改了 seed/k 也全部命中
- 加密/解密：`plain[j] = cipher[j] ^ K[j % 8]`，`j` 从 cmd 第 0 字节起算（cmd 也在流里）
- 首帧 wire cmd = `plain_cmd ^ (K[0] | K[1] << 8)`（账号登录明文 cmd=0x1002，游客=0x0002）

之前的 5 个"公式字节"现在其实都是上面这个结构的结果：
- `V` 的第 3 字节（seed_hi^k0? 等经 3 倍运算后）…… 等等，直接看公式即可

## 2. 仍然未知的：4 字节 header = f(token)

明文 `[4B header][account\0][md5\0][nick GBK\0][device 32hex\0]`

- 控制实验（oracle 改 token、seed/k 固定）：**header 只取决于 token**（同一 token 不同 seed/k 得到同一 header；改 token 则 header 变）
- 与 adler32/crc32/md5/sha/手写 hash 的各种拼接都没对上
- 目前用**app oracle**取值（见第 4 节），这是唯一未变成纯公式的一步

观察到的样本（token → header，逐字节）：

```
0*32                                  → d9 7a a0 6e
1*32                                  → e5 93 e2 20
0*31+1                                → ce 7b 9b 5f
1+0*31                                → 10 9f ca 2c
abcdef0YOUR_PASSWORD789abcdef0YOUR_PASSWORD789      → 1a 7a 04 0c
036ff340d96b0a8e9d938abb8ef0852b      → 41 7a ef 02
8d71a1425751a35923d98c0c38b0314f      → 56 94 c6 d8
```

## 3. 登录成功后的帧（实测）

```
C>S 0x1002  登录明文 89B
S>C 0x0105  169B  资料 TLV（user / userName / email / regTime / num / name / score...）
S>C 0x0103  1B    01  → 登录成功
S>C 0x0105  42B   session\0"cabee14b78afe42ef9ae927c6302c695"\0
S>C 0x0106  0B    空帧
```

之后就是心跳（4 个 0 字节），约 10 秒一次。

## 4. app oracle（header 怎么拿）

```
真服务器 8635 ──(本脚本)──> 拿 handshake seed/k/token
      │
      ├─ 写 /tmp/siguo_params.txt = "seed k0 k1 token"
      └─ adb tap 117 781（点 app 的「登录」）
             └─ app 连 8636（模拟器 iptables DNAT YOUR_SIGUO_HOST:8635 → 10.0.2.2:8636）
                    └─ oracle 用同样的 seed/k/token 回假握手 → app 算 header 发 login
                    └─ oracle 解出 header → 写 /tmp/siguo_hdr.txt
真服务器 <──(本脚本)── 用该 header 组 login 帧发出去 → 0x0105 + 0x0103 01
```

**时序坑**：握手后必须几秒内发登录（实测 3 秒成功；拖到 20 秒服务器直接断连）。

关键 DNAT（模拟器 root）：
```
iptables -t nat -I OUTPUT 1 -p tcp -d YOUR_SIGUO_HOST --dport 8635 -j DNAT --to-destination 10.0.2.2:8636
```

## 5. 脚本

```bash
cd /Users/newsbot/Desktop/wg/jq
python3 src/siguo_login.py YOUR_ACCOUNT YOUR_PASSWORD
```

实测输出：

```
handshake: seed=92d7 k0=97 k1=6b token=d9b45db1...
K = 2a8a21e6a2639f0e
header = 3a7c506a (t=3.04s)
RECV cmd=0x0105 len=169  b'user\x00...userName\x00\x06YOUR_ACCOUNT...'
RECV cmd=0x0103 len=1    b'\x01'   ==> 登录成功
RECV cmd=0x0105 len=42   b'session\x00\x06...'
RECV cmd=0x0106 len=0
```

## 6. 还差的一步

把 `f(token)` 写成纯公式后，脚本就不再需要模拟器/app oracle。
方向：在 libjunqi.so 里找登录明文前 4 字节的生成函数（adler32 实现位于 ~0xd6fb4 附近，已被 .so 静态包含；但 0x2713 常量没直接出现，需要顺着调用点找）。
