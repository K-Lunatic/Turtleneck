import json
import importlib.util
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from scripts import install_turtleneck


_CLI_SPEC = importlib.util.spec_from_file_location(
    'turtleneck_bundle_cli', Path(__file__).parents[3] / 'packaging' / 'turtleneck_cli.py')
_CLI = importlib.util.module_from_spec(_CLI_SPEC)
_CLI_SPEC.loader.exec_module(_CLI)


class InstallTurtleneckTests(unittest.TestCase):
    def test_detect_does_not_install_or_read_secrets(self):
        with patch('scripts.install_turtleneck.shutil.which', side_effect=lambda name: '/usr/bin/' + name), \
             patch('scripts.install_turtleneck._version', return_value='tool 1.0'):
            state = install_turtleneck.detect()
        self.assertTrue(state['python'])
        self.assertTrue(state['git'])
        self.assertIn(state['platform'], {'darwin', 'linux', 'windows'})
        self.assertEqual(state['agents']['codex']['version'], 'tool 1.0')
        self.assertTrue(all(item['installed'] for item in state['agents'].values()))

    def test_detect_explains_clean_machine_without_python_or_ai_host(self):
        with patch('scripts.install_turtleneck.shutil.which', return_value=None):
            state = install_turtleneck.detect()
        self.assertFalse(state['python'])
        self.assertFalse(state['git'])
        self.assertFalse(state['agents']['codex']['installed'])
        self.assertTrue(any('무설치 번들' in item for item in install_turtleneck._next_steps(state)))

    def test_detect_does_not_run_version_command_for_missing_tools(self):
        with patch('scripts.install_turtleneck.shutil.which', return_value=None), \
             patch('scripts.install_turtleneck._version') as version:
            install_turtleneck.detect()
        version.assert_not_called()

    def test_check_is_dry_run(self):
        state = {'python': True, 'agents': {'codex': {'installed': True}, 'claude': {'installed': False}, 'gemini': {'installed': False}, 'antigravity': {'installed': False}}}
        with patch('scripts.install_turtleneck.detect', return_value=state), patch('scripts.install_turtleneck.install') as install, patch('builtins.print') as output:
            self.assertEqual(install_turtleneck.main([]), 0)
        install.assert_not_called()
        self.assertEqual(json.loads(output.call_args.args[0])['status'], 'CHECKED')

    def test_apply_runs_install_and_verification_only_for_selected_agent(self):
        with patch('scripts.install_turtleneck.shutil.which', return_value='/usr/bin/codex'), \
             patch('scripts.install_turtleneck._run', return_value=(True, 'listed')) as run, \
             patch('builtins.print') as output:
            self.assertEqual(install_turtleneck.main(['--agent', 'codex', '--apply']), 0)
        self.assertEqual(run.call_count, 4)
        self.assertIn('별 하나', output.call_args_list[-1].args[0])

    def test_existing_codex_marketplace_is_upgraded_instead_of_added_again(self):
        calls = []

        def run(command, **_kwargs):
            calls.append(command)
            if command[-2:] == ['list', '--json']:
                return True, json.dumps({'marketplaces': [{'name': 'turtleneck'}]})
            return True, 'ok'

        with patch('scripts.install_turtleneck.shutil.which', return_value='/usr/bin/codex'), \
             patch('scripts.install_turtleneck._run', side_effect=run), \
             patch('builtins.print'):
            result = install_turtleneck.install('codex')

        self.assertEqual(result['status'], 'READY')
        self.assertEqual(calls[1], ['codex', 'plugin', 'marketplace', 'upgrade', 'turtleneck'])
        self.assertEqual(calls[2], ['codex', 'plugin', 'add', 'university-agent@turtleneck'])

    def test_apply_does_not_claim_success_without_an_agent(self):
        state = {'python': False, 'agents': {
            'codex': {'installed': False}, 'claude': {'installed': False}, 'gemini': {'installed': False}, 'antigravity': {'installed': False},
        }}
        with patch('scripts.install_turtleneck.detect', return_value=state), patch('builtins.print') as output:
            self.assertEqual(install_turtleneck.main(['--apply']), 1)
        self.assertEqual(json.loads(output.call_args.args[0])['status'], 'UNAVAILABLE')

    def test_missing_git_uses_local_marketplace_path(self):
        calls = []

        def run(command):
            calls.append(command)
            return True, 'ok'

        def which(name):
            return '/usr/bin/codex' if name == 'codex' else None

        with patch('scripts.install_turtleneck.shutil.which', side_effect=which), \
             patch('scripts.install_turtleneck._local_source', return_value=Path('/tmp/Turtleneck')), \
             patch('scripts.install_turtleneck._run', side_effect=run):
            result = install_turtleneck.install('codex')

        self.assertEqual(result['status'], 'READY')
        self.assertEqual(calls[0][:4], ['codex', 'plugin', 'marketplace', 'add'])
        self.assertEqual(Path(calls[0][4]).as_posix(), '/tmp/Turtleneck')
        self.assertEqual(calls[1], ['codex', 'plugin', 'add', 'university-agent@turtleneck'])

    def test_zip_source_is_pinned_to_a_full_commit(self):
        sha = 'a' * 40
        self.assertTrue(install_turtleneck._pinned_archive_url({'sha': sha}).endswith(f'/archive/{sha}.zip'))
        with self.assertRaises(ValueError):
            install_turtleneck._pinned_archive_url({'sha': 'turtleneck'})

    def test_antigravity_uses_local_plugin_path_without_git(self):
        calls = []

        def run(command):
            calls.append(command)
            return True, 'ok'

        with patch('scripts.install_turtleneck.shutil.which', side_effect=lambda name: None if name == 'git' else '/usr/bin/agy'), \
             patch('scripts.install_turtleneck._local_source', return_value=Path('/tmp/Turtleneck')), \
             patch('scripts.install_turtleneck._run', side_effect=run):
            result = install_turtleneck.install('antigravity')

        self.assertEqual(result['status'], 'READY')
        self.assertEqual(calls[0][:3], ['agy', 'plugin', 'install'])
        self.assertEqual(Path(calls[0][3]), Path('/tmp/Turtleneck'))

    def test_frozen_cli_exposes_first_run_installer_without_python_command(self):
        with patch.object(_CLI, 'run_script', return_value=0) as run_script, \
             patch.object(sys, 'argv', ['turtleneck', 'install', '--apply']):
            self.assertEqual(_CLI.main(), 0)
        run_script.assert_called_once_with(
            'skills/university-agent/scripts/install_turtleneck.py', ['--apply'])


if __name__ == '__main__':
    unittest.main()
