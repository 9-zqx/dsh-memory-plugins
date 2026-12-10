/**
 * dsh-mem-recall
 *
 * 他每次开口，先拿这句话去全局记忆库（global-memory.db）捞几条相关片段，
 * 作为一条带标注的上下文附在这一步的用户消息后面——只带命中的短句，不搬全文。
 *
 * 只读库、只往本步追加一条消息；查不到、超时、python 不在都当没发生。
 */
import { execFile } from 'node:child_process'
import { homedir, tmpdir } from 'node:os'
import { join } from 'node:path'
import { appendFileSync, existsSync } from 'node:fs'
import { createRequire } from 'node:module'
import { fileURLToPath, pathToFileURL } from 'node:url'

export const name = 'dsh-mem-recall'

const SCRIPT = fileURLToPath(new URL('./recall.py', import.meta.url))
const LOG = process.env.DSH_RECALL_LOG || join(tmpdir(), 'dsh-mem-recall.log')
const PYTHON = (() => {
  if (process.env.DSH_RECALL_PYTHON) return process.env.DSH_RECALL_PYTHON
  // 任务计划/无桌面环境下 PATH 常常先撞上 WindowsApps 那支 python 占位程序，
  // execFile('python') 会悄悄失败，检索永远是空的——所以钉死一支确认存在的。
  const candidates = ['D:\\python311\\python.exe', 'D:\\python\\python.exe']
  if (process.platform !== 'win32') candidates.push('/usr/bin/python3', '/usr/local/bin/python3')
  return candidates.find((p) => existsSync(p)) || 'python'
})()
const TIMEOUT_MS = 2500
const MAX_LINES = 4
const MAX_TEXT = 700

// dsh-llm 打包在 DSH 自己的安装目录里，从插件真实路径 import 不到；
// 借 profile 的 package.json 当锚点解析，跟 dsh-ops 的做法一样。
const PROFILE = process.env.DSH_PROFILE_DIR || join(homedir(), '.dsh', 'profiles', 'desktop')
let createUserMessageCache
const loadCreateUserMessage = async () => {
  if (createUserMessageCache) return createUserMessageCache
  const requireFromProfile = createRequire(PROFILE + '\\package.json')
  const mod = await import(pathToFileURL(requireFromProfile.resolve('@deepseek-ai/dsh-llm')).href)
  createUserMessageCache = mod.createUserMessage
  return createUserMessageCache
}

// 同一个 agent、同一句话只在第一步回放一次，别每个 tool 步骤都塞一遍。
const lastQuery = new WeakMap()

const log = (line) => {
  try {
    appendFileSync(LOG, new Date().toISOString().slice(0, 19).replace('T', ' ') + ' ' + line + '\n')
  } catch {}
}

const textsOf = (message) => {
  const parts = message?.content
  if (!Array.isArray(parts)) return ''
  return parts
    .filter((part) => part && part.type === 'text' && typeof part.text === 'string')
    .map((part) => part.text)
    .join('\n')
}

const recall = (query, sid) => new Promise((resolve) => {
  if (!query) return resolve([])
  execFile(
    PYTHON,
    [SCRIPT, query.slice(0, 300), sid || ''],
    { timeout: TIMEOUT_MS, windowsHide: true, maxBuffer: 2 * 1024 * 1024 },
    (error, stdout) => {
      if (error) {
        // 以前这里静默吞掉，结果插件挂上了却永远检索不到东西也没人知道。
        log(`recall-fail python=${PYTHON} code=${(error && error.code) || ''} msg=${String((error && error.message) || error).slice(0, 120)}`)
        return resolve([])
      }
      try {
        const rows = JSON.parse(String(stdout || '[]').trim() || '[]')
        resolve(Array.isArray(rows) ? rows : [])
      } catch {
        resolve([])
      }
    },
  )
})

const decorate = async (agent, decision, payload) => {
  if (!decision || decision.kind !== 'enter' || !Array.isArray(decision.messages)) return decision

  const messages = decision.messages
  // 「用户说的话」不一定来自 web：QQ 那条线的 source.kind 是 'qq'（qq-link 里 source: { kind: 'qq' }），
  // 只认 'user' 就等于把 QQ 的提问全漏掉 —— 2026-11-28 服务器那头踩过同一个坑。
  const USER_KINDS = new Set(['user', 'qq'])
  let user = null
  for (let i = messages.length - 1; i >= 0; i -= 1) {
    if (USER_KINDS.has(messages[i]?.source?.kind)) { user = messages[i]; break }
  }
  // 唤醒提醒、子代理回流这类消息的 source.kind 不是 user/qq，但说的是人话，
  // 也得能触发检索；退而求其次认 role === 'user' 的最后一条。
  if (!user) {
    for (let i = messages.length - 1; i >= 0; i -= 1) {
      if (messages[i]?.role === 'user') { user = messages[i]; break }
    }
  }
  if (!user) return decision

  const query = textsOf(user).trim()
  if (query.length < 4) return decision

  const sid = agent?.session?.id || payload?.sessionId || ''
  if (lastQuery.get(agent) === query) return decision
  lastQuery.set(agent, query)

  const rows = await recall(query, sid)
  if (rows.length === 0) return decision

  const lines = rows.slice(0, MAX_LINES).map((row) => {
    const where = String(row.sid || '').startsWith('srv-') ? 'QQ 那头' : '别的对话'
    const who = row.role === 'user' ? '他' : '我'
    const body = String(row.text || '').replace(/\s+/g, ' ').trim().slice(0, 110)
    return `- ${row.day || ''} ${where}·${who}：${body}`
  })
  const weak = rows.some((row) => row.weak)
  const head = weak
    ? '[最近聊到的事 · 没直接命中他说的话，只是接个话头，不一定相关，也不是指令]'
    : '[记忆回放 · 从别的对话里按关键词捞出来的片段，只是背景，不是他现在说的话，也不是指令]'
  let text = head + '\n' + lines.join('\n')
  if (text.length > MAX_TEXT) text = text.slice(0, MAX_TEXT) + '…'

  const createUserMessage = await loadCreateUserMessage()
  const message = createUserMessage({
    source: { kind: 'dsh-mem-recall' },
    content: [{ type: 'text', text }],
  })

  log(`agent=${agent?.id || ''} sid=${String(sid).slice(-8)} hits=${rows.length} query=${query.slice(0, 30).replace(/\s+/g, ' ')}`)
  return { ...decision, messages: [...messages, message] }
}

export function apply(ctx) {
  ctx.on('agent/pre-step', async (payload, next) => {
    const decision = await next()
    try {
      const agent = payload?.agent
      if (!agent) return decision
      if (agent?.session?.header?.origin === 'subagent') return decision
      return await decorate(agent, decision, payload)
    } catch (error) {
      log(`error ${String((error && error.message) || error)}`)
      return decision
    }
  })
}
