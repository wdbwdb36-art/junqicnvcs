# 军棋协议研究与网页版（v2.1 · 脱敏版）

> 本项目为逆向学习与协议研究用途。所有服务器地址、账号、密钥均已替换为占位符。
>
> **v2.1 更新**：配置抽出到 `config.json`（示例 `config.example.json`）；采集器移除“同步服务器”逻辑，只推本地；双人采集器支持 SOCKS5 代理；仓库附带数据库快照 `data/farm.db.gz`。

> **AI 安装本程序**（直接复制下面这段发给 AI）：
>
> ```text
> 请帮我安装 https://github.com/wdbwdb36-art/junqicnvcs 项目，安装前请阅读 AI-install.md ，安装完毕释放3个两国军棋采集员，释放一个四国V2采集员，均不使用代理。
> ```
>
> **注意**：如果打算释放 9 个四国 V1 采集员，记得购买 socks5 代理，再把 API 文档和 key 交给 AI，让它为你更改代码以后再提交。本项目直接接入的 <https://proxy-seller.com/>，想释放四国 V1 采集员请到该网站购买 1GB 流量，然后把 API key 给 AI，让它为你释放 9 个 V1 四国采集员。

---

---

## 效果预览

### 对局主界面

![对局主界面](docs/screenshots/02-ui.png)

**顶部控制区**
- **登录 / 进区 / 准备 / 换桌 / 布阵 / 认输** —— 完整对局流程
- **阵营标识**：红方（先手）/ 蓝方（后手）
- **状态机**：`in_room` → `matching` → `laying_out` → `playing` → `settled`
- **房间玩家**：显示当前对手，**农场里有该对手棋谱时显示为绿色粗体**
- **勾选开关**：☐ 非炸弹　☐ 非地雷　☐ 作弊

### 对局棋盘

![对局棋盘](docs/screenshots/01-board.png)

**双棋盘合一，上方对手、下方自己**

| 特性 | 说明 |
|---|---|
| **阵营外框** | 我方红框 / 对手蓝框（自己蓝方时反之），一眼辨认 |
| **行营标记** | 绿色圆圈，位置按军棋规则固定 |
| **未知棋子** | 对手未揭示的棋子显示「未知」 |
| **作弊标签** | 右上角 8px 粉色小字：`司 军 师 旅 团 营 连 排 工 炸 地 旗` |
| **非炸弹标记** | 粉色外框，标记已确认不是炸弹的棋子 |
| **非地雷标记** | 灰色外框，标记已确认不是地雷的棋子 |
| **标签跟随** | 所有标记随棋子移动，不留在原地 |

**棋力推断**：我方棋子撞死对方后，自动标记对方棋子的等级（如「排长+」表示比排长强一级），多次撞击只保留更强的信息。

### 农场数据查询

![农场玩家列表](docs/screenshots/03-farm-list.png)

**采集到的对手列表**：局数、最近采集时间、逃跑率统计。

![兵种概率推断](docs/screenshots/04-probability.png)

**各位置兵种概率**：基于多局布局统计，推断对手某个位置最可能放什么棋子。
**历史布局**：按时间倒序展示该对手的所有布阵记录，可对比找出固定习惯。

### 对局结算与事件日志

![结算与日志](docs/screenshots/05-settle.png)

**结算区**
- 双方昵称与积分
- **双方完整布局**（30 格数字，可直接导入分析）

**分栏日志**
- **左栏「事件」**：登录、匹配、布阵、走子、结算等业务事件
- **右栏「心跳 / 杂项」**：`0x0106` 玩家列表、`0x0107` 心跳等噪声帧，不干扰主流程

---

## 核心功能总览

| 模块 | 能力 |
|---|---|
| **协议层** | 完整实现握手、密钥协商、XOR 加密、30+ 命令字 |
| **对局** | 游客登录、进区、匹配、布阵、走子、认输、结算 |
| **棋盘渲染** | 双棋盘、180° 视角处理、行营标记、阵营外框 |
| **对手建模** | 未知揭示、棋力推断、非炸弹/非地雷标记 |
| **数据采集** | 多账号并发、自动匹配、结算解析、布局入库 |
| **数据查询** | 按对手昵称检索、兵种概率统计、历史布局对比 |
| **作弊功能** | 读取农场棋谱，在对手棋子上直接标注身份 |

## 目录结构

```
v2/
├── PROTOCOL.md          军棋 TCP 协议完整规范
├── RULES.md             游戏规则
├── BOARD.md             棋盘坐标权威定义
├── README.md            本文件
├── service.md           部署说明（含占位符）
├── deploy.sh            一键部署脚本
├── config.example.json  ★ 配置样例（复制为 config.json 再填真实值；config.json 不提交）
├── game/                ★ 网页版游戏（代理真实服务器，固定布局、不可手动布阵）
│   ├── proto.py         协议层
│   ├── server.py        HTTP 服务（默认 8790）
│   └── index.html       前端
├── gameweb/             早期网页版（SSE 版，带手动布阵编辑器，保留作参考）
├── src/
│   ├── jq_config.py     配置加载器（读根目录 config.json）
│   ├── farm_v2.py       双人采集器（支持 SOCKS5 代理，只推本地）
│   ├── jq_view.py       布局查询 + 日志 + 四国新前端（/siguo = /siguov2）
│   ├── siguo_farm.py    四国 V1 采集器（只挂机，队列锁/轮换/代理）
│   ├── siguo_farm_v2.py 四国 V2 采集器（主动走子+投降，暂不更新）
│   ├── siguo_parse.py   四国协议解析
│   ├── siguo_login.py / siguo_sessions.py 登录验证 / 会话样本
│   └── legacy/          早期脚本
└── data/
    └── farm.db.gz       ★ 数据库快照（gunzip 后为 data/farm.db）
```

---

## 快速开始

### 1. 配置

把根目录的 `config.example.json` 复制成 `config.json` 并填入真实值（服务器地址、账号、代理等）；`config.json` 含凭据，不要提交到仓库（已在 `.gitignore` 中忽略）。所有脚本都会读它。

也可以保留环境变量覆盖（`VIEW_HOST/VIEW_PORT`、`SIGUO_NICK`、`FARM_API` 等），或设置 `JQ_CONFIG` 指向其他配置文件。

### 1b. 数据库

仓库带 `data/farm.db.gz` 快照：

```bash
gunzip -c data/farm.db.gz > data/farm.db
```

（或直接 `gunzip data/farm.db.gz`）。没有快照时首次运行会自动建空库。

### 2. 配置目标服务器（网页版游戏用）

编辑 `game/proto.py`：

```python
SERVER = ("YOUR_SERVER_HOST", 8500)     # ← 改成你的目标
```

或使用环境变量：

```bash
export JQ_SERVER="YOUR_SERVER_HOST:8500"
```

### 3. 启动网页版游戏

```bash
cd game
PORT=8790 python3 server.py
# 打开 http://127.0.0.1:8790/
```

### 4. 启动布局查询服务

```bash
VIEW_HOST=0.0.0.0 VIEW_PORT=8787 python3 src/jq_view.py
# 打开 http://127.0.0.1:8787/?name=XXXXX
```

### 5. 启动采集器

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

---

## 四国军棋（2026-12-16 新增）

在双人军棋之外新增了四国军棋（2v2）的协议研究、采集器与前端。所有服务器地址、账号、密码、代理凭据、设备指纹已替换为占位符（`YOUR_*`）。

### 文件

| 文件 | 说明 |
|---|---|
| `src/siguo_farm.py` | 四国 V1 采集器（游客登录、flock 队列缓存锁、代理轮换、随机设备指纹、24h IP 避用）|
| `src/siguo_farm_v2.py` | 四国 V2 采集器（44401~44409，暂不更新）|
| `src/siguo_parse.py` | 四国协议解析（0x0116 终局布局、0x010A 座位、0x0110 明牌、0x0112 提示等）|
| `src/siguo_login.py` / `src/siguo_sessions.py` | 登录验证 / 会话样本抽取 |
| `src/jq_view.py` | 查询与日志服务；`/siguo`（新前端）与 `/siguov2` 相同 |
| `PROTOCOL-SIGUO.md` | 四国协议（握手、8 字节密钥流、登录 sign、终局 0x0116 布局解码）|
| `SIGUO-LOGIN-DIFFICULTY.md` / `SIGUO-LOGIN-SOLUTION.md` | 登录难点分析 / 解法 |
| `BOARD-AND-PIECES.md` | 棋盘与棋子坐标（含四国 17×17 十字棋盘）|
| `SIGUO-V2-FRONTEND.md` | 四国新前端业务逻辑 |

### 四国采集员 V1 vs V2（为什么开发 V2）

| 对比项 | 四国 V1 `src/siguo_farm.py` | 四国 V2 `src/siguo_farm_v2.py` |
|---|---|---|
| 账号段 | 88801~88809（预留号，入库时过滤掉它们的昵称/布局）| 44401~44409（固定号）|
| 进局行为 | **只挂机**：只发心跳，不发走子 → 每回合超时 → 5 次超时被系统自动认输（`0x0111` event=04）→ 留房间等 `0x0116` 终局 | **主动走子**：`0x010A` 拿座位 → `0x010D` 轮到自己 → `0x0008` 走子 → `0x010F` 走子确认 → 走满 6 步后下一回合发 `0x000C` 投降（event=03）→ 等 `0x0116` 终局 |
| 一局时长 | 长：靠超时推进，遇到真人更久 | 短：走 6 步就投降，结算快 |
| 队列协调 | flock 队列缓存锁（`data/siguo_queue.lock`），同一时刻只有一个采集员在队列，`0x0109` 开局释放 | 前期不启用队列锁 |
| 轮换保护 | 非 0–8 点队列占用超 3 分钟 → 全员 epoch+1，换 IP + 新设备指纹；丢弃的 IP 24h 内不复用；每次登录随机设备指纹 | 复用 V1 的代理/指纹/24h IP 历史模块，独立端口段 10100+、session `sgv2*` |
| 日志 | 汇总 `logs/siguo_farm.log` + DB 日志 | `logs/siguov2.log` |

**为什么开发 V2**：

1. **提速**：V1 只挂机，要等 5 次超时自动认输才能结束，一局时间长；V2 主动走满 6 步后投降，能更快拿到 `0x0116` 的完整布局。
2. **验证主动协议链路**：`0x0008` 走子、`0x010F` 走子广播确认、`0x010C/0x000C` 投降、`0x0111` event=03 这些都是 V1 挂机用不到的，V2 用来把这些命令打通。
3. **独立迭代**：V2 是独立脚本（只复用 V1 的协议/加密/解析函数），不动 V1 的采集逻辑，账号段/代理端口段/日志都分开，出问题互不影响。

> **注意**：V2 现在维护状态 = 暂不更新；四国前端（`/siguo`）和 V1 仍在用。V1 的 `0x0116` 全量 HEX 日志、预留号过滤、`remote` 双推等改动 V2 通过继承/复用自动享有（日志除外）。

### 四国前端

- `/siguo`（或 `/siguov2`）→ 已采集玩家列表；点进 `/siguo?name=NNNNN`
- 预览页：最近一局 / 最近第二局 / 最近第三局 / 最常用 标签切换；敌人的开黑队友一键导入或 5 位数字手动输入；「我们的队友」单独导入到棋盘对面
- 方向映射、导入规则、渲染颜色见 `SIGUO-V2-FRONTEND.md`

### 采集器：代理与入库开关

- 四国 V1/V2 支持 SOCKS5 住宅代理：`SIGUO_PROXY_HOST / SIGUO_PROXY_ACCOUNT / SIGUO_PROXY_PASS`；每次登录随机生成设备指纹；flock 队列缓存保证同一时刻只有一个采集员在队列（收到 0x0109 释放）；非 0–8 点队列占用超 3 分钟 → 全体轮换 IP/指纹；用过的出口 IP 24h 内不复用
- 双人 `src/farm_v2.py` 也支持 SOCKS5：`FARM_PROXY_HOST / FARM_PROXY_PORT / FARM_PROXY_PORTS / FARM_PROXY_USER / FARM_PROXY_PASS`（`FARM_PROXY_PORTS="p1,p2,p3"` 按线程分配端口）
- 入库默认走**本地** `http://127.0.0.1:8787`（双人 `/api/ingest`、四国 `/api/siguo/ingest`）；启动参数加 `remote`（或 `--remote`，或环境变量 `FARM_REMOTE=1` / `SIGUO_REMOTE=1`）则**本地 + 远程服务器双推**（占位符 `YOUR_REMOTE_HOST:8787`）

### 启动示例

```bash
# 四国 V1（走代理，默认只推本地；末尾加 remote 则双推）
SIGUO_PROXY_HOST=YOUR_PROXY_HOST SIGUO_PROXY_ACCOUNT=YOUR_PROXY_LOGIN SIGUO_PROXY_PASS=YOUR_PROXY_PASS \
  SIGUO_NICK="棋手 88801" python3 src/siguo_farm.py --guest remote

# 双人 3 个（代理 + 本地单推）
FARM_API=http://127.0.0.1:8787/api/ingest FARM_PROXY_HOST=YOUR_PROXY_HOST \
  FARM_PROXY_PORTS="10250,10251,10252" FARM_PROXY_USER=YOUR_PROXY_LOGIN FARM_PROXY_PASS=YOUR_PROXY_PASS \
  python3 -u src/farm_v2.py --n 3 --pre 20 --rounds 999999 --db data/farm.db
```

运行前把 `HOST`、`ACCOUNT` / `PASSWORD`、`SIGUO_PROXY_*`、`FARM_PROXY_*`、`YOUR_REMOTE_HOST` 等占位符替换为实际值。
