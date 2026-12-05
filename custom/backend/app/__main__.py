"""python -m app 启动入口。

如果当前解释器缺少依赖（例如误用了系统 Python），但项目里存在 .venv，
会自动用 .venv 里的 Python 重新启动，避免 `ModuleNotFoundError: uvicorn`。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def _venv_python() -> Path:
    root = Path(__file__).resolve().parent.parent
    if os.name == "nt":
        return root / ".venv" / "Scripts" / "python.exe"
    return root / ".venv" / "bin" / "python"


def main() -> None:
    try:
        import uvicorn
    except ModuleNotFoundError:
        venv_python = _venv_python()
        if venv_python.is_file() and Path(sys.executable).resolve() != venv_python.resolve():
            print(f"[portal] 当前 Python 缺少依赖，自动切换到 {venv_python}", flush=True)
            raise SystemExit(
                subprocess.call([str(venv_python), "-m", "app", *sys.argv[1:]])
            )
        raise

    uvicorn.run(
        "app.main:app",
        host=os.getenv("CUSTOM_HOST", "127.0.0.1"),
        port=int(os.getenv("CUSTOM_PORT", "8787")),
        reload=os.getenv("CUSTOM_RELOAD", "").lower() in ("1", "true", "yes"),
    )


if __name__ == "__main__":
    main()