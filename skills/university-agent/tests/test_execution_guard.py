import unittest
from argparse import Namespace

from features.execution_guard import ExecutionPolicyError, validate_command


class ExecutionGuardTests(unittest.TestCase):
    def test_remote_course_write_requires_apply(self):
        with self.assertRaises(ExecutionPolicyError):
            validate_command(Namespace(command="tls-course-update", apply=False, course_url="https://tls.example", settings=[]))

    def test_remote_course_write_is_allowed_only_with_apply(self):
        validate_command(Namespace(command="tls-course-update", apply=True, course_url="https://tls.example", settings=[]))

    def test_restore_execute_requires_apply(self):
        with self.assertRaises(ExecutionPolicyError):
            validate_command(Namespace(command="tls-backup-restore", execute=True, apply=False))

    def test_secret_cli_values_are_rejected(self):
        with self.assertRaises(ExecutionPolicyError):
            validate_command(Namespace(command="assignments", password="not-safe"))

    def test_read_only_command_is_unchanged(self):
        validate_command(Namespace(command="assignments", unsubmitted=True))


if __name__ == "__main__":
    unittest.main()
