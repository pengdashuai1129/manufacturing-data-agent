"""一命令把用户反馈「不对」的记录转成评测题草稿，追加到 eval/bad-cases-draft.md。

用法：
    uv run python -m app.scripts.export_bad_cases
"""

import argparse
import asyncio
import sys

from app.clients.mysql_client import app_mysql_client_manager
from app.repositories.mysql.app.app_mysql_repository import AppMySQLRepository
from app.services.bad_case_service import DRAFT_PATH, append_bad_cases


async def _export(limit: int, path: str):
    app_mysql_client_manager.init()
    try:
        async with app_mysql_client_manager.session_factory() as session:
            repository = AppMySQLRepository(session)
            records = await repository.list_bad_cases(limit=limit)
    finally:
        await app_mysql_client_manager.close()
    return records, append_bad_cases(records, path=path)


def main():
    parser = argparse.ArgumentParser(description="导出 Bad Case 到评测草稿区")
    parser.add_argument("--limit", type=int, default=1000)
    parser.add_argument("--path", default=str(DRAFT_PATH))
    args = parser.parse_args()

    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    records, result = asyncio.run(_export(args.limit, args.path))
    print(
        f"Bad Case 共 {len(records)} 条：新增 {result['appended']} 条，"
        f"已存在跳过 {result['skipped']} 条 → {result['path']}"
    )


if __name__ == "__main__":
    main()
