-- dsh-mem-recall / dsh-live-memory 用的记忆库
-- 默认路径 ~/.dsh/memory/global-memory.db，可用 DSH_MEM_DB 覆盖
CREATE TABLE IF NOT EXISTS msg (
  id   TEXT PRIMARY KEY,   -- sha1(sid|ts|text 前 200 字)
  sid  TEXT NOT NULL,      -- 会话 id
  role TEXT NOT NULL,      -- user / assistant
  ts   INTEGER NOT NULL,   -- 毫秒时间戳
  day  TEXT NOT NULL,      -- 2026-12-10
  text TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_msg_day ON msg(day);
CREATE INDEX IF NOT EXISTS idx_msg_sid ON msg(sid);
