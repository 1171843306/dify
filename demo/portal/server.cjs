/*
 * Dify 门户原型 —— 零依赖 Node 后端（Node 18+）
 *
 * 职责：登录态 / Agent 权限 / 对话代理（SSE 透传）/ 审计落库
 * 运行：node server.js   →  浏览器打开 http://localhost:8787
 *
 * 生产化前必做：密钥移入环境变量、会话换 JWT/Redis、上 HTTPS、审计库换 DB。
 */
const http = require('http');
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');

// ---------------- 配置区 ----------------
const CONFIG = {
  port: 8787,
  difyBase: 'http://172.21.74.60/v1',

  // 演示用户（生产替换为你的用户体系/SSO）
  users: {
    admin: { password: 'admin123', name: '管理员', role: 'admin' },
    alice: { password: 'alice123', name: 'Alice', role: 'user' },
    bob:   { password: 'bob123',   name: 'Bob',   role: 'user' },
  },

  // Agent 注册表：门户 Agent ↔ Dify 应用 API Key
  agents: [
    { id: 'crm-agent', name: 'CRM 知识库助手', key: 'app-gPPriHTCXuJrWr4ogbiBsNN5' },
  ],

  // 权限：用户名 -> 可用 agent id 列表，'*' 表示全部
  permissions: {
    admin: '*',
    alice: ['crm-agent'],
    bob: [],
  },
};

const AUDIT_FILE = path.join(__dirname, 'audit.jsonl');
const sessions = new Map(); // sid -> username
const auditRows = [];       // 内存副本，方便 /api/audit 直接读

// ---------------- 小工具 ----------------
function readBody(req, limit = 1e6) {
  return new Promise((resolve, reject) => {
    let size = 0;
    const chunks = [];
    req.on('data', (c) => {
      size += c.length;
      if (size > limit) { reject(new Error('body too large')); req.destroy(); return; }
      chunks.push(c);
    });
    req.on('end', () => resolve(Buffer.concat(chunks).toString('utf8')));
    req.on('error', reject);
  });
}

function sendJSON(res, code, obj) {
  const body = JSON.stringify(obj);
  res.writeHead(code, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
  res.end(body);
}

function getSessionUser(req) {
  const cookie = req.headers.cookie || '';
  const m = cookie.match(/(?:^|;\s*)sid=([^;]+)/);
  if (!m) return null;
  const username = sessions.get(m[1]);
  return username ? { username, ...CONFIG.users[username] } : null;
}

function allowedAgents(username) {
  const perm = CONFIG.permissions[username];
  if (perm === '*') return CONFIG.agents;
  return CONFIG.agents.filter((a) => (perm || []).includes(a.id));
}

function writeAudit(entry) {
  auditRows.push(entry);
  fs.appendFile(AUDIT_FILE, JSON.stringify(entry) + '\n', () => {});
}

// ---------------- 对话代理：SSE 透传 + 审计 ----------------
async function proxyChat(req, res, user, agent, payload) {
  const startedAt = Date.now();
  const controller = new AbortController();
  req.on('close', () => controller.abort()); // 客户端断开/点停止 → 立刻停上游，不空耗额度
  let upstream;
  try {
    upstream = await fetch(`${CONFIG.difyBase}/chat-messages`, {
      method: 'POST',
      signal: controller.signal,
      headers: {
        Authorization: `Bearer ${agent.key}`,
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        inputs: { portal_user: user.name }, // 隐藏变量，可在 Dify 提示词/工具里引用
        query: payload.query,
        response_mode: 'streaming',
        conversation_id: payload.conversation_id || '',
        user: user.username,               // 关键：Dify 日志里的 user 就是门户用户
      }),
    });
  } catch (e) {
    if (controller.signal.aborted || res.writableEnded) return;
    return sendJSON(res, 502, { error: `无法连接 Dify: ${e.message}` });
  }

  if (!upstream.ok || !upstream.body) {
    const text = await upstream.text().catch(() => '');
    return sendJSON(res, upstream.status, { error: `Dify 返回 ${upstream.status}`, detail: text.slice(0, 500) });
  }

  res.writeHead(200, {
    'Content-Type': 'text/event-stream; charset=utf-8',
    'Cache-Control': 'no-cache, no-transform',
    Connection: 'keep-alive',
    'X-Accel-Buffering': 'no',
  });

  let answer = '';
  let conversationId = payload.conversation_id || '';
  let messageId = '';
  let usage = null;
  let buf = '';

  const decoder = new TextDecoder();
  const handleLine = (line) => {
    if (!res.writableEnded && !res.destroyed) res.write(line + '\n'); // 原样透传给浏览器
    if (!line.startsWith('data:')) return;
    let d;
    try { d = JSON.parse(line.slice(5).trim()); } catch { return; }
    if (d.event === 'message') {
      answer += d.answer || '';
      conversationId = d.conversation_id || conversationId;
      messageId = d.message_id || messageId;
    } else if (d.event === 'message_end') {
      usage = d.metadata && d.metadata.usage ? d.metadata.usage : null;
      conversationId = d.conversation_id || conversationId;
    } else if (d.event === 'error') {
      answer += `\n[error] ${d.message || ''}`;
    }
  };

  try {
    for await (const chunk of upstream.body) {
      buf += decoder.decode(chunk, { stream: true });
      let idx;
      while ((idx = buf.indexOf('\n')) >= 0) {
        const line = buf.slice(0, idx);
        buf = buf.slice(idx + 1);
        if (line.trim()) handleLine(line);
      }
    }
    if (buf.trim()) handleLine(buf);
  } catch (e) {
    if (!controller.signal.aborted && !res.writableEnded) {
      res.write(`data: ${JSON.stringify({ event: 'error', message: 'upstream interrupted: ' + e.message })}\n\n`);
    }
  } finally {
    const aborted = !res.writableEnded; // 客户端中途断开/停止
    if (aborted) res.end();
    writeAudit({
      ts: new Date().toISOString(),
      user: user.username,
      userName: user.name,
      agentId: agent.id,
      agentName: agent.name,
      query: payload.query,
      answer,
      conversationId,
      messageId,
      totalTokens: usage ? usage.total_tokens : null,
      latencyMs: Date.now() - startedAt,
      aborted,
    });
  }
}

// ---------------- 路由 ----------------
const server = http.createServer(async (req, res) => {
  const url = new URL(req.url, 'http://localhost');
  const p = url.pathname;

  // 静态页
  if (req.method === 'GET' && (p === '/' || p === '/index.html')) {
    const html = fs.readFileSync(path.join(__dirname, 'index.html'));
    res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
    return res.end(html);
  }

  // 登录 / 登出 / 当前用户
  if (req.method === 'POST' && p === '/api/login') {
    const body = JSON.parse(await readBody(req) || '{}');
    const u = CONFIG.users[body.username];
    if (!u || u.password !== body.password) return sendJSON(res, 401, { error: '用户名或密码错误' });
    const sid = crypto.randomBytes(24).toString('hex');
    sessions.set(sid, body.username);
    res.setHeader('Set-Cookie', `sid=${sid}; HttpOnly; Path=/; SameSite=Lax`);
    return sendJSON(res, 200, { username: body.username, name: u.name, role: u.role });
  }
  if (req.method === 'POST' && p === '/api/logout') {
    const m = (req.headers.cookie || '').match(/(?:^|;\s*)sid=([^;]+)/);
    if (m) sessions.delete(m[1]);
    res.setHeader('Set-Cookie', 'sid=; HttpOnly; Path=/; Max-Age=0');
    return sendJSON(res, 200, { ok: true });
  }

  // 以下接口都需要登录
  const user = getSessionUser(req);
  if (!user) return sendJSON(res, 401, { error: '未登录' });

  if (req.method === 'GET' && p === '/api/me') {
    return sendJSON(res, 200, { username: user.username, name: user.name, role: user.role });
  }

  if (req.method === 'GET' && p === '/api/agents') {
    return sendJSON(res, 200, {
      agents: allowedAgents(user.username).map((a) => ({ id: a.id, name: a.name })),
    });
  }

  const chatMatch = p.match(/^\/api\/agents\/([\w-]+)\/chat$/);
  if (req.method === 'POST' && chatMatch) {
    const agent = allowedAgents(user.username).find((a) => a.id === chatMatch[1]);
    if (!agent) return sendJSON(res, 403, { error: '无权访问该 Agent' });
    const payload = JSON.parse(await readBody(req) || '{}');
    if (!payload.query) return sendJSON(res, 400, { error: 'query 不能为空' });
    return proxyChat(req, res, user, agent, payload);
  }

  if (req.method === 'GET' && p === '/api/audit') {
    const rows = user.role === 'admin' ? auditRows : auditRows.filter((r) => r.user === user.username);
    return sendJSON(res, 200, { rows: rows.slice(-200).reverse() });
  }

  return sendJSON(res, 404, { error: 'not found' });
});

server.listen(CONFIG.port, () => {
  console.log(`门户原型已启动: http://localhost:${CONFIG.port}`);
  console.log('演示账号: admin/admin123（全部 Agent + 审计）, alice/alice123（仅 crm-agent）, bob/bob123（无权限）');
});
