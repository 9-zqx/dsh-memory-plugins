#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从全局记忆库（global-memory.db）按关键词捞相关片段，给 dsh-mem-recall 用。

用法：python recall.py <用户这句话> [当前会话 id] [最多几条]
输出：JSON 数组 [{day,sid,role,text}]。只读库，不写。
"""
import io
import os
import json
import re
import sqlite3
import sys
import datetime

DB = os.environ.get("DSH_MEM_DB") or os.path.join(os.path.expanduser("~"), ".dsh", "memory", "global-memory.db")
# 弱兜底：没命中时把最近三天的话塞几条进去。11-26 实测它会把我自己刚说的话、
# 甚至“最近聊到的事”这种元消息又塞回上下文，越滚越怪，默认关掉。
WEAK_FALLBACK = False

# 整句搜是搜不着的（LIKE 只认连续子串），所以切 bigram。
# 这些单个字/虚词组成的 bigram 不拿来搜，捞回来全是噪音。
STOP = set(
    "的了是吗呢吧我你他她它这那个有没在就都也还和跟把被给让是要会不会能可"
    "什么怎么样为什么因为所以如果但是然后现在一个时候知道觉得想说过对错好"
    "来上去做看又再然后吧啊呀嘛哦嗯"
)
NOISE = (
    "（过程纪律提醒）",
    "<system-reminder",
    "Current runtime context",
    "Time sampled",
    "MNEMON RUNTIME",
    "[dsh-",
    "The user changed the approval policy",
    # 2026-11-30：我们自己贴进去的回放块，不能再被当成「他以前说过的话」捞回来。
    "[记忆回放",
)


def pick_grams(text):
    """均匀隔着取 4~6 个 bigram，别只取句首。"""
    if len(text) < 2:
        return []
    if len(text) < 8:
        positions = [0]
    else:
        step = max(1, (len(text) - 1) // 6)
        positions = list(range(0, len(text) - 1, step))[:6]
    grams = []
    for i in positions:
        gram = text[i:i + 2]
        if len(gram) < 2 or gram in grams:
            continue
        if all(ch in STOP for ch in gram):
            continue
        grams.append(gram)
    return grams


def main():
    out = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

    query = sys.argv[1] if len(sys.argv) > 1 else ""
    sid = sys.argv[2] if len(sys.argv) > 2 else ""
    try:
        limit = int(sys.argv[3]) if len(sys.argv) > 3 else 6
    except ValueError:
        limit = 6
    limit = max(1, min(limit, 10))

    text = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]+", "", query or "")
    grams = pick_grams(text)
    if not grams:
        print("[]", file=out)
        return

    try:
        con = sqlite3.connect(DB)
        con.row_factory = sqlite3.Row
        total = con.execute("SELECT COUNT(*) FROM msg").fetchone()[0] or 0
        # 太常见的碎片（“记得”“自己”“东西”）拿去找全是噪音，先按出现次数筛掉。
        limit_df = max(60, int(total * 0.012))
        useful = []
        for gram in grams:
            n = con.execute("SELECT COUNT(*) FROM msg WHERE text LIKE ?", ("%" + gram + "%",)).fetchone()[0]
            if n <= limit_df:
                useful.append(gram)
        grams = useful
        if not grams:
            print("[]", file=out)
            return
        where = " OR ".join(["text LIKE ?"] * len(grams))
        rows = con.execute(
            "SELECT day, sid, role, ts, text FROM msg WHERE (" + where
            + ") AND text NOT LIKE '[记忆回放%' ORDER BY ts DESC LIMIT 400",
            ["%" + g + "%" for g in grams],
        ).fetchall()
        con.close()
    except Exception:
        print("[]", file=out)
        return

    # 当前这场自己的话不拿来“回放”，否则等于把刚才说的话再塞回去。
    cur = (sid or "")
    cur = cur[len("session-"):] if cur.startswith("session-") else cur
    cur = cur[len("srv-"):] if cur.startswith("srv-") else cur
    cur = cur[:8]

    hits = []
    seen = set()
    for row in rows:
        body = row["text"] or ""
        if len(body) < 8:
            continue
        row_sid = row["sid"] or ""
        row_sid = row_sid[len("session-"):] if row_sid.startswith("session-") else row_sid
        row_sid = row_sid[len("srv-"):] if row_sid.startswith("srv-") else row_sid
        if cur and row_sid.startswith(cur):
            continue
        if any(bad in body for bad in NOISE):
            continue
        key = body[:60]
        if key in seen:
            continue
        seen.add(key)
        score = sum(1 for gram in grams if gram in body)
        hits.append((score, row["day"] or "", row["sid"] or "", row["role"] or "", body))

    # 一句长话只被一个碎片擦到，多半是“记得”“那个”这类杂音；不够两条就当没命中。
    if len(grams) >= 3 and (not hits or hits[0][0] < 2):
        hits = []

    # 命中词多的优先，同分按日期新的优先
    hits.sort(key=lambda x: x[1], reverse=True)
    hits.sort(key=lambda x: -x[0])
    picked = hits[:limit]

    result = [
        {"day": day, "sid": sid8, "role": role, "text": body[:120], "weak": False}
        for score, day, sid8, role, body in picked
    ]

    # 一句太笼统的话（“上次那个事弄完没”）切出来的多半是虚词，捞不着正经命中。
    # 那就退一步：把最近两三天说过的话带几条过去，至少能接上话头。
    if WEAK_FALLBACK and not result:
        try:
            con = sqlite3.connect(DB)
            con.row_factory = sqlite3.Row
            since = (datetime.date.today() - datetime.timedelta(days=3)).isoformat()
            rows = con.execute(
                "SELECT day, sid, role, ts, text FROM msg WHERE day >= ? ORDER BY ts DESC LIMIT 200",
                (since,),
            ).fetchall()
            con.close()
        except Exception:
            rows = []
        seen = set()
        for row in rows:
            body = row["text"] or ""
            if len(body) < 8 or any(bad in body for bad in NOISE):
                continue
            row_sid = row["sid"] or ""
            for prefix in ("session-", "srv-"):
                if row_sid.startswith(prefix):
                    row_sid = row_sid[len(prefix):]
            if cur and row_sid.startswith(cur):
                continue
            key = body[:60]
            if key in seen:
                continue
            seen.add(key)
            result.append({
                "day": row["day"] or "",
                "sid": row["sid"] or "",
                "role": row["role"] or "",
                "text": body[:120],
                "weak": True,
            })
            if len(result) >= min(limit, 3):
                break

    print(json.dumps(result, ensure_ascii=False), file=out)


if __name__ == "__main__":
    main()
