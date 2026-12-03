# Dify 门户原型（portal prototype）

> 产品化实现（Vue 3 + FastAPI + SQLite 审计）见 [`../../custom`](../../custom/README.md)；
> 本目录保留为零依赖的运行原型，用于快速验证思路。

最小可跑的"AI 门户"原型：用户登录 → 按权限看到被分配的 Agent → 对话经后端代理转发到 Dify →
问答全文落审计日志。验证"Dify 当引擎、门户当产品层"的架构，不二开 Dify。

## 运行

```bash
node server.cjs          # Node 18+，零依赖
# 浏览器打开 http://localhost:8787
```

> 文件名必须是 `.cjs`：本仓库根 package.json 为 `"type": "module"`。

演示账号（`server.cjs` 配置区修改）：

| 账号 | 密码 | 权限 |
| --- | --- | --- |
| admin | admin123 | 全部 Agent + 查看所有人审计 |
| alice | alice123 | 仅 crm-agent，审计只看自己 |
| bob | bob123 | 无 Agent（验证越权拦截） |

## 架构与数据流

```
浏览器 ──cookie 会话──> server.cjs (本原型)
                        ├─ POST /api/login / logout / me
                        ├─ GET  /api/agents          按 permissions 过滤
                        ├─ POST /api/agents/:id/chat 鉴权→代理→SSE 透传→审计落库
                        ├─ GET  /api/audit           admin 看全部，普通用户看自己
                        └─ audit.jsonl               审计持久化（追加写）
                               │ Bearer <app-key>，仅服务端持有
                               ▼
                        Dify /v1/chat-messages (streaming)
```

关键设计：

- **API Key 只存在于服务端**，浏览器永远拿不到，权限因此是硬性的（对比 iframe 方案）；
- 调 Dify 时 `user` 参数传门户用户名 → Dify 自带日志也能对上人；
  `inputs.portal_user` 传姓名，可在 Dify 提示词/工具中引用；
- 审计字段：时间、用户、Agent、question、answer 全文、conversationId、messageId、
  total_tokens、耗时；
- SSE 逐行透传，`message` 事件给前端流式渲染，`message_end` 回收 conversation_id
  （前端按 Agent 维度保持多轮会话）与 token 用量。

## 配置区（server.cjs 顶部）

- `difyBase`：Dify API 地址；
- `agents`：门户 Agent ↔ Dify 应用 API Key 的注册表，加 Agent 就加一行；
- `permissions`：用户名 → agent id 列表，`'*'` 为全部；
- `users`：演示用户，生产替换为对接你的用户表/SSO/LDAP。

## 生产化清单（原型未做，按序补）

1. API Key、演示密码移入环境变量/密钥管理；当前这把 Key 已在聊天里出现过，建议先在 Dify 里轮换；
2. 会话换 JWT 或 Redis，支持多实例与过期；登录对接真实用户体系与 RBAC（角色→Agent 组）；
3. 审计改数据库（含查询/导出/保留策略页面），敏感场景对 answer 做脱敏或加密存储；
4. 上 HTTPS；Dify 收回内网仅对本服务可达（顺带消除暴露面）；
5. 客户端断连时取消上游流（`req.on('close')` → abort upstream），避免空耗模型额度；
6. 前端补：Markdown/代码块渲染、会话历史列表（Dify conversations/messages API）、
   文件上传（Dify files upload API）、停止生成（chat stop API）、错误重试；
7. 限额与风控：按用户/Agent 的 token 日限额（审计里已有 total_tokens 可直接聚合）。

## 已验证

- 登录/登出/会话 cookie；
- bob 访问未授权 Agent → 403「无权访问该 Agent」；
- alice 流式对话 4.4s 完成，SSE 事件（agent_thought/message/message_end）透传正常；
- 审计落盘 audit.jsonl：问答全文、tokens（3960）、耗时（4337ms）、会话/消息 ID 齐全。
