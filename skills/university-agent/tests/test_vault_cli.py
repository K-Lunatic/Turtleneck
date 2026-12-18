import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from providers import credentials

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "vault_cli.py"
sys.path.insert(0, str(SCRIPT.parent))
import vault_cli  # noqa: E402


class FakeKeychain:
    """In-memory stand-in for the OS secret store."""

    def __init__(self):
        self.items = {}

    def patches(self):
        return (
            patch.object(credentials, "_save_keychain_secret", side_effect=lambda s, a, v: self.items.__setitem__((s, a), v)),
            patch.object(credentials, "_read_keychain_secret", side_effect=self.read),
            patch.object(credentials, "_delete_keychain_secret", side_effect=lambda s, a: self.items.pop((s, a), None)),
        )

    def read(self, service, account):
        if (service, account) not in self.items:
            raise KeyError(account)
        return self.items[(service, account)]


@unittest.skipIf(os.name == "nt", "macOS/Linux Keychain path")
class VaultCliTests(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        base = Path(self.home.name) / ".university-agent"
        self.keychain = FakeKeychain()
        self.stack = [
            patch.object(credentials, "CONFIG_PATH", base / "tls-account.json"),
            patch.object(credentials, "SESSION_PATH", base / "tls-session.json"),
            *self.keychain.patches(),
        ]
        for p in self.stack:
            p.start()

    def tearDown(self):
        for p in reversed(self.stack):
            p.stop()
        self.home.cleanup()

    def test_put_then_forget_one_account_keeps_the_other(self):
        vault_cli.run("put-tls", {"alias": "main", "username": "student", "password": "pw-1"})
        vault_cli.run("put-tls", {"alias": "second", "username": "other", "password": "pw-2"})
        self.assertEqual(credentials.load_active_alias(), "main")
        with self.assertRaises(ValueError):
            vault_cli.run("put-tls", {"alias":"main", "username":"another", "password":"test"})
        vault_cli.run("activate-tls", {"alias":"second"})
        self.assertEqual(credentials.load_active_alias(), "second")
        self.assertEqual(credentials.load("main"), ("student", "pw-1"))
        aliases = {p["alias"] for p in vault_cli.run("list", {})["profiles"]}
        self.assertEqual(aliases, {"main", "second"})

        vault_cli.run("forget-tls", {"alias": "main"})
        aliases = {p["alias"] for p in vault_cli.run("list", {})["profiles"]}
        self.assertEqual(aliases, {"second"})
        self.assertNotIn((credentials.SERVICE, "main"), self.keychain.items)
        self.assertEqual(credentials.load("second"), ("other", "pw-2"))

    def test_forgetting_the_last_account_removes_the_marker_file(self):
        vault_cli.run("put-tls", {"alias": "only", "username": "student", "password": "pw"})
        vault_cli.run("forget-tls", {"alias": "only"})
        self.assertFalse(credentials.CONFIG_PATH.exists())
        self.assertEqual(self.keychain.items, {})

    def test_list_and_errors_never_echo_the_password(self):
        reply = vault_cli.run("put-tls", {"alias": "main", "username": "student", "password": "pw-secret"})
        self.assertNotIn("pw-secret", json.dumps(reply))
        with self.assertRaises(ValueError):
            vault_cli.run("put-tls", {"alias": "main", "username": "student", "password": ""})


class VaultCliProcessTests(unittest.TestCase):
    def test_refuses_a_terminal_and_unknown_commands_as_json(self):
        done = subprocess.run([sys.executable, str(SCRIPT), "nope"], input="{}", capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 1)
        self.assertEqual(json.loads(done.stdout)["ok"], False)


if __name__ == "__main__":
    unittest.main()
