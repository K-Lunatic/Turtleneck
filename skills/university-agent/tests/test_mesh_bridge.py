import os
import subprocess
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest import mock

from features import mesh
from features.execution_guard import ExecutionPolicyError, validate_command

RUNNER = Path(__file__).resolve().parents[1] / "scripts" / "run_agent.py"


class MeshGuardTests(unittest.TestCase):
    def test_granting_access_needs_confirm(self):
        for action in sorted(mesh.GRANTS):
            with self.subTest(action=action), self.assertRaises(ExecutionPolicyError):
                validate_command(Namespace(command="mesh", mesh_args=[action, "x"]))
            validate_command(Namespace(command="mesh", mesh_args=[action, "x", "--confirm"]))

    def test_daemon_is_host_only(self):
        with self.assertRaises(ExecutionPolicyError):
            validate_command(Namespace(command="mesh", mesh_args=["serve", "--confirm"]))

    def test_read_and_restrict_commands_pass(self):
        for action in ("identity", "status", "peers", "peer-pause", "peer-revoke", "pause-all"):
            validate_command(Namespace(command="mesh", mesh_args=[action]))


class MeshBridgeTests(unittest.TestCase):
    def test_missing_binary_is_unavailable_not_an_error(self):
        with mock.patch.object(mesh, "binary", return_value=None):
            result = mesh.run(["status"])
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "unavailable")

    def test_confirm_flag_is_not_forwarded(self):
        fake = mock.Mock(stdout='{"ok": true}', returncode=0)
        with mock.patch.object(mesh, "binary", return_value=Path("/bin/true")), \
                mock.patch.object(mesh.subprocess, "run", return_value=fake) as run:
            mesh.run(["peer-approve", "abc", "--confirm"])
        self.assertEqual(run.call_args.args[0], ["/bin/true", "peer-approve", "abc"])

    @unittest.skipUnless(mesh.binary(), "turtleneck-mesh not built")
    def test_runner_round_trip(self):
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, TURTLENECK_MESH_DIR=home, TURTLENECK_MESH_INSECURE_TEST_KEYSTORE="1")
            done = subprocess.run([sys.executable, str(RUNNER), "mesh", "identity", "--alias", "t"],
                                  capture_output=True, text=True, env=env, timeout=60)
            self.assertIn('"ok":true', done.stdout, done.stderr)
            blocked = subprocess.run([sys.executable, str(RUNNER), "mesh", "peer-approve", "0" * 32],
                                     capture_output=True, text=True, env=env, timeout=60)
            self.assertNotEqual(blocked.returncode, 0)
            self.assertIn("EXECUTION_POLICY_BLOCKED", blocked.stdout)


if __name__ == "__main__":
    unittest.main()
