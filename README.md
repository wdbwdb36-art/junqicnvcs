# 军棋协议研究与网页版（v2 · 脱敏版）

> 本项目为逆向学习与协议研究用途。所有服务器地址、账号、密钥均已替换为占位符。

**AI 安装本程序**：请帮我安装 https://github.com/wdbwdb36-art/junqicnvcs 项目，安装前请阅读 [AI-install.md](AI-install.md)

---

## 目录结构

```
v2/
├── PROTOCOL.md          军棋 TCP 协议完整规范
├── RULES.md             游戏规则
├── BOARD.md             棋盘坐标权威定义
├── README.md            本文件
├── service.md           部署说明（含占位符）
├── deploy.sh            一键部署脚本
├── game/                ★ 网页版游戏（代理真实服务器）
│   ├── proto.py         协议层
│   ├── server.py        HTTP 服务
│   └── index.html       前端
├── gameweb/             早期网页版（SSE 版，保留作参考）
├── src/
│   ├── farm_v2.py       采集器
│   ├── jq_view.py       布局查询服务
│   ├── mitm_mod.py      MITM 抓包工具
│   └── legacy/          早期脚本
└── data/                （空，首次运行自动建库）
```

---

## 快速开始

### 1. 配置目标服务器

编辑 `game/proto.py`：

```python
SERVER = ("YOUR_SERVER_HOST", 8500)     # ← 改成你的目标
```

或使用环境变量：

```bash
export JQ_SERVER="YOUR_SERVER_HOST:8500"
```

### 2. 启动网页版游戏

```bash
cd game
PORT=8790 python3 server.py
# 打开 http://127.0.0.1:8790/
```

### 3. 启动布局查询服务

```bash
VIEW_HOST=0.0.0.0 VIEW_PORT=8787 python3 src/jq_view.py
# 打开 http://127.0.0.1:8787/?name=XXXXX
```

### 4. 启动采集器

```bash
STAGGER=12 python3 -u src/farm_v2.py \
  --n 3 --pre 20 --rounds 999 --db data/farm.db
```

---

## 协议要点

详见 `PROTOCOL.md`。核心：

```
帧格式：[u32 len][u16 cmd][data]
握手：  C>S [u32=5][u16=0x0001][9e 00 01]
        S>C [u32=42][u16=0x0102][payload 40B]
加密：  cipher[i] = plain[i] ^ key[i%4]
```

关键命令字：

| cmd | 含义 |
|---|---|
| `0x0001` | 登录握手 |
| `0x0005` | 进区 |
| `0x0008` | 走子 `[from, to]` |
| `0x000a` | 开始匹配 |
| `0x000b` | 提交布阵（30 字节）|
| `0x000f` | 认输 |
| `0x0105` | 游戏开始（首字节=阵营）|
| `0x0108` | 走子广播 `[from, to, code, flag]` |
| `0x0109` | 军旗暴露位置 |
| `0x010a` | 战斗开始 |
| `0x0120` | 结算（含双方布局）|

---

## 棋盘坐标

详见 `BOARD.md`。要点：

- **红方 0-29**，**蓝方 30-59**，坐标是绝对位置
- **行营**：红方 `#11 #13 #17 #21 #23`，蓝方 `#36 #38 #42 #46 #48`
- **走子**：红方原样，蓝方 `+30`

---

## 免责声明

本项目仅用于协议分析与学习。请勿用于任何违反服务条款的用途。使用者需自行承担所有责任。
