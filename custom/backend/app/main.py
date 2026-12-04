"""Dify 门户后端（FastAPI）。

浏览器 ──cookie 会话──> 本服务 ──Bearer <app-key>，仅服务端持有──> Dify /v1/chat-messages

接口：
- POST /api/login /logout
- GET  /api/me
- GET  /api/agents                      按用户权限过滤
- POST /api/agents/{id}/chat            鉴权 -> 代理 streaming -> SSE 透传 -> 审计落库
- GET  /api/audit/conversations         会话维度审计（admin）
- GET/POST/PUT/DELETE /api/admin/users  用户管理与权限分配（admin）
- GET  /api/health
生产构建的前端（custom/frontend/dist）由本服务直接托管。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from urllib.parse import unquote, urlsplit

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from .audit import AuditEntry, AuditStore
from .config import AgentConfig, settings
from .dify import ChatProxy, friendly_network_error, sse_event
from .file_archive import ArchivedFile, FileArchiveStore
from .security import LoginRateLimiter, issue_session, verify_password, verify_session
from .users import PortalUser, UserStore

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("portal")

COOKIE_NAME = "portal_session"

app = FastAPI(title="Dify Custom Portal", version="0.1.0")

audit_store = AuditStore(settings.audit_db_path)
user_store = UserStore(settings.portal_db_path, settings.config)
archive_store = FileArchiveStore(settings.audit_db_path)


def _backfill_archive_index() -> None:
    """把历史上只写了 .meta.json 的留档补进索引表。"""
    root = settings.file_archive_dir
    if not root.is_dir():
        return
    for meta_path in root.glob("*/*.meta.json"):
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            source_path = meta.get("source_path")
            local_path = meta_path.with_name(meta_path.name[: -len(".meta.json")])
            if not source_path or not local_path.is_file():
                continue
            if archive_store.get(source_path):
                continue
            archive_store.put(
                source_path=source_path,
                local_path=str(local_path),
                filename=meta.get("filename") or local_path.name,
                content_type=meta.get("content_type"),
                size=int(meta.get("size") or local_path.stat().st_size),
                username=meta.get("username"),
                saved_at=meta.get("saved_at") or "",
            )
        except (OSError, ValueError):
            continue


_backfill_archive_index()
# Agent ID 变更时，把历史别名上的用户权限迁移到当前 ID
for _agent in settings.config.agents:
    if _agent.aliases:
        user_store.migrate_permissions(_agent.id, _agent.aliases)
login_limiter = LoginRateLimiter()

if settings.cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(_: Request, exc: StarletteHTTPException) -> JSONResponse:
    return JSONResponse({"error": exc.detail}, status_code=exc.status_code)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse({"error": "请求参数不合法", "detail": exc.errors()}, status_code=422)


# ---------------- 鉴权 ----------------


def current_user(request: Request) -> PortalUser:
    token = request.cookies.get(COOKIE_NAME)
    username = verify_session(token, settings.session_secret) if token else None
    user = user_store.get(username) if username else None
    if user is None or user.disabled:
        raise HTTPException(status_code=401, detail="未登录或登录已过期")
    return user


def require_admin(user: PortalUser = Depends(current_user)) -> PortalUser:
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="需要管理员权限")
    return user


def allowed_agents(user: PortalUser) -> list[AgentConfig]:
    if user.role == "admin":
        return list(settings.config.agents)
    permitted = set(user_store.permissions_for(user.username))
    return [
        agent
        for agent in settings.config.agents
        if any(variant in permitted for variant in _agent_id_variants(agent.id))
    ]


def _agent_id_variants(agent_id: str) -> list[str]:
    """当前 ID + 历史别名，用于兼容改名前的审计记录与权限。"""
    for agent in settings.config.agents:
        if agent.id == agent_id or agent_id in agent.aliases:
            return list(dict.fromkeys([agent.id, *agent.aliases]))
    return [agent_id]


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


@app.post("/api/login")
async def login(body: LoginRequest, request: Request, response: Response) -> dict:
    client_ip = request.client.host if request.client else "unknown"
    if not login_limiter.allow(client_ip):
        raise HTTPException(status_code=429, detail="登录尝试过于频繁，请稍后再试")

    user = user_store.get(body.username)
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    if user.disabled:
        raise HTTPException(status_code=403, detail="账号已被禁用，请联系管理员")

    token = issue_session(user.username, settings.session_secret, settings.session_ttl_seconds)
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=settings.session_ttl_seconds,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        path="/",
    )
    return {"username": user.username, "name": user.name, "role": user.role}


@app.post("/api/logout")
async def logout(response: Response) -> dict:
    response.delete_cookie(COOKIE_NAME, path="/")
    return {"ok": True}


@app.get("/api/me")
async def me(user: PortalUser = Depends(current_user)) -> dict:
    return {"username": user.username, "name": user.name, "role": user.role}


@app.get("/api/agents")
async def list_agents(user: PortalUser = Depends(current_user)) -> dict:
    agents = allowed_agents(user)
    return {
        "agents": [
            {"id": agent.id, "name": agent.name, "description": agent.description}
            for agent in agents
        ]
    }


# ---------------- 用户管理（管理员） ----------------


class CreateUserRequest(BaseModel):
    username: str = Field(min_length=2, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    name: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=6, max_length=128)
    role: Literal["admin", "user"] = "user"
    agent_ids: list[str] = Field(default_factory=list)


class UpdateUserRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    password: str | None = Field(default=None, min_length=6, max_length=128)
    role: Literal["admin", "user"] | None = None
    agent_ids: list[str] | None = None
    disabled: bool | None = None


def _validate_agent_ids(agent_ids: list[str]) -> list[str]:
    valid = {agent.id for agent in settings.config.agents}
    unknown = [agent_id for agent_id in agent_ids if agent_id not in valid]
    if unknown:
        raise HTTPException(status_code=400, detail=f"未知的 Agent：{', '.join(unknown)}")
    return list(dict.fromkeys(agent_ids))


def _user_payload(user: PortalUser) -> dict:
    return {
        "username": user.username,
        "name": user.name,
        "role": user.role,
        "agent_ids": user_store.permissions_for(user.username),
        "disabled": user.disabled,
        "created_at": user.created_at,
        "updated_at": user.updated_at,
    }


@app.get("/api/admin/users")
async def admin_list_users(_: PortalUser = Depends(require_admin)) -> dict:
    return {"users": [_user_payload(user) for user in user_store.list_users()]}


@app.post("/api/admin/users")
async def admin_create_user(
    body: CreateUserRequest,
    _: PortalUser = Depends(require_admin),
) -> dict:
    if user_store.get(body.username) is not None:
        raise HTTPException(status_code=400, detail="用户名已存在")
    agent_ids = _validate_agent_ids(body.agent_ids)
    user = user_store.create(
        username=body.username,
        name=body.name,
        password=body.password,
        role=body.role,
    )
    # 管理员默认拥有全部 Agent 权限，不单独存权限
    user_store.set_permissions(user.username, [] if user.role == "admin" else agent_ids)
    return _user_payload(user)


@app.put("/api/admin/users/{username}")
async def admin_update_user(
    username: str,
    body: UpdateUserRequest,
    admin: PortalUser = Depends(require_admin),
) -> dict:
    target = user_store.get(username)
    if target is None:
        raise HTTPException(status_code=404, detail="用户不存在")

    if (
        username == admin.username
        and body.role is not None
        and body.role != target.role
    ):
        raise HTTPException(status_code=400, detail="不能修改自己的角色")
    if username == admin.username and body.disabled:
        raise HTTPException(status_code=400, detail="不能禁用当前登录账号")

    if (
        body.role is not None
        and body.role != target.role
        and target.role == "admin"
        and user_store.count_admins() <= 1
    ):
        raise HTTPException(status_code=400, detail="至少保留一个管理员")

    agent_ids = _validate_agent_ids(body.agent_ids) if body.agent_ids is not None else None
    updated = user_store.update(
        username,
        name=body.name,
        password=body.password,
        role=body.role,
        disabled=body.disabled,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="用户不存在")

    if updated.role == "admin":
        user_store.set_permissions(username, [])
    elif agent_ids is not None:
        user_store.set_permissions(username, agent_ids)
    return _user_payload(updated)


@app.delete("/api/admin/users/{username}")
async def admin_delete_user(
    username: str,
    admin: PortalUser = Depends(require_admin),
) -> dict:
    if username == admin.username:
        raise HTTPException(status_code=400, detail="不能删除当前登录账号")
    target = user_store.get(username)
    if target is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    if target.role == "admin" and user_store.count_admins() <= 1:
        raise HTTPException(status_code=400, detail="至少保留一个管理员")
    user_store.delete(username)
    return {"ok": True}


# ---------------- 对话代理 ----------------


class ChatRequest(BaseModel):
    query: str = Field(min_length=1, max_length=8000)
    conversation_id: str = Field(default="", max_length=128)


@app.post("/api/agents/{agent_id}/chat")
async def chat(
    agent_id: str,
    body: ChatRequest,
    user: PortalUser = Depends(current_user),
) -> StreamingResponse:
    agent = next(
        (a for a in allowed_agents(user) if a.id == agent_id),
        None,
    )
    if agent is None:
        raise HTTPException(status_code=403, detail="无权访问该 Agent")
    if not body.query.strip():
        raise HTTPException(status_code=400, detail="query 不能为空")

    proxy = ChatProxy(
        base_url=agent.base_url or settings.config.dify.base_url,
        api_key=agent.api_key,
        query=body.query,
        conversation_id=body.conversation_id,
        username=user.username,
        portal_user_name=user.name,
        connect_timeout=settings.config.dify.connect_timeout_seconds,
        read_timeout=settings.config.dify.read_timeout_seconds,
    )
    started_at = time.monotonic()

    async def event_stream():
        aborted = False
        try:
            async for chunk in proxy.run():
                yield chunk
        except asyncio.CancelledError:
            # 客户端点"停止"或关闭页面：上游连接随生成器关闭而中断
            aborted = True
            raise
        except GeneratorExit:
            aborted = True
            raise
        finally:
            latency_ms = int((time.monotonic() - started_at) * 1000)
            audit_store.add(
                AuditEntry(
                    ts=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    username=user.username,
                    user_name=user.name,
                    agent_id=agent.id,
                    agent_name=agent.name,
                    query=body.query,
                    answer=proxy.answer,
                    conversation_id=proxy.conversation_id or "",
                    message_id=proxy.message_id,
                    total_tokens=proxy.total_tokens,
                    latency_ms=latency_ms,
                    aborted=aborted or not proxy.completed,
                )
            )
            # 回答里引用了生成的文件：主动抓取并留档，避免一次性签名链接过期后无法下载
            if proxy.completed and settings.file_archive_enabled:
                asyncio.create_task(_archive_answer_files(proxy.answer, user))

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ---------------- 会话历史 ----------------


@app.get("/api/agents/{agent_id}/history")
async def chat_history(
    agent_id: str,
    conversation_id: str = "",
    limit: int = 200,
    user: PortalUser = Depends(current_user),
) -> dict:
    """返回当前用户在该 Agent、该会话下的历史问答（刷新页面后恢复对话）。"""
    agent = next(
        (a for a in allowed_agents(user) if a.id == agent_id),
        None,
    )
    if agent is None:
        raise HTTPException(status_code=403, detail="无权访问该 Agent")

    cid = conversation_id.strip()
    agent_ids = _agent_id_variants(agent.id)
    if not cid:
        # 浏览器没有记录会话 ID（例如首次使用/更换设备）时，回退到最近一次会话
        cid = audit_store.latest_conversation_id(
            username=user.username, agent_ids=agent_ids
        )
    if not cid:
        return {"conversation_id": "", "turns": []}

    limit = max(1, min(limit, 500))
    turns = audit_store.list_conversation(
        username=user.username,
        agent_ids=agent_ids,
        conversation_id=cid,
        limit=limit,
    )
    return {"conversation_id": cid, "turns": turns}


# ---------------- 审计 ----------------


def _apply_current_agent_names(rows: list[dict]) -> None:
    """display 层使用 config.json 里的最新 Agent 名称（含历史别名）；未知 Agent 回退历史名称。"""
    names: dict[str, str] = {}
    for agent in settings.config.agents:
        names[agent.id] = agent.name
        for alias in agent.aliases:
            names[alias] = agent.name
    for row in rows:
        current = names.get(str(row.get("agent_id") or ""))
        if current:
            row["agent_name"] = current


@app.get("/api/audit/conversations")
async def list_audit_conversations(
    limit: int = 50,
    offset: int = 0,
    username: str | None = None,
    agent_id: str | None = None,
    user: PortalUser = Depends(current_user),
) -> dict:
    """日志列表：按会话聚合，一个会话一行；支持按用户、Agent 过滤。"""
    limit = max(1, min(limit, 200))
    offset = max(0, offset)
    effective_username = username if user.role == "admin" else user.username
    rows, total = audit_store.list_conversations(
        limit=limit,
        offset=offset,
        username=effective_username,
        agent_ids=_agent_id_variants(agent_id) if agent_id else None,
    )
    _apply_current_agent_names(rows)
    return {"rows": rows, "total": total}


@app.get("/api/audit/conversations/{group_key}")
async def audit_conversation_detail(
    group_key: str,
    user: PortalUser = Depends(current_user),
) -> dict:
    """会话详情：按时间正序返回该会话内所有问答。"""
    turns = audit_store.conversation_turns(group_key, limit=500)
    if not turns:
        raise HTTPException(status_code=404, detail="会话不存在")
    if user.role != "admin" and any(t["username"] != user.username for t in turns):
        raise HTTPException(status_code=403, detail="无权查看该会话")

    _apply_current_agent_names(turns)
    first, last = turns[0], turns[-1]
    summary = {
        "conversation_id": first["conversation_id"],
        "key": group_key,
        "username": first["username"],
        "user_name": first["user_name"],
        "agent_id": first["agent_id"],
        "agent_name": first["agent_name"],
        "started_at": first["ts"],
        "last_at": last["ts"],
        "turns": len(turns),
        "total_tokens": sum(int(t["total_tokens"] or 0) for t in turns),
        "last_query": last["query"],
        "last_aborted": last["aborted"],
    }
    return {"conversation": summary, "turns": turns}


@app.get("/api/audit")
async def list_audit(
    limit: int = 50,
    offset: int = 0,
    username: str | None = None,
    user: PortalUser = Depends(current_user),
) -> dict:
    limit = max(1, min(limit, 200))
    offset = max(0, offset)
    # 普通用户只能看自己的记录
    effective_username = username if user.role == "admin" else user.username
    rows, total = audit_store.list(limit=limit, offset=offset, username=effective_username)
    _apply_current_agent_names(rows)
    return {"rows": rows, "total": total}


@app.get("/api/health")
async def health() -> dict:
    return {
        "ok": True,
        "dify_base_url": settings.config.dify.base_url,
        "agents": len(settings.config.agents),
    }


# ---------------- Dify 文件下载代理 ----------------
# Dify 生成的文件链接是相对路径 /files/tools/...?timestamp&sign，
# 浏览器会按门户域名解析；这里转发到 Dify 主机，签名参数原样透传。


_FILENAME_UTF8_RE = re.compile(r"filename\*=UTF-8''([^;]+)")
_FILENAME_RE = re.compile(r'filename="?([^";]+)"?')


def optional_current_user(request: Request) -> PortalUser | None:
    """文件链接可能被直接打开，不强制登录；能识别到会话用户就记录到归档元信息。"""
    token = request.cookies.get(COOKIE_NAME)
    username = verify_session(token, settings.session_secret) if token else None
    user = user_store.get(username) if username else None
    return user if user and not user.disabled else None


def _safe_filename(name: str, fallback: str = "download") -> str:
    name = name.replace("\\", "/").split("/")[-1].strip().strip(".")
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)[:120].strip()
    return name or fallback


def _archived_response(entry: ArchivedFile) -> FileResponse:
    return FileResponse(
        entry.local_path,
        media_type=entry.content_type or "application/octet-stream",
        filename=entry.filename,
    )


def _save_archive(
    *,
    source_path: str,
    file_path: str,
    headers: httpx.Headers,
    content: bytes,
    username: str | None,
    user_name: str | None,
) -> None:
    """把文件留档到 data/files/<日期>/ 并写入索引；失败不影响下载。"""
    if not settings.file_archive_enabled or not content:
        return
    if len(content) > settings.file_archive_max_bytes:
        logger.warning("文件过大，跳过留档: %s (%s bytes)", source_path, len(content))
        return

    existing = archive_store.get(source_path)
    if existing and Path(existing.local_path).is_file():
        return

    disposition = headers.get("content-disposition", "") or ""
    filename = ""
    utf8_match = _FILENAME_UTF8_RE.search(disposition)
    if utf8_match:
        filename = unquote(utf8_match.group(1))
    if not filename:
        plain_match = _FILENAME_RE.search(disposition)
        if plain_match:
            filename = plain_match.group(1)
    if not filename:
        filename = Path(file_path).name
    filename = _safe_filename(filename, f"download{Path(file_path).suffix}")

    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    target_dir = settings.file_archive_dir / day
    target = target_dir / filename
    suffix = Path(filename).suffix
    stem = Path(filename).stem
    index = 1
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        while target.exists():
            target = target_dir / f"{stem}-{index}{suffix}"
            index += 1
        target.write_bytes(content)

        saved_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        content_type = headers.get("content-type")
        meta = {
            "saved_at": saved_at,
            "username": username,
            "user_name": user_name,
            "source_path": source_path,
            "content_type": content_type,
            "size": len(content),
            "filename": target.name,
        }
        target.with_name(target.name + ".meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        archive_store.put(
            source_path=source_path,
            local_path=str(target),
            filename=target.name,
            content_type=content_type,
            size=len(content),
            username=username,
            saved_at=saved_at,
        )
        logger.info("文件已留档: %s -> %s", source_path, target)
    except OSError as exc:
        logger.warning("文件留档失败: %s", exc)


def _archive_download(
    request: Request,
    file_path: str,
    upstream: httpx.Response,
    content: bytes,
) -> None:
    if not settings.file_archive_enabled:
        return
    user = optional_current_user(request)
    _save_archive(
        source_path=f"/files/{file_path}",
        file_path=file_path,
        headers=upstream.headers,
        content=content,
        username=user.username if user else None,
        user_name=user.name if user else None,
    )


_FILE_LINK_RE = re.compile(r"/files/[^\s\"'<>)\]`]+")


def _extract_file_links(text: str) -> list[str]:
    normalized = text.replace("\\u0026", "&").replace("&amp;", "&")
    return list(dict.fromkeys(_FILE_LINK_RE.findall(normalized)))


async def _archive_answer_files(answer: str, user: PortalUser) -> None:
    """对话结束后主动抓取回答中的文件链接并留档（Dify 签名链接是一次性的）。"""
    links = _extract_file_links(answer)[:20]
    if not links:
        return
    parts = urlsplit(settings.config.dify.base_url)
    origin = f"{parts.scheme}://{parts.netloc}"
    timeout = httpx.Timeout(
        connect=settings.config.dify.connect_timeout_seconds,
        read=60.0,
        write=10.0,
        pool=10.0,
    )
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            for link in links:
                path, _, query = link.partition("?")
                if not path.startswith("/files/"):
                    continue
                existing = archive_store.get(path)
                if existing and Path(existing.local_path).is_file():
                    continue
                target = f"{origin}{path}"
                if query:
                    target = f"{target}?{query}"
                try:
                    response = await client.get(target, follow_redirects=True)
                except httpx.HTTPError as exc:
                    logger.warning("主动留档失败 %s: %s", path, exc)
                    continue
                if response.status_code != 200:
                    logger.warning(
                        "主动留档失败 %s: status=%s", path, response.status_code
                    )
                    continue
                _save_archive(
                    source_path=path,
                    file_path=path.removeprefix("/files/"),
                    headers=response.headers,
                    content=response.content,
                    username=user.username,
                    user_name=user.name,
                )
    except Exception:
        logger.exception("主动归档文件异常")


@app.get("/files/{file_path:path}")
async def proxy_dify_file(file_path: str, request: Request) -> Response:
    segments = file_path.split("/")
    if ".." in segments or not file_path:
        raise HTTPException(status_code=404, detail="not found")

    source_path = f"/files/{file_path}"
    archived = archive_store.get(source_path)
    if archived and Path(archived.local_path).is_file():
        return _archived_response(archived)

    parts = urlsplit(settings.config.dify.base_url)
    target = f"{parts.scheme}://{parts.netloc}/files/{file_path}"
    if request.url.query:
        target = f"{target}?{request.url.query}"

    headers = {}
    if request.headers.get("range"):
        headers["Range"] = request.headers["range"]

    timeout = httpx.Timeout(
        connect=settings.config.dify.connect_timeout_seconds,
        read=60.0,
        write=10.0,
        pool=10.0,
    )
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            upstream = await client.get(target, headers=headers, follow_redirects=True)
    except httpx.HTTPError as exc:
        logger.warning("Dify 文件下载异常: %s", exc)
        raise HTTPException(status_code=502, detail=friendly_network_error(exc))

    if upstream.status_code >= 400:
        # 签名是一次性的：可能刚被主动留档消费掉，回查本地索引
        archived = archive_store.get(source_path)
        if archived and Path(archived.local_path).is_file():
            return _archived_response(archived)
        logger.warning(
            "Dify 文件下载失败 status=%s url=%s", upstream.status_code, target
        )
        raise HTTPException(
            status_code=404 if upstream.status_code in (401, 403) else upstream.status_code,
            detail="文件不存在或下载链接已过期",
        )

    passthrough = {}
    for name in ("content-disposition", "content-range", "accept-ranges"):
        value = upstream.headers.get(name)
        if value:
            passthrough[name.title()] = value

    content = upstream.content
    if upstream.status_code == 200:
        _archive_download(request, file_path, upstream, content)

    return Response(
        content=content,
        status_code=upstream.status_code,
        media_type=upstream.headers.get("content-type", "application/octet-stream"),
        headers=passthrough,
    )


# ---------------- 前端静态资源 ----------------


@app.get("/{full_path:path}")
async def serve_spa(full_path: str) -> FileResponse:
    if full_path.startswith("api/"):
        raise HTTPException(status_code=404, detail="not found")

    static_dir = settings.static_dir.resolve()
    if full_path:
        candidate = (static_dir / full_path).resolve()
        try:
            candidate.relative_to(static_dir)
        except ValueError:
            raise HTTPException(status_code=404, detail="not found")
        if candidate.is_file():
            # 带哈希的构建产物可长期缓存；其他静态文件正常缓存
            if candidate.parent == static_dir / "assets":
                return FileResponse(
                    candidate,
                    headers={"Cache-Control": "public, max-age=31536000, immutable"},
                )
            return FileResponse(candidate, headers={"Cache-Control": "no-cache"})

    index = static_dir / "index.html"
    if index.is_file():
        # index.html 不缓存，保证前端重新构建后刷新即生效
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
    raise HTTPException(
        status_code=404,
        detail=f"前端尚未构建：请在 {static_dir.parent} 下执行 pnpm build",
    )