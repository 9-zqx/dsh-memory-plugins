#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把本机 DSH 的会话存档灌进 dsh-mem-recall 的记忆库。

用法：
    python import_dsh_sessions.py [--dsh-home ~/.dsh] [--db ~/.dsh/memory/global-memory.db]
                                  [--include-subagent]

会话存档在 <dsh-home>/sessions/<workspace>/<session>/session.v4.jsonl.zstd，
每个文件是多帧 zstd，必须 read_across_frames=True 才能一次解完。
依赖：pip install zstandard
"""
import argparse
import hashlib
import io
import json
import os
import sys
import time

try:
    import zstandard
except ImportError:
    sys.exit("需要 zstandard：pip install zstandard")

INJECT_PREFIX = (
    "<system-reminder",
    "[记忆回放",
    "[Compressed conversation section]",
    "（过程纪律提醒）",
    "(过程纪律提醒)",
    "Time sampled while preparing",
    "Browser time zone",
)


def text_of(message):
    if not isinstance(message, dict):
        return ""
    parts = message.get("content")
    if not isinstance(parts, list):
        return ""
    out = []
    for p in parts:
        if isinstance(p, dict) and p.get("type") == "text" and isinstance(p.get("text"), str):
            out.append(p["text"])
    return " ".join(" ".join(x.split()) for x in out).strip()


def walk_sessions(root):
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            if name.startswith("session") and name.endswith(".zstd"):
                yield os.path.join(dirpath, name)


def read_events(path):
    with open(path, "rb") as f:
        dctx = zstandard.ZstdDecompressor()
        with dctx.stream_reader(f, read_across_frames=True) as r:
            text = io.TextIOWrapper(r, encoding="utf-8", errors="replace")
            for line in text:
                line = line.strip()
                if not line:
                    continue
                try:
                    yield json.loads(line)
                except json.JSONDecodeError:
                    continue


def main():
    ap = argparse.ArgumentParser()
    home = os.environ.get("DSH_HOME") or os.path.join(os.path.expanduser("~"), ".dsh")
    ap.add_argument("--dsh-home", default=home)
    ap.add_argument("--db", default=os.environ.get("DSH_MEM_DB") or os.path.join(home, "memory", "global-memory.db"))
    ap.add_argument("--include-subagent", action="store_true")
    args = ap.parse_args()

    sessions = os.path.join(args.dsh_home, "sessions")
    if not os.path.isdir(sessions):
        sys.exit("找不到会话目录：" + sessions)

    os.makedirs(os.path.dirname(os.path.abspath(args.db)), exist_ok=True)
    import sqlite3

    con = sqlite3.connect(args.db)
    con.execute(
        """CREATE TABLE IF NOT EXISTS msg (
             id TEXT PRIMARY KEY, sid TEXT NOT NULL, role TEXT NOT NULL,
             ts INTEGER NOT NULL, day TEXT NOT NULL, text TEXT NOT NULL)"""
    )
    con.execute("CREATE INDEX IF NOT EXISTS idx_msg_day ON msg(day)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_msg_sid ON msg(sid)")

    rows = 0
    skipped = 0
    for path in walk_sessions(sessions):
        sid = os.path.basename(os.path.dirname(path))
        for ev in read_events(path):
            t = ev.get("type")
            if t not in ("user/message", "assistant/message"):
                continue
            data = ev.get("data") or {}
            if not args.include_subagent:
                src = data.get("source") or {}
                if src.get("kind") == "subagent":
                    continue
            msg = data.get("message") or data
            text = text_of(msg)
            if not text or len(text) < 2:
                continue
            if any(text.startswith(p) for p in INJECT_PREFIX):
                skipped += 1
                continue
            ts = int(ev.get("time") or ev.get("ts") or time.time() * 1000)
            day = time.strftime("%Y-%m-%d", time.localtime(ts / 1000))
            role = "user" if t == "user/message" else "assistant"
            mid = hashlib.sha1(("%s|%s|%s" % (sid, ts, text[:200])).encode("utf-8")).hexdigest()
            con.execute(
                "INSERT OR IGNORE INTO msg(id,sid,role,ts,day,text) VALUES (?,?,?,?,?,?)",
                (mid, sid, role, ts, day, text[:4000]),
            )
            rows += 1
    con.commit()
    total = con.execute("SELECT COUNT(*) FROM msg").fetchone()[0]
    print("导入 %d 条，跳过注入 %d 条，库共 %d 条" % (rows, skipped, total))


if __name__ == "__main__":
    main()
