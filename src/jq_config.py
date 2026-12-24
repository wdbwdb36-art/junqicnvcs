# -*- coding: utf-8 -*-
"""统一配置加载：项目根目录的 config.json（可用环境变量 JQ_CONFIG 覆盖路径）"""
import json, os
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CFG_PATH = os.environ.get("JQ_CONFIG") or os.path.join(BASE, "config.json")
try:
    with open(CFG_PATH, encoding="utf-8") as f:
        CFG = json.load(f)
except Exception:
    CFG = {}
