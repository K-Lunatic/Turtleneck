#!/usr/bin/env python3
"""Show pending TLS materials and their local autonomous-course study plan."""
from __future__ import annotations

import argparse
import json
import os
from contextlib import closing
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from features.autonomous_sync import PENDING_KEY, build_plan, remove_pending_ids
from providers.credentials import CONFIG_PATH
from storage.local_db import LocalDatabase


def paths() -> tuple[Path, str]:
    db_path = Path(os.environ.get("UNIVERSITY_AGENT_DB", Path.home() / ".university-agent" / "university.db"))
    user_id = os.environ.get("UNIVERSITY_AGENT_USER_ID")
    if not user_id:
        try:
            user_id = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))["username"]
        except (OSError, ValueError, KeyError, TypeError):
            user_id = ""
    return db_path, user_id


def main() -> int:
    parser = argparse.ArgumentParser(description="TLS 새 자료의 자율강좌 학습 계획 확인")
    parser.add_argument("--plan", action="store_true", help="자료 계획을 표시합니다(기본 동작)")
    parser.add_argument("--json", action="store_true", help="계획을 JSON으로 출력")
    parser.add_argument("--mark-processed", action="store_true", help="반영 검증이 끝난 자료를 대기 목록에서 제거")
    parser.add_argument("--resource-id", action="append", default=[], help="처리 완료한 자료 ID")
    args = parser.parse_args()
    db_path, user_id = paths()
    if not user_id or not db_path.exists():
        print("학교 연결 후 저장된 자료가 있어야 자율강좌 계획을 만들 수 있어요.")
        return 1
    if args.mark_processed and not args.resource_id:
        parser.error("--mark-processed에는 --resource-id가 하나 이상 필요해요.")
    with closing(LocalDatabase(db_path, read_only=not args.mark_processed)) as database:
        if args.mark_processed:
            database.merge_sync_state(user_id, {PENDING_KEY: remove_pending_ids(database.get_sync_state(user_id), set(args.resource_id))})
            print(f"자율강좌 반영을 확인한 자료 {len(set(args.resource_id))}개를 처리 완료했어요.")
            return 0
        plan = build_plan(database.get_courses(user_id), database.get_resources(user_id), database.get_sync_state(user_id))
    if args.json:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return 0
    if not plan["pendingCount"]:
        print("마지막 확인 이후 자율강좌에 넘길 새 자료가 없어요.")
        return 0
    print(f"자율강좌 정리 대기 자료: {plan['pendingCount']}개")
    for group in plan["groups"]:
        print(f"\n{group['courseName']} · {group['week']}")
        for item in group["resources"]:
            print(f"- [{item['status']}] {item['title']}")
    if plan["blocked"]:
        print("\n보류 자료")
        for item in plan["blocked"]:
            print(f"- {item['title']} · {item['reason']}")
    if plan["staleResourceIds"]:
        print(f"\n현재 목록에서 사라진 자료: {len(plan['staleResourceIds'])}개")
    print(f"\n다음 단계: {plan['next']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
