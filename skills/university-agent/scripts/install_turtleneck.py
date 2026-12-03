#!/usr/bin/env python3
"""Detect supported local agents and optionally install Turtleneck through their official CLIs."""
from __future__ import annotations

import argparse
import json
import platform
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

REPO = 'K-Lunatic/Turtleneck'
SKILL_URL = 'https://github.com/K-Lunatic/Turtleneck.git'
SOURCE_REF_API = 'https://api.github.com/repos/K-Lunatic/Turtleneck/commits/turtleneck'
ZIP_URL = 'https://github.com/K-Lunatic/Turtleneck/archive/{ref}.zip'
MAX_SOURCE_BYTES = 50 * 1024 * 1024

INSTALLERS = {
    'codex': {
        'command': 'codex',
        'install': [['codex', 'plugin', 'marketplace', 'add', REPO, '--ref', 'turtleneck'],
                    ['codex', 'plugin', 'add', 'university-agent@turtleneck']],
        'verify': ['codex', 'plugin', 'list'],
    },
    'claude': {
        'command': 'claude',
        'install': [['claude', 'plugin', 'marketplace', 'add', REPO],
                    ['claude', 'plugin', 'install', 'university-agent@turtleneck']],
        'verify': ['claude', 'plugin', 'list'],
    },
    'gemini': {
        'command': 'gemini',
        'install': [['gemini', 'skills', 'install', SKILL_URL, '--path', 'skills/university-agent', '--scope', 'user']],
        'verify': ['gemini', 'skills', 'list', '--all'],
    },
    'antigravity': {
        'command': 'agy',
        'install': [['agy', 'plugin', 'install', SKILL_URL]],
        'verify': ['agy', 'plugin', 'list'],
    },
}


def detect() -> dict:
    python_command = next((name for name in ('python3', 'python', 'py') if shutil.which(name)), None)
    git_command = shutil.which('git')
    agents = {}
    for name, item in INSTALLERS.items():
        path = shutil.which(item['command'])
        version = None
        if path:
            version = _version(item['command'])
        agents[name] = {'installed': bool(path), 'path': path, 'version': version}
    return {
        'platform': platform.system().lower(),
        'architecture': platform.machine().lower(),
        'python': bool(python_command),
        'pythonCommand': python_command,
        'pythonVersion': _version(python_command) if python_command else None,
        'git': bool(git_command),
        'gitPath': git_command,
        'agents': agents,
        'bundleRuntime': bool(getattr(sys, 'frozen', False)),
    }


def _version(command: str | None) -> str | None:
    """Read only a short executable version; never invokes a shell or reads secrets."""
    if not command:
        return None
    try:
        result = subprocess.run([command, '--version'], capture_output=True, text=True,
                                timeout=5, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    line = next((item.strip() for item in (result.stdout or result.stderr).splitlines() if item.strip()), None)
    return line[:160] if line else None


def _next_steps(state: dict) -> list[str]:
    """Return platform-specific, non-secret actions for a first-time user."""
    installed = [name for name, item in state['agents'].items() if item['installed']]
    if installed:
        return ['사용할 AI 실행 환경을 고른 뒤 --apply를 실행하세요.']
    if state.get('bundleRuntime'):
        return ['Codex CLI 또는 Claude Code CLI를 설치·로그인한 뒤 --apply를 실행하세요.']
    if not state.get('python'):
        return ['GitHub Release에서 Python이 포함된 무설치 번들을 내려받아 실행하세요.',
                '대화형 사용에는 Codex CLI 또는 Claude Code CLI도 별도로 설치·로그인해야 해요.']
    return ['Codex CLI 또는 Claude Code CLI를 설치·로그인한 뒤 --apply를 실행하세요.']


def _run(command: list[str], *, timeout: int = 120) -> tuple[bool, str]:
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as error:
        return False, str(error)
    output = (result.stdout or result.stderr or '').strip()
    return result.returncode == 0, output


def _codex_marketplace_registered() -> bool:
    """Avoid adding a second marketplace with the same name."""
    ok, output = _run([
        'codex', 'plugin', 'marketplace', 'list', '--json'
    ], timeout=15)
    if not ok:
        return False
    try:
        marketplaces = json.loads(output).get('marketplaces', [])
    except (TypeError, ValueError):
        return False
    return any(item.get('name') == 'turtleneck' for item in marketplaces if isinstance(item, dict))


def _local_source() -> Path | None:
    root = Path(__file__).resolve().parents[3]
    return root if (root / 'plugin.json').is_file() else None


def _pinned_archive_url(metadata: dict) -> str:
    ref = str(metadata.get('sha', '')).lower()
    if len(ref) != 40 or any(char not in '0123456789abcdef' for char in ref):
        raise ValueError('터틀넥 원본 커밋을 확인하지 못했어요.')
    return ZIP_URL.format(ref=ref)


def _download_source() -> tuple[tempfile.TemporaryDirectory, Path]:
    temp = tempfile.TemporaryDirectory(prefix='turtleneck-install-')
    archive = Path(temp.name) / 'turtleneck.zip'
    try:
        request = urllib.request.Request(SOURCE_REF_API, headers={'Accept': 'application/vnd.github+json',
                                                                    'User-Agent': 'TurtleneckInstaller/1.0'})
        with urllib.request.urlopen(request, timeout=20) as response:
            archive_url = _pinned_archive_url(json.load(response))
        request = urllib.request.Request(archive_url, headers={'User-Agent': 'TurtleneckInstaller/1.0'})
        with urllib.request.urlopen(request, timeout=30) as response, archive.open('wb') as output:
            length = response.headers.get('Content-Length')
            if length and int(length) > MAX_SOURCE_BYTES:
                raise ValueError('터틀넥 설치 파일이 예상보다 커서 중단했어요.')
            remaining = MAX_SOURCE_BYTES
            while remaining:
                chunk = response.read(min(1024 * 1024, remaining))
                if not chunk:
                    break
                output.write(chunk)
                remaining -= len(chunk)
            if remaining == 0 and response.read(1):
                raise ValueError('터틀넥 설치 파일이 예상보다 커서 중단했어요.')
        with zipfile.ZipFile(archive) as bundle:
            members = bundle.namelist()
            if any(Path(member).is_absolute() or '..' in Path(member).parts for member in members):
                raise ValueError('설치 파일의 경로가 안전하지 않아 중단했어요.')
            bundle.extractall(temp.name)
        roots = [Path(temp.name) / member.rstrip('/') for member in members
                 if member.count('/') == 1 and member.endswith('/')]
        root = next((candidate for candidate in roots if (candidate / 'plugin.json').is_file()), None)
        if root is None:
            raise ValueError('터틀넥 설치 파일의 구조를 확인하지 못했어요.')
        return temp, root
    except Exception:
        temp.cleanup()
        raise


def _source_without_git() -> tuple[tempfile.TemporaryDirectory | None, Path | None, str | None]:
    local = _local_source()
    if local:
        return None, local, 'local ZIP/폴더 경로'
    try:
        temp, source = _download_source()
        return temp, source, 'GitHub ZIP'
    except (OSError, ValueError, zipfile.BadZipFile, urllib.error.URLError) as error:
        return None, None, str(error)


def _commands(agent: str, source: Path | None) -> list[list[str]]:
    if source is None:
        return INSTALLERS[agent]['install']
    source = str(source)
    if agent == 'codex':
        return [['codex', 'plugin', 'marketplace', 'add', source],
                ['codex', 'plugin', 'add', 'university-agent@turtleneck']]
    if agent == 'claude':
        return [['claude', 'plugin', 'marketplace', 'add', source],
                ['claude', 'plugin', 'install', 'university-agent@turtleneck']]
    if agent == 'gemini':
        return [['gemini', 'skills', 'install', str(Path(source) / 'skills' / 'university-agent'), '--scope', 'user']]
    return [['agy', 'plugin', 'install', source]]


def install(agent: str) -> dict:
    info = INSTALLERS[agent]
    if not shutil.which(info['command']):
        return {'agent': agent, 'status': 'UNAVAILABLE', 'message': f'{info["command"]}를 찾지 못했어요.'}
    temporary = None
    source = None
    mode = None
    if not shutil.which('git'):
        temporary, source, mode = _source_without_git()
        if source is None:
            return {'agent': agent, 'status': 'FAILED',
                    'message': f'Git이 없고 ZIP 설치도 준비하지 못했어요: {mode}'}
    try:
        commands = _commands(agent, source)
        if agent == 'codex' and source is None and _codex_marketplace_registered():
            # A previous install already registered the remote marketplace.  Adding it
            # again creates duplicate names and can leave `plugin add` waiting forever.
            commands[0] = ['codex', 'plugin', 'marketplace', 'upgrade', 'turtleneck']
        for command in commands:
            ok, message = _run(command)
            if not ok:
                return {'agent': agent, 'status': 'FAILED', 'message': message or '공식 설치 명령이 실패했어요.'}
        ok, message = _run(info['verify'])
        return {'agent': agent, 'status': 'READY' if ok else 'VERIFY_FAILED',
                'message': message or ('설치와 확인을 마쳤어요.' if ok else '설치 후 목록 확인에 실패했어요.'),
                **({'source': mode} if mode else {})}
    finally:
        if temporary:
            temporary.cleanup()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='터틀넥 공식 설치 환경 확인 및 명시적 등록')
    parser.add_argument('--agent', choices=tuple(INSTALLERS), action='append', help='등록할 에이전트; 생략하면 설치된 에이전트')
    parser.add_argument('--apply', action='store_true', help='공식 설치 명령을 실제로 실행')
    args = parser.parse_args(argv)
    state = detect()
    selected = args.agent or [name for name, item in state['agents'].items() if item['installed']]
    if not args.apply:
        print(json.dumps({'status': 'CHECKED', 'environment': state, 'selected': selected,
                          'nextSteps': _next_steps(state),
                          'message': '설치를 진행하려면 사용자가 --apply를 선택해야 해요.'}, ensure_ascii=False))
        return 0
    if not selected:
        print(json.dumps({
            'status': 'UNAVAILABLE',
            'environment': state,
            'results': [],
            'message': '지원되는 에이전트를 찾지 못했어요. Codex, Claude Code, Gemini CLI 또는 Antigravity CLI 중 하나를 먼저 설치해 주세요.',
        }, ensure_ascii=False))
        return 1
    results = [install(name) for name in selected]
    failed = any(item['status'] != 'READY' for item in results)
    print(json.dumps({'status': 'FAILED' if failed else 'READY', 'environment': state, 'results': results}, ensure_ascii=False))
    if not failed:
        print('설치가 끝났어요. 도움이 됐다면 GitHub에서 별 하나만 눌러 주세요: https://github.com/K-Lunatic/Turtleneck')
    return int(failed)


if __name__ == '__main__':
    raise SystemExit(main())
