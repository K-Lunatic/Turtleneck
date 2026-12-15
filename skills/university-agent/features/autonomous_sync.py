"""Local handoff from TLS resource changes to the autonomous-course study flow."""
from __future__ import annotations

from collections import defaultdict
import json

from features.learning_plan import week_label


PENDING_KEY = "autonomous_pending_resource_ids"


def pending_ids(state: dict[str, str]) -> set[str]:
    try:
        value = json.loads(state.get(PENDING_KEY, "[]"))
    except (TypeError, ValueError):
        return set()
    return {str(item) for item in value if str(item)} if isinstance(value, list) else set()


def merge_pending_ids(state: dict[str, str], resource_ids: set[str]) -> str:
    return json.dumps(sorted(pending_ids(state) | {str(item) for item in resource_ids if str(item)}), ensure_ascii=False)


def remove_pending_ids(state: dict[str, str], resource_ids: set[str]) -> str:
    return json.dumps(sorted(pending_ids(state) - {str(item) for item in resource_ids if str(item)}), ensure_ascii=False)


def build_plan(courses: list[dict], resources: list[dict], state: dict[str, str]) -> dict:
    course_map = {str(item["id"]): item for item in courses if item.get("id")}
    wanted = pending_ids(state)
    grouped = defaultdict(list)
    blocked = []
    seen = set()
    for item in resources:
        resource_id = str(item.get("id") or "")
        if resource_id not in wanted:
            continue
        seen.add(resource_id)
        entry = {
            "resourceId": resource_id,
            "courseId": item.get("courseId"),
            "title": item.get("title") or item.get("fileName") or "수업자료",
            "fileName": item.get("fileName"),
        }
        if item.get("downloadStatus") == "PROHIBITED":
            blocked.append({**entry, "reason": "다운로드 제한 또는 서버 거부"})
            continue
        entry["status"] = "준비 가능" if item.get("localPath") else "다운로드 필요"
        course = course_map.get(str(item.get("courseId")), {})
        key = (str(item.get("courseId") or ""), week_label(item.get("title"), item.get("fileName")))
        grouped[key].append({**entry, "courseName": course.get("name", "과목 확인 필요")})

    groups = []
    for (course_id, week), items in sorted(grouped.items(), key=lambda pair: (pair[0][0], pair[0][1])):
        groups.append({
            "courseId": course_id,
            "courseName": items[0]["courseName"],
            "week": week,
            "resourceIds": [item["resourceId"] for item in items],
            "resources": items,
            "questionSourceIds": [item["resourceId"] for item in items if item["status"] == "준비 가능"],
        })
    return {
        "pendingCount": len(wanted),
        "groups": groups,
        "blocked": blocked,
        "staleResourceIds": sorted(wanted - seen),
        "next": "준비 가능한 자료를 읽어 주차별 개념 정리와 문제를 만든 뒤 자율강좌 반영 계획을 확인하세요.",
    }
