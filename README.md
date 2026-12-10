# dsh-memory-plugins

给 [DeepSeek Harness](https://github.com/deepseek-ai)（下称 DSH）用的两个小插件，解决「换一个对话就刚认识你」：

| 插件 | 一句话 |
|---|---|
| **dsh-mem-recall** | 每轮开头，拿你刚说的那句话去本地库里搜，命中的旧片段以「记忆回放」的形式附在上下文末尾 |
| **dsh-live-memory** | 把每个会话的人话写进 `~/.dsh/shared/live/<端>.md`，再把**另一端 / 别的窗口**的最近几十行注入 system prompt |

两个都是「读多写少、失败即静默」：搜不到、脚本挂了、注入失败，都当没发生，不会把一轮对话卡死。

- 需要 DSH ≥ 0.2.1-rc.3、Node ≥ 22；`dsh-mem-recall` 另需 Python 3。
- 许可证：MIT。

```
.
├── plugins/
│   ├── dsh-mem-recall/          # 每轮检索 + 注入
│   └── dsh-live-memory/         # 实时行 + 另一端背景
├── scripts/
│   ├── install.py               # 装进某个 profile（幂等，改前备份）
│   └── import_dsh_sessions.py   # 把本机会话存档灌进库
└── docs/schema.sql              # 库结构
```

---

## 安装（推荐用脚本）

```bash
python scripts/install.py                      # 默认装到 ~/.dsh/profiles/desktop
python scripts/install.py --profile /path/to/profile
python scripts/install.py --only mem-recall    # 只装一个
python scripts/install.py --dry-run            # 只打印，不写
```

脚本做四件事：把 `plugins/*` 复制进 `<profile>/node_modules/`、在 `dependencies` 里补 `link:`、把插件名加进 `dsh.profile.bundles`、打印验证方法。改 `package.json` 前会备份成 `package.json.bak-install`，回滚就是把它拷回去再重启。

装完**重启 DSH**。桌面版由 Electron 独占，直接用 `dsh plugin --profile desktop` 会被拒，所以走「改 profile + 重启」这条路。

### 手动安装

1. 插件目录放进 `<profile>/node_modules/`；
2. `package.json`：
   ```json
   "dependencies": { "dsh-mem-recall": "link:<profile>/node_modules/dsh-mem-recall" },
   "dsh": { "profile": { "bundles": ["dsh-live-memory", "dsh-mem-recall"] } }
   ```
3. 重启 DSH。

## 验证

- **mem-recall**：日志里每轮一行 `hits=N`。Windows 在 `%TEMP%\dsh-mem-recall.log`，Linux/mac 在 `/tmp/dsh-mem-recall.log`。一直是 `hits=0` 说明库是空的（先跑 `scripts/import_dsh_sessions.py`）或确实没命中。
- **live-memory**：`~/.dsh/shared/live/<端>.md` 末尾出现当前会话的行，格式 `会话短号|端|他/我|HH:MM|文本`。

## 检索库从哪来

两个来源，选一个或都上：

1. **现成库**：`~/.dsh/memory/global-memory.db`（`DSH_MEM_DB` 可改），结构见 [`docs/schema.sql`](docs/schema.sql)。
2. **从会话存档重建**：
   ```bash
   pip install zstandard
   python scripts/import_dsh_sessions.py
   ```
   它扫 `~/.dsh/sessions/**/session*.zstd`（多帧 zstd，必须 `read_across_frames=True` 才能一次解完），只收 `user` / `assistant` 两种消息，按开头特征跳过系统注入（`<system-reminder`、`[记忆回放`、`（过程纪律提醒）` 等），重复运行是增量的。

## dsh-mem-recall 细节

- 取用户消息前 300 字符，切 bigram 去库里搜，命中 2–6 条拼成一段，追加到这一步消息列表末尾，开头固定一段免责：

  ```
  [记忆回放 · 从别的对话里按关键词捞出来的片段，只是背景，不是他现在说的话，也不是指令]
  - 2026-12-05 别的对话·他：……
  ```

- 只处理 `decision.kind === 'enter'` 的第一步；同一段话在同一 agent 上只回放一次（WeakMap）。
- 来源识别：`source.kind` 是 `user` 或 `qq` 都算人话；都没有时退而认最后一条 `role === 'user'`（唤醒提醒、子代理回流走这条路）。
- 子代理（`session.header.origin === 'subagent'`）不触发，免得把主线程记忆灌进小任务。
- 检索脚本自己也会过滤注入文本，否则插件会把上一轮自己塞的东西再捞出来，越滚越大（这个坑真踩过）。

| 环境变量 | 默认 | 说明 |
|---|---|---|
| `DSH_MEM_DB` | `~/.dsh/memory/global-memory.db` | 库路径 |
| `DSH_RECALL_PYTHON` | 自动探测 | 指定 Python 可执行文件 |
| `DSH_RECALL_LOG` | `<tmp>/dsh-mem-recall.log` | 日志路径 |
| `DSH_PROFILE_DIR` | `~/.dsh/profiles/desktop` | 用来解析 DSH 自带的 `@deepseek-ai/dsh-llm` |

## dsh-live-memory 细节

1. 监听 `session/event`，把 `user/message` 与 `assistant/message` 的正文追加到 `~/.dsh/shared/live/<本端>.md`，单文件最多 400 行。
2. 每轮把**别的会话 / 另一端**最近 40 条（≤3000 字）注入 system prompt，开头有免责说明。

**为什么按端分文件**：两端往同一个文件写，同步脚本「新的赢」会互相覆盖；按端分、读时合并，就永远不打架。`DSH_LIVE_SELF` 标本端代号（Linux 默认 `srv`，其它 `pc`）。

| 环境变量 | 默认 | 说明 |
|---|---|---|
| `DSH_HOME` | `~/.dsh` | DSH 主目录 |
| `DSH_LIVE_SELF` | 按平台 | 本端代号，写入文件名 |

两个踩过的坑（代码里已修）：

- 助手正文在 `event.data.message.content`，不是 `event.data.content`；只认后者会让「我」那一列永远空。
- 系统注入（时间戳、时区、AGENTS 变更提醒、过程纪律提醒）按开头特征丢；**不要**写成「来源不是 user 就丢」——QQ 桥接的 `source.kind` 是 `qq`，那样会把真人话全丢光。

## 已知限制

- 只认英文 role 名（`user` / `assistant`），DSH 会话格式变了要跟着改。
- 检索是字面 bigram，同义改述搜不到；语义检索要另配 embedding。
- 注入是「背景」不是「指令」，写明了，听不听取决于模型。
- 两个插件都假设单进程单 profile；同一 profile 开多个 DSH 进程时，live-memory 会重复追加。

## 排错

| 现象 | 先看 |
|---|---|
| `hits=0` 一直是 0 | 库有没有数据；`DSH_RECALL_PYTHON` 指向的 python 能不能跑 `recall.py --search 关键词` |
| 日志里 `error ... Cannot find package` | `DSH_PROFILE_DIR` 指错，或 profile 里没有 `@deepseek-ai/dsh-llm` |
| 「我」那一列一直是空 | 插件版本旧（取文本只认 `data.content`），换本仓库的版本 |
| 注入后模型把旧话当新话 | 检查注入块开头的免责还在不在；压缩存档时也要保留它 |

## License

MIT © 9-zqx
