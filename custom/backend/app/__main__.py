"""python -m app 启动入口。"""

from __future__ import annotations

import os

import uvicorn


def main() -> None:
    uvicorn.run(
        "app.main:app",
        host=os.getenv("CUSTOM_HOST", "127.0.0.1"),
        port=int(os.getenv("CUSTOM_PORT", "8787")),
        reload=os.getenv("CUSTOM_RELOAD", "").lower() in ("1", "true", "yes"),
    )


if __name__ == "__main__":
    main()