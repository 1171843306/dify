"""配置加载：config.json + 环境变量覆盖。

门户配置包含三类信息，全部与 Dify 源码解耦：
- dify:   Dify API 地址与超时
- users:  门户用户（密码支持 pbkdf2 哈希，演示可用 plain: 前缀）
- agents: 门户 Agent 注册表（每个 Agent 绑定一个 Dify 应用 API Key）
- permissions: 用户名 -> 可用 agent id 列表，'*' 表示全部
"""

from __future__ import annotations

import os
import secrets
from pathlib import Path

from pydantic import BaseModel, Field, field_validator

BACKEND_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = BACKEND_DIR / "config.json"


class DifyConfig(BaseModel):
    base_url: str = "http://127.0.0.1/v1"
    connect_timeout_seconds: float = 10.0
    read_timeout_seconds: float = 300.0

    @field_validator("base_url")
    @classmethod
    def _strip_trailing_slash(cls, value: str) -> str:
        return value.rstrip("/")


class UserConfig(BaseModel):
    username: str
    password: str  # pbkdf2_sha256$... 或 plain:xxx（仅演示）
    name: str
    role: str = "user"

    @field_validator("role")
    @classmethod
    def _check_role(cls, value: str) -> str:
        if value not in ("admin", "user"):
            raise ValueError("role 只能是 admin 或 user")
        return value


class AgentConfig(BaseModel):
    id: str
    name: str
    api_key: str
    description: str = ""
    # 可选：给单个 Agent 指定不同的 Dify 地址
    base_url: str | None = None
    # 历史 ID：改名/换 ID 后，旧审计记录与用户权限仍能对应上
    aliases: list[str] = Field(default_factory=list)

    @field_validator("base_url")
    @classmethod
    def _strip_trailing_slash(cls, value: str | None) -> str | None:
        return value.rstrip("/") if value else value


class Config(BaseModel):
    dify: DifyConfig = Field(default_factory=DifyConfig)
    # users / permissions 仅用于首次初始化（导入 SQLite 后以数据库为准）
    users: list[UserConfig] = Field(default_factory=list)
    agents: list[AgentConfig]
    permissions: dict[str, str | list[str]] = Field(default_factory=dict)


class Settings:
    """运行期设置：配置对象 + 环境变量相关的路径/密钥。"""

    def __init__(self) -> None:
        config_path = Path(os.getenv("CUSTOM_CONFIG_PATH") or DEFAULT_CONFIG_PATH)
        if not config_path.is_file():
            raise RuntimeError(
                f"找不到配置文件 {config_path}。\n"
                f"请先复制 config.example.json 为 config.json 并填入真实 API Key：\n"
                f"  cp {BACKEND_DIR / 'config.example.json'} {config_path}"
            )
        self.config_path = config_path
        self.config = Config.model_validate_json(config_path.read_text(encoding="utf-8"))

        # 环境变量覆盖 Dify 地址（方便容器/多环境部署）
        dify_base_url = os.getenv("CUSTOM_DIFY_BASE_URL")
        if dify_base_url:
            self.config.dify.base_url = dify_base_url.rstrip("/")

        self.session_secret = _load_session_secret()
        self.session_ttl_seconds = int(os.getenv("CUSTOM_SESSION_TTL", str(12 * 3600)))
        self.cookie_secure = os.getenv("CUSTOM_COOKIE_SECURE", "").lower() in ("1", "true", "yes")

        audit_db = Path(os.getenv("CUSTOM_AUDIT_DB") or (BACKEND_DIR / "data" / "audit.db"))
        self.audit_db_path = audit_db

        portal_db = Path(os.getenv("CUSTOM_PORTAL_DB") or (BACKEND_DIR / "data" / "portal.db"))
        self.portal_db_path = portal_db

        static_dir = Path(os.getenv("CUSTOM_STATIC_DIR") or (BACKEND_DIR.parent / "frontend" / "dist"))
        self.static_dir = static_dir

        # 文件下载本地留档
        self.file_archive_enabled = os.getenv("CUSTOM_FILE_ARCHIVE", "1").lower() not in (
            "0",
            "false",
            "no",
        )
        self.file_archive_dir = Path(
            os.getenv("CUSTOM_FILE_ARCHIVE_DIR") or (BACKEND_DIR / "data" / "files")
        )
        self.file_archive_max_bytes = int(
            os.getenv("CUSTOM_FILE_ARCHIVE_MAX_MB", "50")
        ) * 1024 * 1024

        cors_origins = os.getenv("CUSTOM_CORS_ORIGINS", "")
        self.cors_origins = [o.strip() for o in cors_origins.split(",") if o.strip()]


def _load_session_secret() -> bytes:
    """会话签名密钥：优先环境变量，否则在本地生成并持久化，避免重启后登录态失效。"""
    env_secret = os.getenv("CUSTOM_SESSION_SECRET")
    if env_secret:
        return env_secret.encode("utf-8")

    secret_file = BACKEND_DIR / ".session_secret"
    if secret_file.is_file():
        return secret_file.read_bytes().strip()

    secret = secrets.token_hex(32).encode("utf-8")
    secret_file.write_bytes(secret)
    return secret


settings = Settings()