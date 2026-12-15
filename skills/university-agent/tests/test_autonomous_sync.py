import json
import unittest

from features.autonomous_sync import PENDING_KEY, build_plan, merge_pending_ids, remove_pending_ids


class AutonomousSyncTests(unittest.TestCase):
    def test_pending_ids_are_merged_without_losing_older_material(self):
        state = {PENDING_KEY: json.dumps(["old"])}
        self.assertEqual(json.loads(merge_pending_ids(state, {"new"})), ["new", "old"])
        self.assertEqual(json.loads(remove_pending_ids({PENDING_KEY: json.dumps(["old", "new"])}, {"old"})), ["new"])

    def test_plan_groups_ready_missing_and_blocked_material(self):
        plan = build_plan(
            [{"id": "c1", "name": "클라우드 컴퓨팅"}],
            [
                {"id": "r1", "courseId": "c1", "title": "3주차 네트워크", "fileName": "w3.pdf", "localPath": "/tmp/w3.pdf", "downloadStatus": "DOWNLOADED"},
                {"id": "r2", "courseId": "c1", "title": "4주차 저장소", "fileName": "w4.pdf", "downloadStatus": "NOT_DOWNLOADED"},
                {"id": "r3", "courseId": "c1", "title": "5주차 제한자료", "fileName": "w5.pdf", "downloadStatus": "PROHIBITED"},
            ],
            {PENDING_KEY: json.dumps(["r1", "r2", "r3", "missing"])},
        )
        self.assertEqual(plan["pendingCount"], 4)
        self.assertEqual([group["week"] for group in plan["groups"]], ["3주차", "4주차"])
        self.assertEqual(plan["groups"][0]["questionSourceIds"], ["r1"])
        self.assertEqual(plan["blocked"][0]["resourceId"], "r3")
        self.assertEqual(plan["staleResourceIds"], ["missing"])


if __name__ == "__main__":
    unittest.main()
