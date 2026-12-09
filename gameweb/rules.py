#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
军棋规则层（gameweb）
=====================
负责：棋子定义、布阵校验、走子合法性、吃子预判、随机布阵。
坐标一律用绝对坐标 abs = row*5 + col（0..59），红方 0..29 / 蓝方 30..59，
与服务器下发的 0x0108 [from, to] 完全一致。

棋盘（绝对行）：
    row0  ┐
    row1  │ 红方大本营 / 地雷区（本地行 5..1）
    row2  │ 行营在 abs 11,13,17,21,23
    row3  │
    row4  │
    row5  ┘ 红方前线
    ---------- 中线（row5 ↔ row6 上下相邻）
    row6  ┐ 蓝方前线
    row7  │ 行营在 abs 36,38,42,46,48
    row8  │
    row9  │
    row10 │
    row11 ┘ 蓝方大本营 / 地雷区
"""
import copy
import random

# 棋子编码
EMPTY, SILING, JUNZHANG, SHIZHANG, LVZHANG, TUANZHANG = 0, 1, 2, 3, 4, 5
YINGZHANG, LIANZHANG, PAIZHANG, GONGBING, ZHADAN, DILEI, JUNQI = 6, 7, 8, 9, 10, 11, 12

NAMES = {0: "空", 1: "司令", 2: "军长", 3: "师长", 4: "旅长", 5: "团长", 6: "营长",
         7: "连长", 8: "排长", 9: "工兵", 10: "炸弹", 11: "地雷", 12: "军旗"}

# 等级（军旗/地雷/炸弹不参与等级比较）
LEVEL = {1: 12, 2: 11, 3: 10, 4: 9, 5: 8, 6: 7, 7: 6, 8: 5, 9: 4}

# 每种棋子的数量
COUNTS = {1: 1, 2: 1, 3: 2, 4: 2, 5: 2, 6: 2, 7: 3, 8: 3, 9: 3, 10: 2, 11: 3, 12: 1}

# 行营（绝对坐标）：红方 abs 11,13,17,21,23；蓝方 abs 36,38,42,46,48
CAMPS = {11, 13, 17, 21, 23, 36, 38, 42, 46, 48}

# 本地坐标下的行营（两方一致）
LOCAL_CAMPS = {6, 8, 12, 16, 18}

# 采集手签名布局（本地坐标，行0=前线）
DEFAULT_LAYOUT = [9, 8, 9, 8, 9,
                  10, 0, 3, 0, 1,
                  2, 10, 0, 7, 5,
                  4, 0, 6, 0, 7,
                  6, 3, 4, 5, 11,
                  11, 12, 11, 8, 7]


# ---------------------------------------------------------------- 布阵
def validate_layout(lay):
    """返回 (ok, msg)。lay 为 30 个本地坐标的值"""
    if not isinstance(lay, (list, tuple)) or len(lay) != 30:
        return False, "布局必须是 30 格"
    lay = [int(v) for v in lay]
    for v in lay:
        if v < 0 or v > 12:
            return False, "存在非法棋子编码 %d" % v
    cnt = {}
    for v in lay:
        if v:
            cnt[v] = cnt.get(v, 0) + 1
    for piece, n in COUNTS.items():
        if cnt.get(piece, 0) != n:
            return False, "%s 数量应为 %d，实际 %d" % (NAMES[piece], n, cnt.get(piece, 0))
    for i in LOCAL_CAMPS:
        if lay[i] != 0:
            return False, "行营（第 %d 格）开局必须为空" % i
    if 12 not in lay[25:30]:
        return False, "军旗必须放在底线（第 6 行）"
    for i in range(0, 20):
        if lay[i] == 11:
            return False, "地雷只能放在最后两行"
    for i in range(0, 5):
        if lay[i] == 10:
            return False, "炸弹不能放在第一行（前线）"
    return True, "ok"


def random_layout(rng=None):
    """随机生成一个合法布局（本地坐标）"""
    rng = rng or random.Random()
    cells = [i for i in range(30) if i not in LOCAL_CAMPS]
    for _ in range(200):
        lay = [0] * 30
        bag = []
        for piece, n in COUNTS.items():
            bag += [piece] * n
        rng.shuffle(bag)
        # 军旗先放到最后一行的随机格
        flag_pos = rng.choice([i for i in cells if i >= 25])
        lay[flag_pos] = 12
        rest = [i for i in cells if lay[i] == 0]
        rng.shuffle(rest)
        ok = True
        mines = [i for i in rest if i >= 20][:3]
        if len(mines) < 3:
            continue
        for i in mines:
            lay[i] = 11
        rest = [i for i in cells if lay[i] == 0]
        bombs = [i for i in rest if i >= 5][:2]
        if len(bombs) < 2:
            continue
        for i in bombs:
            lay[i] = 10
        rest = [i for i in cells if lay[i] == 0]
        others = [p for p in bag if p not in (10, 11, 12)]
        if len(rest) != len(others):
            continue
        rng.shuffle(others)
        for i, p in zip(rest, others):
            lay[i] = p
        if validate_layout(lay)[0]:
            return lay
    return list(DEFAULT_LAYOUT)


# ---------------------------------------------------------------- 走子
def is_camp(abs_idx):
    return abs_idx in CAMPS


def path_clear(board_occ, a, b):
    """同一行/列中间格是否全空。board_occ: set(abs) 被占用的格"""
    ra, ca = divmod(a, 5)
    rb, cb = divmod(b, 5)
    if ra == rb:
        step = 1 if cb > ca else -1
        for c in range(ca + step, cb, step):
            if ra * 5 + c in board_occ:
                return False
        return True
    if ca == cb:
        step = 1 if rb > ra else -1
        for r in range(ra + step, rb, step):
            if r * 5 + ca in board_occ:
                return False
        return True
    return False


def legal_moves(board, abs_from, my_abs, enemy_abs, my_team):
    """
    board: {abs: piece} 已知的棋盘（我方棋子 + 敌方已知格）
    abs_from: 起点（绝对坐标）
    my_abs / enemy_abs: 我方/敌方占用的绝对坐标集合
    返回可走目标列表
    """
    piece = board.get(abs_from, 0)
    if piece in (0, DILEI, JUNQI):
        return []
    ra, ca = divmod(abs_from, 5)
    occ = set(my_abs) | set(enemy_abs)
    out = []
    for to in range(60):
        if to == abs_from:
            continue
        if to in my_abs:
            continue
        if to in CAMPS and to in enemy_abs:
            continue          # 行营内的棋子不可被吃
        rb, cb = divmod(to, 5)
        dr, dc = abs(rb - ra), abs(cb - ca)
        ok = False
        if (dr == 1 and dc == 0) or (dr == 0 and dc == 1):
            ok = True
        elif dr == 1 and dc == 1 and (is_camp(to) or is_camp(abs_from)):
            ok = True      # 行营斜线
        elif dr == 0 or dc == 0:
            ok = path_clear(occ - {abs_from}, abs_from, to)  # 铁路直行
        if ok:
            out.append(to)
    return out


def resolve_capture(attacker, defender):
    """吃子预判：返回 'win' 我方胜 / 'lose' 我方败 / 'both' 同归于尽 / 'flag' 吃军旗"""
    if defender == JUNQI:
        return "flag"
    if attacker == ZHADAN or defender == ZHADAN:
        return "both"
    if defender == DILEI:
        return "win" if attacker == GONGBING else "both"
    if defender == 0:
        return "win"
    a = LEVEL.get(attacker, 0)
    d = LEVEL.get(defender, 0)
    if a > d:
        return "win"
    if a < d:
        return "lose"
    return "both"


# ---------------------------------------------------------------- 展示
def board_view(team):
    """返回 12 行 × 5 列的绝对坐标表格（给前端画格子用）"""
    rows = []
    for r in range(12):
        rows.append([r * 5 + c for c in range(5)])
    return rows


def clone(lay):
    return copy.deepcopy(lay)
