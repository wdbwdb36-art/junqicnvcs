# 服务端部署说明

## 服务器
```
IP:   VPS_HOST   （主机名 YOUR_VPS_HOSTNAME，Debian 12）
用户: root
密钥: ~/.ssh/YOUR_KEY
端口: 8360（网页服务）
```

## 部署
```bash
cd versions/v1
./deploy.sh VPS_HOST 8360
```

或手动：
```bash
ssh -i ~/.ssh/YOUR_KEY root@VPS_HOST "mkdir -p /root/jq/{src,data,logs}"
scp -i ~/.ssh/YOUR_KEY src/jq_view.py src/farm_v2.py root@VPS_HOST:/root/jq/src/
scp -i ~/.ssh/YOUR_KEY data/farm.db root@VPS_HOST:/root/jq/data/
ssh -i ~/.ssh/YOUR_KEY root@VPS_HOST \
  "cd /root/jq && PORT=8360 nohup python3 src/jq_view.py > logs/view.log 2>&1 &"
```

## 服务端需要的环境
- Python 3.7+（标准库即可，**无需第三方依赖**）
- `jq_view.py` 只用 `http.server`、`sqlite3`、`json`、`urllib.parse`

## 端口
- `jq_view.py` 里读取环境变量 `PORT`，默认 8787
- 部署到服务器时传 `PORT=8360`

## 采集器在服务器跑（可选）
```bash
ssh -i ~/.ssh/YOUR_KEY root@VPS_HOST
cd /root/jq
STAGGER=10 nohup python3 src/farm_v2.py --n 20 --pre 20 --rounds 5 --db data/farm.db > logs/farm.log 2>&1 &
```
注意：`farm_v2.py` 的日志会 POST 到 `http://127.0.0.1:8787/api/log`，
在服务器上需要把 `LOG_API` 改成 `http://127.0.0.1:8360/api/log`。

## 已知问题
- `VPS_HOST_ALT` 的 SSH 密钥认证被拒（`Permission denied`）
- `VPS_HOST` 可用（`whoami` 返回 `root`）
