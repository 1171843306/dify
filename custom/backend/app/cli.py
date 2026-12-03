"""命令行工具：生成密码哈希。

用法（在 custom/backend 下）：
    python -m app.cli hash-password
    python -m app.cli hash-password --password 'your-password'
"""

from __future__ import annotations

import argparse
import getpass
import sys

from .security import hash_password


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description="Dify 门户运维工具")
    subparsers = parser.add_subparsers(dest="command", required=True)

    hash_parser = subparsers.add_parser(
        "hash-password", help="生成 pbkdf2 密码哈希，用于 config.json 的 users[].password"
    )
    hash_parser.add_argument("--password", help="密码明文；不传则交互输入")

    args = parser.parse_args(argv)

    if args.command == "hash-password":
        password = args.password or getpass.getpass("密码: ")
        if not password:
            print("密码不能为空", file=sys.stderr)
            return 1
        print(hash_password(password))
        return 0

    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())