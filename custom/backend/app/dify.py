"""Dify 对话代理：服务端持有 API Key，SSE 原样透传，同时收集审计所需信息。"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator

import httpx

logger = logging.getLogger(__name__)


def sse_event(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def friendly_network_error(exc: Exception) -> str:
    """把底层网络异常转成用户能看懂的提示。"""
    text = str(exc).lower()
    if "getaddrinfo" in text or "name or service not known" in text or "nodename nor servname" in text:
        return "无法解析 Dify 域名（DNS 失败），请检查网络/VPN 或 hosts 配置"
    if isinstance(exc, httpx.TimeoutException) or "timed out" in text:
        return "连接 Dify 超时，请检查网络/VPN 或服务是否正常"
    if isinstance(exc, httpx.ConnectError):
        return "无法连接 Dify 服务（网络不可达），请检查网络/VPN 或服务地址"
    return f"无法连接 Dify：{exc}"


class ChatProxy:
    """对单个 Dify 应用的 streaming 调用。

    用法：
        proxy = ChatProxy(...)
        async for chunk in proxy.run():
            yield chunk   # 已经是 SSE 文本块，直接下发给浏览器
        # proxy.completed / proxy.answer_parts / proxy.total_tokens 供审计使用
    """

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        query: str,
        conversation_id: str,
        username: str,
        portal_user_name: str,
        connect_timeout: float = 10.0,
        read_timeout: float = 300.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.query = query
        self.conversation_id = conversation_id
        self.username = username
        self.portal_user_name = portal_user_name
        self.connect_timeout = connect_timeout
        self.read_timeout = read_timeout

        # 以下字段在流式过程中逐步填充，供审计使用
        self.answer_parts: list[str] = []
        # Agent 型应用通过 agent_message 分片下发，最后可能再补一个完整 message
        self.agent_parts: list[str] = []
        self.message_id = ""
        self.total_tokens: int | None = None
        self.completed = False
        self.upstream_status: int | None = None

    def _payload(self) -> dict:
        return {
            "inputs": {"portal_user": self.portal_user_name},  # 可在 Dify 提示词/工具中引用
            "query": self.query,
            "response_mode": "streaming",
            "conversation_id": self.conversation_id or "",
            "user": self.username,  # Dify 日志里的 user 即门户用户
        }

    async def run(self) -> AsyncIterator[str]:
        timeout = httpx.Timeout(
            connect=self.connect_timeout,
            read=self.read_timeout,
            write=30.0,
            pool=10.0,
        )
        url = f"{self.base_url}/chat-messages"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                async with client.stream(
                    "POST", url, json=self._payload(), headers=headers
                ) as response:
                    self.upstream_status = response.status_code
                    if response.status_code >= 400:
                        body = (await response.aread()).decode("utf-8", "replace")
                        logger.warning(
                            "Dify 返回错误 status=%s body=%s",
                            response.status_code,
                            body[:500],
                        )
                        yield sse_event(
                            {
                                "event": "error",
                                "message": f"Dify 返回 {response.status_code}",
                                "detail": body[:500],
                            }
                        )
                        return

                    buffer = ""
                    async for chunk in response.aiter_text():
                        # Dify 使用 \n\n 分隔事件；统一换行以兼容 \r\n
                        buffer += chunk.replace("\r\n", "\n")
                        while "\n\n" in buffer:
                            block, buffer = buffer.split("\n\n", 1)
                            if block.strip():
                                self._consume_block(block)
                                yield block + "\n\n"
                    if buffer.strip():
                        self._consume_block(buffer)
                        yield buffer.rstrip("\n") + "\n\n"

            self.completed = True
        except httpx.HTTPError as exc:
            logger.warning("Dify 连接异常: %s", exc)
            yield sse_event({"event": "error", "message": friendly_network_error(exc)})
        except Exception as exc:  # 兜底，避免代理线程把异常直接抛给 ASGI
            logger.exception("Dify 代理异常")
            yield sse_event({"event": "error", "message": f"代理异常: {exc}"})

    def _consume_block(self, block: str) -> None:
        for line in block.split("\n"):
            line = line.strip()
            if not line.startswith("data:"):
                continue
            raw = line[len("data:") :].strip()
            if not raw:
                continue
            try:
                event = json.loads(raw)
            except json.JSONDecodeError:
                continue
            etype = event.get("event")
            if etype == "message":
                self.answer_parts.append(str(event.get("answer") or ""))
                self.conversation_id = event.get("conversation_id") or self.conversation_id
                self.message_id = event.get("message_id") or self.message_id
            elif etype == "agent_message":
                chunk = str(event.get("answer") or "")
                if chunk:
                    self.agent_parts.append(chunk)
                self.conversation_id = event.get("conversation_id") or self.conversation_id
                self.message_id = event.get("message_id") or self.message_id
            elif etype == "message_replace":
                # 内容审核等场景 Dify 会用完整内容替换
                self.answer_parts = [str(event.get("answer") or "")]
                self.agent_parts = []
                self.conversation_id = event.get("conversation_id") or self.conversation_id
            elif etype == "message_end":
                self.conversation_id = event.get("conversation_id") or self.conversation_id
                self.message_id = event.get("message_id") or self.message_id
                metadata = event.get("metadata") or {}
                usage = metadata.get("usage") or {}
                tokens = usage.get("total_tokens")
                if isinstance(tokens, int):
                    self.total_tokens = tokens
            elif etype == "error":
                logger.warning("Dify 流内错误: %s", event.get("message"))

    @property
    def answer(self) -> str:
        # message 事件是完整答案，优先使用；仅有 agent_message 分片时用分片拼接
        if self.answer_parts:
            return "".join(self.answer_parts)
        return "".join(self.agent_parts)