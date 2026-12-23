"""Version checks never overwrite a development checkout."""
import json
import hashlib
import io
import zipfile
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import sys
from contextlib import redirect_stdout
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import update_turtleneck


class UpdateTests(unittest.TestCase):
    def test_semver_check(self):
        self.assertTrue(update_turtleneck.is_newer("0.5.0", "0.4.2"))
        self.assertFalse(update_turtleneck.is_newer("0.4.2", "0.4.2"))

    def test_check_reads_remote_metadata_without_downloading_archive(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "plugin.json").write_text(json.dumps({"version": "0.4.2"}), encoding="utf-8")
            cache = root / "update.json"
            with patch.object(update_turtleneck, "package_root", return_value=root), \
                 patch.object(update_turtleneck, "_fetch", return_value=b'{"version":"0.5.0"}'), \
                 patch.object(update_turtleneck, "_cache_path", return_value=cache):
                result = update_turtleneck.check(force=True)
            self.assertEqual(result["status"], "UPDATE_AVAILABLE")
            self.assertTrue(cache.is_file())

    def test_daily_cache_avoids_rechecking_the_network(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "plugin.json").write_text(json.dumps({"version": "0.4.2"}), encoding="utf-8")
            cache = root / "update.json"
            cache.write_text(json.dumps({
                "checkedAt": datetime.now(timezone.utc).isoformat(),
                "remoteVersion": "0.5.0",
            }), encoding="utf-8")
            with patch.object(update_turtleneck, "package_root", return_value=root), \
                 patch.object(update_turtleneck, "_cache_path", return_value=cache), \
                 patch.object(update_turtleneck, "_fetch", side_effect=AssertionError("daily cache should be reused")):
                result = update_turtleneck.check()
            self.assertEqual(result["status"], "UPDATE_AVAILABLE")
            self.assertEqual(update_turtleneck.CHECK_INTERVAL_SECONDS, 24 * 60 * 60)

    def test_check_prefers_latest_release_tag_over_stale_branch_metadata(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "plugin.json").write_text(json.dumps({"version": "0.6.2"}), encoding="utf-8")
            cache = root / "update.json"
            with patch.object(update_turtleneck, "package_root", return_value=root), \
                 patch.object(update_turtleneck, "_fetch", side_effect=[b'{"tag_name":"v0.6.4"}', AssertionError("branch metadata should not be read")]), \
                 patch.object(update_turtleneck, "_cache_path", return_value=cache):
                result = update_turtleneck.check(force=True)
            self.assertEqual(result["status"], "UPDATE_AVAILABLE")
            self.assertEqual(result["remoteVersion"], "0.6.4")

    def test_apply_skips_git_checkout(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "plugin.json").write_text(json.dumps({"version": "0.4.2"}), encoding="utf-8")
            (root / ".git").mkdir()
            with patch.object(update_turtleneck, "package_root", return_value=root):
                result = update_turtleneck.apply_update()
            self.assertEqual(result["status"], "SKIPPED")

    def test_update_keeps_both_hosts_in_sync_and_uses_the_check_cache(self):
        archive = io.BytesIO()
        prefix = 'Turtleneck-turtleneck/'
        with zipfile.ZipFile(archive, 'w') as bundle:
            bundle.writestr(prefix + 'skills/university-agent/SKILL.md', 'new skill')
            bundle.writestr(prefix + 'plugin.json', '{"version":"0.5.0"}')
            bundle.writestr(prefix + '.claude-plugin/plugin.json', '{"version":"0.5.0"}')
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            target = root / 'skills/university-agent'
            target.mkdir(parents=True)
            (target / 'SKILL.md').write_text('old skill')
            (root / 'plugin.json').write_text('{"version":"0.4.2"}')
            (root / '.claude-plugin').mkdir()
            (root / '.claude-plugin/plugin.json').write_text('{"version":"0.4.2"}')
            digest = hashlib.sha256(archive.getvalue()).hexdigest()
            release = json.dumps({
                'tag_name': 'v0.5.0',
                'assets': [
                    {'name': 'turtleneck-source.zip', 'browser_download_url': 'https://release/source.zip'},
                    {'name': 'turtleneck-source.sha256', 'browser_download_url': 'https://release/source.sha256'},
                ],
            }).encode()
            with patch.object(update_turtleneck, 'package_root', return_value=root), patch.object(update_turtleneck, 'skill_root', return_value=target), patch.object(update_turtleneck, 'check', return_value={'status': 'UPDATE_AVAILABLE', 'remoteVersion': '0.5.0'}) as check, patch.object(update_turtleneck, '_fetch', side_effect=[release, archive.getvalue(), f'{digest}  turtleneck-source.zip\n'.encode()]):
                result = update_turtleneck.apply_update()
            self.assertEqual(result['status'], 'UPDATED')
            check.assert_called_once_with(force=False)
            self.assertEqual((target / 'SKILL.md').read_text(), 'new skill')
            for path in ('plugin.json', '.claude-plugin/plugin.json'):
                self.assertEqual(json.loads((root / path).read_text())['version'], '0.5.0')

    def test_archive_paths_cannot_escape_staging_directory(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, 'w') as bundle:
            bundle.writestr('../outside.txt', 'must not be written')
        with tempfile.TemporaryDirectory() as folder:
            with zipfile.ZipFile(io.BytesIO(archive.getvalue())) as bundle:
                with self.assertRaises(ValueError):
                    update_turtleneck._extract_archive(bundle, Path(folder))
            self.assertFalse((Path(folder).parent / 'outside.txt').exists())

    def test_auto_only_checks_and_apply_is_explicit(self):
        with patch.object(update_turtleneck, 'check', return_value={'status': 'CURRENT', 'message': '최신'}) as check, \
             patch.object(update_turtleneck, 'apply_update') as apply_update:
            with patch.object(sys, 'argv', ['update_turtleneck.py', '--auto']), redirect_stdout(io.StringIO()):
                self.assertEqual(update_turtleneck.main(), 0)
            check.assert_called_once_with(force=False)
            apply_update.assert_not_called()
        with patch.object(update_turtleneck, 'apply_update', return_value={'status': 'CURRENT', 'message': '최신'}) as apply_update:
            with patch.object(sys, 'argv', ['update_turtleneck.py', '--apply']), redirect_stdout(io.StringIO()):
                self.assertEqual(update_turtleneck.main(), 0)
            apply_update.assert_called_once_with(force=False)
        with patch.object(update_turtleneck, 'check', return_value={'status': 'CURRENT', 'message': '최신'}) as check:
            with patch.object(sys, 'argv', ['update_turtleneck.py']), redirect_stdout(io.StringIO()):
                self.assertEqual(update_turtleneck.main(), 0)
            check.assert_called_once_with(force=False)

    def test_claude_package_matches_shared_skill_and_codex_version(self):
        repo = ROOT.parents[1]
        codex = json.loads((repo / 'plugin.json').read_text())
        claude = json.loads((repo / '.claude-plugin/plugin.json').read_text())
        marketplace = json.loads((repo / '.claude-plugin/marketplace.json').read_text())
        self.assertEqual(claude['name'], codex['name'])
        self.assertEqual(claude['version'], codex['version'])
        plugin = marketplace['plugins'][0]
        self.assertEqual(plugin['name'], claude['name'])
        self.assertEqual((repo / plugin['source']).resolve(), repo.resolve())
        self.assertTrue((ROOT / 'references/claude-code.md').is_file())
        self.assertTrue((ROOT / 'references/gemini.md').is_file())


if __name__ == "__main__":
    unittest.main()

class OptInTests(unittest.TestCase):
    def test_startup_install(self):
        with patch.dict(update_turtleneck.os.environ, {'TURTLENECK_AUTO_UPDATE':'1'}), patch.object(
                update_turtleneck, 'apply_update', return_value={'status':'UPDATED','message':'ok'}) as apply, patch.object(
                sys, 'argv', ['update_turtleneck.py','--auto']), redirect_stdout(io.StringIO()):
            self.assertEqual(update_turtleneck.main(), 0)
            apply.assert_called_once_with(force=False)

    def test_persistent_opt_in_and_out(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(update_turtleneck, 'package_root', return_value=Path(folder)), redirect_stdout(io.StringIO()):
            for flag, expected in [('--enable-auto', True), ('--disable-auto', False)]:
                with patch.object(sys, 'argv', ['update_turtleneck.py', flag]):
                    self.assertEqual(update_turtleneck.main(), 0)
                self.assertEqual((Path(folder) / '.turtleneck-auto-update').is_file(), expected)
