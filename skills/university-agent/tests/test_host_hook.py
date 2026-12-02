import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[3]
HOOK = ROOT / "hooks" / "turtleneck-guard.js"


@unittest.skipUnless(shutil.which("node"), "Node.js is required for host hook tests")
class HostHookTests(unittest.TestCase):
    def run_hook(self, payload):
        env = dict(os.environ, PLUGIN_DATA=str(ROOT / ".hook-test-state"))
        return subprocess.run(
            ["node", str(HOOK)], input=json.dumps(payload), text=True,
            capture_output=True, check=True, env=env,
        ).stdout

    def test_session_start_injects_runtime_contract(self):
        result = json.loads(self.run_hook({"hook_event_name": "SessionStart"}))
        text = result["hookSpecificOutput"]["additionalContext"]
        self.assertIn("TURTLENECK RUNTIME CONTRACT", text)
        self.assertIn("Never put passwords", text)

    def test_pre_tool_use_denies_remote_write_without_apply(self):
        result = json.loads(self.run_hook({
            "hook_event_name": "PreToolUse",
            "tool_input": {"command": "python3 scripts/control_tls_activities.py --course-id 1"},
        }))
        self.assertEqual(result["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_pre_tool_use_denies_secret_argument(self):
        result = json.loads(self.run_hook({
            "hook_event_name": "PreToolUse",
            "tool_input": {"command": "python3 scripts/run_agent.py --password=hidden"},
        }))
        self.assertEqual(result["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_read_only_command_is_allowed(self):
        self.assertEqual(self.run_hook({
            "hook_event_name": "PreToolUse",
            "tool_input": {"command": "python3 scripts/run_agent.py resources"},
        }), "")

    def test_moodle_script_name_is_not_treated_as_a_secret(self):
        self.assertEqual(self.run_hook({
            "hook_event_name": "PreToolUse",
            "tool_input": {"command": "python3 scripts/moodle_teacher.py submissions"},
        }), "")

    def test_invalid_hook_input_fails_closed(self):
        result = subprocess.run(
            ["node", str(HOOK)], input="not-json", text=True,
            capture_output=True, check=True,
            env=dict(os.environ, PLUGIN_DATA=str(ROOT / ".hook-test-state")),
        )
        self.assertEqual(json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_missing_shell_command_fails_closed(self):
        result = json.loads(self.run_hook({"hook_event_name": "PreToolUse", "tool_input": {}}))
        self.assertEqual(result["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_study_hook_denies_visual_question_without_asset(self):
        event = ROOT / '.hook-test-study.json'
        event.write_text(json.dumps({'questions': [{'question': '다음 그래프를 보고 고르세요.', 'images': []}]}), encoding='utf-8')
        self.addCleanup(lambda: event.unlink(missing_ok=True))
        result = json.loads(self.run_hook({
            'hook_event_name': 'PreToolUse',
            'tool_input': {'command': f'python3 scripts/run_agent.py study --event-file "{event}"'},
        }))
        self.assertEqual(result['hookSpecificOutput']['permissionDecision'], 'deny')

    def test_study_hook_allows_question_with_local_asset_reference(self):
        event = ROOT / '.hook-test-study.json'
        event.write_text(json.dumps({'questions': [{'question': '다음 그래프를 보고 고르세요.',
                                                    'images': [{'path': '/tmp/figure.png', 'source': 'generated'}]}]}), encoding='utf-8')
        self.addCleanup(lambda: event.unlink(missing_ok=True))
        self.assertEqual(self.run_hook({
            'hook_event_name': 'PreToolUse',
            'tool_input': {'command': f'python3 scripts/run_agent.py study --event-file "{event}"'},
        }), '')


if __name__ == "__main__":
    unittest.main()
