# Dify 1.20.0 部署与排障手册（CentOS 7 / 国内网络环境）

> 适用场景：CentOS 7（内核 3.10）、Docker 26.x、国内网络（无法直连 Docker Hub 与 cr.weaviate.io）。
> 本文档记录了一次完整的生产级部署过程，包含 4 个环境级问题的根因与修复，均可复用。

## 0. 环境概览

| 项目 | 值 |
| --- | --- |
| 操作系统 | CentOS Linux 7 (Core)，内核 3.10.0-1160 |
| Docker | 26.1.4，storage driver overlay2（xfs ftype=1, d_type=true） |
| Docker Compose | v2.35+ |
| Dify 版本 | 1.20.0（docker compose 官方镜像部署） |
| SELinux | Disabled |

CentOS 7 内核为 2013 年的 3.10，缺少新镜像依赖的两类内核能力，是本次全部坑的总根源：

1. **老 libseccomp + 内置 seccomp profile**：不认识新镜像（alpine musl / 新 glibc）使用的系统调用，默认动作返回 `EPERM`（Operation not permitted）；
2. **无 Landlock**（需内核 ≥ 5.13）：dify-agent-runtime 的 job runner 默认施加 Landlock 路径隔离，在 3.10 上必然失败。

---

## 1. 部署步骤

### 1.1 配置 Docker Hub 镜像加速

编辑 `/etc/docker/daemon.json`（加速站时效性强，失效即换）：

```json
{
  "registry-mirrors": [
    "https://docker.1ms.run",
    "https://docker.m.daocloud.io",
    "https://proxy.vvvv.ee",
    "https://dockerproxy.net"
  ],
  "data-root": "/data/docker/docker"
}
```

```bash
systemctl daemon-reload && systemctl restart docker
docker info | grep -A5 "Registry Mirrors"
```

### 1.2 准备 weaviate 镜像（绕过 cr.weaviate.io）

weaviate 默认镜像在 `cr.weaviate.io`，国内不通，且镜像加速器只对 Docker Hub 生效。
Docker Hub 上有同版本镜像，拉取后 retag：

```bash
docker pull semitechnologies/weaviate:1.39.13
docker tag semitechnologies/weaviate:1.39.13 cr.weaviate.io/semitechnologies/weaviate:1.39.13
```

### 1.3 创建内核适配 override 文件（关键）

在 `docker/` 目录下创建 `docker-compose.override.yaml`（compose 自动合并，不改动官方文件）：

```yaml
services:
  db_postgres:
    security_opt:
      - seccomp:unconfined
  local_sandbox:
    environment:
      - SHELLCTL_ENABLE_PATH_ISOLATION=false
```

两项分别修复问题 3 和问题 4，见下文。**此文件删除即故障复现，务必随环境归档。**

### 1.4 配置并启动

```bash
cd dify/docker
cp .env.example .env
openssl rand -hex 32        # 输出填入 .env 的 DIFY_AGENT_LOCAL_SANDBOX_AUTH_TOKEN
                            # COMPOSE_PROFILES 保持默认 weaviate,postgresql,collaboration

docker compose pull --ignore-pull-failures   # 加速节点不稳，失败可重复执行
docker compose up -d
docker compose ps --all
```

预期：全部服务 `Up (healthy)`，`init_permissions` 为 `Exited (0)`。

### 1.5 初始化

浏览器打开 `http://服务器IP/install` 设置管理员账号。
打不开时：`curl -I http://localhost/install` 本机通则为安全组/防火墙未放行 80。

---

## 2. 问题与修复记录

### 问题 1：docker compose pull 超时（registry-1.docker.io 连接超时）

- **现象**：所有镜像 Pulling 后报 `dial tcp ...:443: connect: connection timed out`。
- **根因**：国内网络无法直连 Docker Hub。
- **修复**：1.1 配置 registry-mirrors。
- **注意**：`registry-mirrors` 只对 Docker Hub（docker.io）镜像生效，见问题 2。

### 问题 2：weaviate 镜像仍然拉不下来

- **现象**：配好加速器后其余镜像正常，仅 weaviate 报错；`docker compose pull` 即使本地已有镜像也会访问注册中心。
- **根因**：镜像地址为 `cr.weaviate.io/...`，加速器不代理非 Docker Hub 仓库。
- **修复**：1.2 从 Docker Hub 拉同名镜像后 `docker tag` 成 compose 期望的完整地址。
- **副作用**：该镜像为本地 tag，`docker compose pull` 升级时不会更新它，升级需重新 pull + tag。
- **备选方案**：全新部署也可改用 Docker Hub 上的向量库，如 qdrant
  （`.env` 中 `COMPOSE_PROFILES=qdrant,postgresql,collaboration` + `VECTOR_STORE=qdrant`），
  可彻底绕开此问题；但向量库选定后不可中途更换（知识库数据不自动迁移）。

### 问题 3：db_postgres 无限重启，initdb 报 Operation not permitted

- **现象**：`docker logs docker-db_postgres-1` 循环出现
  `could not write to file "postmaster.pid": Operation not permitted`；
  连带 plugin_daemon（解析不到 db 主机名）、worker 重启循环。
- **排查中排除的嫌疑**：
  - 磁盘/文件系统：`xfs_info /` 显示 `ftype=1`、`docker info` 显示 `Supports d_type: true`，排除 overlay2 d_type 问题；
  - SELinux：`getenforce` 为 Disabled；
  - 目录属主/残留：清空 `volumes/db/data` 后依旧。
  - 注意：排查期间 compose 的 db_postgres 仍在重启循环，会不断重建数据目录污染手动实验，
    做单容器实验前必须先 `docker compose down`。
- **根因**：CentOS 7 的老 libseccomp 不认识 postgres:15-alpine（新 musl）使用的系统调用，
  内置 seccomp profile 的默认动作返回 EPERM（普通权限不足会报 EACCES/Permission denied，可据此区分）。
- **验证方法**：`docker run --rm --security-opt seccomp=unconfined -e POSTGRES_PASSWORD=test -v $PWD/volumes/db/data:/var/lib/postgresql/data postgres:15-alpine` 能完成 initdb 即确认。
- **修复**：override 中为 db_postgres 设置 `security_opt: [seccomp:unconfined]`，
  然后 `rm -rf ./volumes/db/data && docker compose up -d`。
- **安全性说明**：unconfined 放弃 syscall 白名单，未知 syscall 由内核自然返回 ENOSYS、程序自行回退；内网环境可接受。

### 问题 4：Agent 应用所有对话"操作失败"（含无工具的纯对话）

- **现象**：新建 Agent 应用（模型 qwen3.8-max），发送任意消息均返回"操作失败"，无输出。
- **排查链**（由外向内逐层缩小）：
  1. `docker logs docker-api-1`：`Dify Agent HTTP 502: {'code': 'binding_create_failed'}` → 定位到 api → agent_backend；
  2. `docker logs docker-agent_backend-1`：`POST /execution-bindings` 返回 502，伴随
     `failed to remove partial local resource` → agent_backend → local_sandbox 的 shellctl 调用全部失败；
  3. 排除 token 不一致：两容器 `printenv ... | md5sum` 相同；
  4. 排除目录权限：`/home/dify`、`/workspace` 属主为 dify:dify，dify 用户手动 mkdir/chmod 成功；
  5. 排除 tmux 本身：手动 `tmux new-session` 执行命令正常；
  6. **复刻原始调用拿真值**（agent_backend 镜像无 curl，从 local_sandbox 内打 localhost）：

     ```bash
     TOKEN=$(docker exec docker-agent_backend-1 printenv DIFY_AGENT_LOCAL_SANDBOX_AUTH_TOKEN)
     docker exec docker-local_sandbox-1 curl -s -X POST http://localhost:5004/v1/jobs/run \
       -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
       -d '{"script":"exec 2>&1\nset -eu\necho SETUP_DONE","cwd":"/workspace","mode":"stdio"}'
     ```

     返回 `"exit_code":125,"output":""` —— job 被接收（HTTP 200）但脚本从未执行；
  7. 对照源码 `dify-agent-runtime/cmd/runner/main.go:313`：runner 在执行脚本前调用
     `landlock.Restrict(cfg)`，失败即 exit 125；Landlock 需内核 ≥ 5.13，3.10 内核无此特性。
- **根因**：内核 3.10 不支持 Landlock，job runner 施加路径隔离必然失败 → 每个 job exit 125 →
  execution binding 创建失败 → api 502 → 前端"操作失败"。与模型配置、工具配置无关。
- **修复**：官方开关 `SHELLCTL_ENABLE_PATH_ISOLATION=false`（见
  `dify-agent-runtime/internal/envvar/envvar.go`），通过 override 注入 local_sandbox 环境变量，
  `docker compose up -d --force-recreate local_sandbox` 后 job 返回 exit_code 0。
- **安全性说明**：关闭后 Agent 执行的代码不再被限制在 home/workspace 目录内，
  但仍受独立容器 + SSRF 代理网络隔离约束；内网测试环境可接受，生产环境建议升级内核根治。
- **排障提示**：runner 的错误详情写在 job 目录的 stderr 捕获文件中
  （`/home/dify/.local/share/shellctl/jobs/<job_id>/`），output.log 仅含 stdout，为空不代表无报错。

### 问题 5（可选）：工具访问内网服务被拒

- **现象**：Agent 调用指向内网地址的工具（如内网 Elasticsearch）时报错。
- **根因**：所有外发请求经 `ssrf_proxy`（squid），默认规则 `http_access deny to_private_networks`
  （`docker/ssrf_proxy/squid.conf.template`）。
- **修复**：创建 `docker/envs/infrastructure/ssrf-proxy.env`：

  ```bash
  SSRF_PROXY_ALLOW_PRIVATE_IPS=10.0.0.0/8,172.16.0.0/12,192.168.0.0/16
  # 内网域名用：SSRF_PROXY_ALLOW_PRIVATE_DOMAINS=es.example.internal
  ```

  然后 `docker compose up -d --force-recreate ssrf_proxy agent_ssrf_proxy`。
- **确认方法**：`docker logs docker-ssrf_proxy-1` 中出现 `TCP_DENIED/403` + 内网 IP 即实锤。

---

## 3. 归档文件清单

| 文件 | 作用 | 丢失后果 |
| --- | --- | --- |
| `docker/docker-compose.override.yaml` | seccomp + Landlock 两项内核适配 | postgres 重启循环、Agent 应用不可用 |
| `docker/envs/infrastructure/ssrf-proxy.env` | 内网访问白名单（按需） | 内网工具调用被拒 |
| `docker/.env` | 部署配置与 token | 需重新初始化 |
| weaviate 本地 tag 镜像 | 绕过 cr.weaviate.io | 重建环境时需重新 pull + tag |

## 4. 日常运维

```bash
docker compose ps --all                     # 状态
docker logs -f docker-api-1 --tail 50       # 日志
docker compose restart <service>            # 重启单服务
docker compose down && docker compose up -d # 全量重启（数据保留在 volumes/）
```

- **备份**：`docker/volumes/`（重点 `volumes/db/data` 与 `volumes/weaviate`）+ 上述归档文件。
- **升级**：先备份数据库；weaviate 镜像需手动重新 pull + tag；升级后复核 override 是否仍被合并。
- **投产前**：按 `docker/envs/security.env.example` 更换全部默认凭据与 SECRET_KEY；
  配置 HTTPS（compose 内置 certbot）；配置可信代理透传真实客户端 IP。

## 5. 长期建议

CentOS 7 已于 2024-06 EOL，内核 3.10 与 Docker 官方支持均已终止。本文的两项内核适配
（seccomp unconfined、关闭 Landlock）本质是在老内核上放弃部分隔离能力。
条件允许时迁移至 Rocky/Alma 9 或 Ubuntu 22.04+（或至少 elrepo 新内核），
上述适配可全部移除，安全性与后续 Dify 版本兼容性都会显著改善。
迁移成本低：新机器装 Docker → 拷贝 `docker/` 目录（含 `.env`、`volumes/`、override）→ `up -d`。
