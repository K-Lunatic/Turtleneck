import unittest
from argparse import Namespace

from features.execution_guard import ExecutionPolicyError, validate_command, validate_script_invocation


class ExecutionGuardTests(unittest.TestCase):
    def test_remote_course_write_requires_apply(self):
        with self.assertRaises(ExecutionPolicyError):
            validate_command(Namespace(command="tls-course-update", apply=False, course_url="https://tls.example", settings=[]))

    def test_remote_course_write_is_allowed_only_with_apply(self):
        validate_command(Namespace(command="tls-course-update", apply=True, course_url="https://tls.example", settings=[]))

    def test_restore_execute_requires_apply(self):
        with self.assertRaises(ExecutionPolicyError):
            validate_command(Namespace(command="tls-backup-restore", execute=True, apply=False))

    def test_activity_and_question_writes_require_apply(self):
        for command in ("tls-activity-control", "tls-quiz-question-control"):
            with self.subTest(command=command), self.assertRaises(ExecutionPolicyError):
                validate_command(Namespace(command=command, apply=False))

    def test_direct_remote_writer_cannot_bypass_runner(self):
        for script in (
            "control_tls_activities.py",
            "control_tls_quiz_questions.py",
            "update_autonomous_course.py",
            "update_autonomous_section.py",
        ):
            with self.subTest(script=script), self.assertRaises(ExecutionPolicyError):
                validate_script_invocation(script, ["--course-id", "65513"])

    def test_direct_restore_and_submission_need_explicit_confirmation(self):
        with self.assertRaises(ExecutionPolicyError):
            validate_script_invocation("restore_moodle_backup.py", ["--execute"])
        with self.assertRaises(ExecutionPolicyError):
            validate_script_invocation("submit_tls_assignment.py", ["--apply"])

    def test_direct_script_rejects_secret_shaped_options(self):
        with self.assertRaises(ExecutionPolicyError):
            validate_script_invocation("sync_tls.py", ["--password=never"])

    def test_secret_cli_values_are_rejected(self):
        with self.assertRaises(ExecutionPolicyError):
            validate_command(Namespace(command="assignments", password="not-safe"))

    def test_read_only_command_is_unchanged(self):
        validate_command(Namespace(command="assignments", unsubmitted=True))


if __name__ == "__main__":
    unittest.main()
