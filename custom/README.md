# Custom 门户（二开区）

这里的代码是建立在 Dify 之上的**门户产品层**：Dify 只当引擎，本目录提供服务端代理、用户/权限、
审计与自定义 UI。**不修改 Dify 任何源码**，全部为新增文件，同步官方升级时不会产生冲突。

> 原型的静态版本在 [`../demo/portal`](../demo/portal/README.md)，本目录是它的产品化实现：
> Vue 3 前端 + FastAPI 后端。

## 架构

```
浏览器 ──cookie 会话──> custom/backend (FastAPI)
                        ├─ POST /api/login /logout
                        ├─ GET  /api/me
                        ├─ GET  /api/agents             按用户权限过滤
                        ├─ POST /api/agents/:id/chat    鉴权 → 代理 → SSE 透传 → 审计落库
                        ├─ GET  /api/agents/:id/history 按会话恢复历史问答
                        ├─ GET  /api/audit/conversations 会话维度审计列表（admin 看全部）
                        ├─ GET  /api/audit/conversations/:key 会话详情（全部问答）
                        ├─ GET/POST/PUT/DELETE /api/admin/users  用户与权限管理（admin）
                        ├─ GET  /files/*               Dify 生成文件的下载代理（签名透传）
                        ├─ data/audit.db                SQLite 审计
                        └─ data/portal.db               SQLite 用户与权限
                               │ Bearer <app-key>，仅服务端持有
                               ▼
                        Dify /v1/chat-messages (streaming)
```

关键设计：

- **API Key 只存在于服务端**，浏览器永远拿不到，权限是硬性的；
- 调 Dify 时 `user` 传门户用户名 → Dify 自带日志也能对上人；`inputs.portal_user` 传姓名，
  可在 Dify 提示词/工具中引用；
- SSE 逐事件透传，前端流式渲染；客户端点"停止"或断连会中断上游生成（`ChatProxy` 上下文关闭），
  审计记录 `aborted=true`；
- 审计字段：时间、用户、Agent、提问、回答全文、conversation_id、message_id、total_tokens、耗时、是否中止；
- **会话恢复**：当前 conversation_id 按「用户 + Agent」存在浏览器 localStorage，刷新后
  `GET /api/agents/:id/history?conversation_id=...` 从审计表按原顺序恢复当前会话的问答；
  本地还没有记录时后端自动回退到最近一次会话；点"新会话"写入重置标记，刷新后为空。
  数据按用户隔离，接口强制校验归属。

## 目录结构

```
custom/
├── backend/
│   ├── app/
│   │   ├── main.py       # FastAPI 路由、鉴权依赖、SSE 端点、静态托管
│   │   ├── config.py     # config.json + 环境变量
│   │   ├── users.py      # 用户/权限 SQLite 存储（首次从 config 导入）
│   │   ├── file_archive.py # AI 生成文件的本地留档索引
│   │   ├── dify.py       # Dify streaming 代理（SSE 透传 + 采集审计信息）
│   │   ├── audit.py      # SQLite 审计存储
│   │   ├── security.py   # pbkdf2 密码哈希、HMAC 签名会话、登录限流
│   │   └── cli.py        # python -m app.cli hash-password
│   ├── run.cmd / run.sh  # 用 .venv 启动后端
│   ├── config.example.json
│   └── requirements.txt
└── frontend/
    ├── src/
    │   ├── App.vue       # 登录态、布局、标签页
    │   ├── views/        # LoginView / ChatView / AuditView / AdminUsersView
    │   ├── components/   # MarkdownBlock / ThoughtPanel
    │   ├── stores/chat.ts# 按 Agent 维度保存会话与消息
    │   └── api.ts        # REST + SSE 客户端
    └── package.json
```

## 快速开始

### 1. 后端

**Windows（PowerShell）**

```powershell
cd custom\backend

# 首次部署才需要
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
Copy-Item config.example.json config.json    # 已有 config.json 则跳过

# 启动（二选一）
.\run.cmd
# 或直接指定 venv 的 python
.venv\Scripts\python -m app
```

**Linux / macOS**

```bash
cd custom/backend

# 首次部署才需要
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp config.example.json config.json           # 已有 config.json 则跳过

# 启动（二选一）
./run.sh
# 或直接指定 venv 的 python
.venv/bin/python -m app
```

> **常见错误**：
> - `ModuleNotFoundError: No module named 'uvicorn'` → 用了系统 `python`，依赖在 `.venv` 里。
>   现在 `python -m app` 会自动检测并切换到 `.venv`（若存在），所以直接运行也能启动；
>   仍推荐显式使用 `.venv\Scripts\python -m app` 或 `.\run.cmd`；
> - `[Errno 10048] 地址已被占用` → 8787 已有进程在跑：
>   `netstat -ano | findstr :8787` 找到 PID，再 `taskkill /F /PID <PID>`。

### 2. 前端

开发模式（Vite 5173，`/api` 自动代理到 8787）：

```bash
cd custom/frontend
pnpm install
pnpm dev
```

生产模式（构建后由后端直接托管，单端口部署）：

```bash
cd custom/frontend
pnpm build                         # 产物在 custom/frontend/dist
# 后端检测到 dist 后，访问 http://127.0.0.1:8787 即为完整门户
```

## 配置（config.json）

```json
{
  "dify": { "base_url": "http://<dify-host>/v1", "read_timeout_seconds": 300 },
  "users": [
    { "username": "admin", "password": "pbkdf2_sha256$...", "name": "管理员", "role": "admin" }
  ],
  "agents": [
    { "id": "crm-agent", "name": "CRM 知识库助手", "api_key": "app-xxx", "description": "…" }
  ],
  "permissions": { "admin": "*", "alice": ["crm-agent"], "bob": [] }
}
```

- `users` / `permissions` **仅用于首次初始化**：首次启动会把它们导入
  `data/portal.db`，之后用户和权限以数据库为准（通过"用户管理"页面维护，改 config 不再生效）；
- `permissions` 的值是 agent id 列表，`"*"` 表示全部；
- `users[].password` 用哈希（`python -m app.cli hash-password` 生成），也支持 `plain:明文`
  **仅限本地演示**（导入数据库时会转成哈希）；
- 加 Agent 只需在 `agents` 里加一行，重启生效（新 Agent 的分配在"用户管理"里勾选）；
- `agents[].id` 是**稳定标识**：只改显示名请改 `name`（重启后历史日志也会显示新名称）；
  如果确实换了 id，把旧 id 放进 `aliases`，历史日志展示、Agent 筛选和用户权限都会自动兼容
  （启动时会把旧 id 上的权限迁移到新 id）。

环境变量覆盖（适合容器/多环境部署）：

| 变量 | 说明 |
| --- | --- |
| `CUSTOM_CONFIG_PATH` | 配置文件路径 |
| `CUSTOM_DIFY_BASE_URL` | 覆盖 Dify API 地址 |
| `CUSTOM_SESSION_SECRET` | 会话签名密钥；不设则生成 `backend/.session_secret` |
| `CUSTOM_SESSION_TTL` | 会话有效期（秒），默认 43200（12 小时） |
| `CUSTOM_AUDIT_DB` | 审计 SQLite 路径 |
| `CUSTOM_PORTAL_DB` | 用户/权限 SQLite 路径（默认 `backend/data/portal.db`） |
| `CUSTOM_FILE_ARCHIVE` | 文件下载本地留档开关，默认开启；`0` 关闭 |
| `CUSTOM_FILE_ARCHIVE_DIR` | 留档目录（默认 `backend/data/files`） |
| `CUSTOM_FILE_ARCHIVE_MAX_MB` | 单个文件留档上限，默认 50（MB），超出仅转发不落盘 |
| `CUSTOM_STATIC_DIR` | 前端 dist 目录 |
| `CUSTOM_HOST` / `CUSTOM_PORT` | 监听地址/端口 |
| `CUSTOM_COOKIE_SECURE` | HTTPS 部署时设为 `1` |
| `CUSTOM_CORS_ORIGINS` | 逗号分隔，仅前后端分离部署时需要 |

演示账号（与原型一致，生产请替换）：

| 账号 | 密码 | 权限 |
| --- | --- | --- |
| admin | admin123 | 全部 Agent + 日志（全部用户）+ 用户管理 |
| alice | alice123 | 仅 crm-agent，日志只看自己 |
| bob | bob123 | 无 Agent（验证越权拦截） |

## 用户管理（管理员）

管理员登录后顶部会出现"用户管理"标签页：

- **新建用户**：用户名（字母/数字/._-，2–32 位）、姓名、密码（至少 6 位）、角色；
- **查询**：按用户名/姓名即时搜索过滤；
- **分配权限**：普通用户勾选可用 Agent；管理员默认拥有全部 Agent；
- **编辑**：改姓名、重置密码（留空不修改）、调整角色与 Agent 权限；
- **禁用/启用**：禁用后该用户无法登录，已登录的会话立即失效（401）；
- **删除**：同时清除其 Agent 权限，审计记录保留。

保护规则（后端强制）：不能删除或禁用当前登录账号、不能修改自己的角色、至少保留一个管理员、
用户名不能重复、Agent id 必须存在于 config.json 的 `agents` 中。

接口（仅 admin）：`GET/POST /api/admin/users`、`PUT/DELETE /api/admin/users/{username}`。

## 安全说明

- `config.json`、`.session_secret`、`data/` 已被 `custom/.gitignore` 忽略，不会入库；
- 原型时期暴露过的 API Key 建议在 Dify 里**轮换**；
- 登录已做简单限流（10 次/分钟/IP）；生产建议换真实用户体系/SSO 并加 CSRF/审计脱敏；
- 生产化待办：HTTPS（配 `CUSTOM_COOKIE_SECURE=1`）、会话改 Redis（多实例）、
  按用户/Agent 的 token 日限额（审计表可直接聚合）、审计导出与保留策略。

## 与 Dify 升级的关系

本目录是**纯新增**内容，不修改 `api/`、`web/` 等官方目录，因此：

```bash
git fetch upstream
git checkout main && git merge --ff-only upstream/main
git checkout custom && git merge main
```

每次都只是快进/合并没有本地改动的文件，不会出现冲突。如果以后确实需要改官方文件，
请集中到极少数文件并记录在本节下方，便于升级时只 review 这几处。

## 已验证

- 登录/登出/会话 cookie、错误密码 401、登录限流；
- alice 只看到 crm-agent，bob 为空（接口 403 + UI 禁用输入）；
- 正常流式对话：`agent_thought` / `message` / `message_end` 透传，前端思考过程面板、
  Markdown（含表格）渲染、耗时与 token 统计；
- 兼容 **Agent 型应用**：`agent_message` 分片实时显示，最终 `message` 全量答案自动去重；
  已在真实 Dify UAT（Agent 应用）验证，含思考步骤收尾与 token 统计；
- 中途停止：前端显示"已停止"，后端审计 `aborted=true`，上游连接中断；
- 日志页（所有用户可见，入口叫"日志"）：**按会话聚合**（一个对话一行，显示轮数/累计 tokens/最近提问），
  支持**按 Agent 筛选**（下拉框）；点击行在**右侧抽屉**查看该会话全部问答（按轮次顺序、Markdown 渲染、
  含每轮耗时/tokens/停止标记）；admin 看全部（含用户列与筛选）、普通用户只看自己（隐藏用户列）；
  无会话 ID 的记录（如连接失败）单独成行；Agent 显示名始终取 config.json 的最新名称（含别名兼容）；
- 刷新恢复：对话按原顺序恢复（含耗时/tokens/停止标记），点"新会话"后刷新为空；
- 用户管理：页面搜索/新建/编辑/删除用户，角色与 Agent 权限即时生效；新用户只看到被分配的 Agent，
  删除用户后其会话立即失效（401），未授权访问管理接口返回 403；
- 禁用/启用：禁用后登录返回 403「账号已被禁用」，已登录会话立即 401；启用后恢复正常登录；
- 保护规则：重复用户名、短密码、未知 Agent、删除/禁用自己、修改自己角色均被拒绝；
- 文件下载：AI 生成文档返回的 `/files/tools/...?sign=...` 相对链接由门户代理转发到 Dify，
  回答里的链接自动转成可点击的下载按钮（新标签打开）；签名过期时提示"文件不存在或下载链接已过期"；
- **文件本地留档**：Dify 的文件签名链接是**一次性**的（第一次下载后 nonce/sign 失效），
  因此对话结束时会主动抓取回答里的 `/files/...` 链接并留档；下载请求优先返回本地留档，
  重复点击、日志页再点、甚至断网都能下载。新文件存到 `backend/data/files/<日期>/`，同名自动
  加 `-1` 后缀并写 `.meta.json`；索引在 `data/audit.db` 的 `archived_files` 表；默认开启，
  超 50MB 只转发不落盘。留档会随使用增长，可定期清理该目录或关闭开关；
- 已验证一次性签名场景：对话完成后主动留档，用户点击走本地（上游只收到 1 次请求），
  重复点击与日志旧链接均正常；历史 `.meta.json` 会在启动时自动回填索引。