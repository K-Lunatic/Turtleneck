#!/usr/bin/env python3
"""One installation, one private onboarding flow; keep each service's data separate."""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'integrations/everytime/scripts'))

from providers import credentials
from providers.credentials import CONFIG_PATH, load_username
from scripts.sync_tls import _saved_sync_state, open_connection_terminal
from scripts.academic_watch import install_schedule, uninstall_schedule
from everytime_cache import default_path, scope_key
from features.secret_boundary import redact_output
from features.host_runtime import host_guidance
from storage.private_files import atomic_write_text, private_dir


COMPANION_STATE_PATH = Path.home() / '.university-agent' / 'companion.json'


def companion_status() -> dict[str, str]:
    """Read only the local companion preference; never reads credentials."""
    try:
        state = json.loads(COMPANION_STATE_PATH.read_text(encoding='utf-8'))
        value = state.get('status')
        if value in {'DECLINED', 'INSTALLED'}:
            return {'status': value}
    except (OSError, ValueError, TypeError):
        pass
    return {'status': 'OFFER'}


def host_preference() -> str:
    try:
        state = json.loads(COMPANION_STATE_PATH.read_text(encoding='utf-8'))
        value = state.get('hostPreference')
        return value if value in {'auto', 'codex', 'claude'} else 'auto'
    except (OSError, ValueError, TypeError):
        return 'auto'


def set_host_preference(value: str) -> None:
    if value not in {'auto', 'codex', 'claude'}:
        raise ValueError('지원하지 않는 AI 실행 환경이에요.')
    state = {}
    try:
        loaded = json.loads(COMPANION_STATE_PATH.read_text(encoding='utf-8'))
        if isinstance(loaded, dict):
            state = loaded
    except (OSError, ValueError, TypeError):
        pass
    state['hostPreference'] = value
    private_dir(COMPANION_STATE_PATH.parent)
    atomic_write_text(COMPANION_STATE_PATH, json.dumps(state, ensure_ascii=False) + '\n')


def decline_companion() -> dict[str, str]:
    private_dir(COMPANION_STATE_PATH.parent)
    atomic_write_text(COMPANION_STATE_PATH, json.dumps({'status': 'DECLINED'}, ensure_ascii=False) + '\n')
    return {'status': 'DECLINED'}


def status() -> dict:
    """Only inspect account metadata and existing DBs, never passwords or cookies."""
    tls = {'status': 'NEEDS_LOGIN'}
    try:
        if CONFIG_PATH != credentials.CONFIG_PATH:
            marker = json.loads(CONFIG_PATH.read_text(encoding='utf-8'))
            profiles = marker.get('profiles') if isinstance(marker.get('profiles'), dict) else {}
            active = marker.get('activeAlias', 'default')
            user = profiles.get(active, {}).get('username') or marker['username']
        else:
            user = load_username()
        username = os.environ.get('TLS_USERNAME')
        if username and username != user:
            raise ValueError('A different account was requested')
        db = Path(os.environ.get('UNIVERSITY_AGENT_DB', Path.home() / '.university-agent/university.db'))
        saved = _saved_sync_state(db, user)
        tls['status'] = 'READY' if {'course_ids', 'course_fingerprints'} <= saved.keys() else 'NEEDS_SETUP'
    except (PermissionError, sqlite3.Error):
        tls = {'status': 'UNAVAILABLE', 'message': '학교 저장소를 읽지 못했어요. 접근 권한과 저장 상태를 먼저 확인해 주세요.'}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    eta = {'status': 'NEEDS_SETUP'}
    db = default_path()
    if db.is_file():
        try:
            with closing(sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True)) as connection:
                row = connection.execute('SELECT payload_json, fetched_at FROM cache_entries WHERE area=? AND scope_json=?',
                                         ('setup', scope_key({'view': 'initial'}))).fetchone()
            if row:
                report = json.loads(row[0])
                eta = {'status': report['status'], 'cachedAt': row[1],
                       **{key: report.get(key, 0) for key in ('courseCount', 'scheduleItemCount', 'reviewCount')}}
                # An interrupted setup must not leave a permanent "please wait" state.
                if eta['status'] == 'RUNNING' and (datetime.now(timezone.utc) - datetime.fromisoformat(row[1])).total_seconds() > 600:
                    eta['status'] = 'PARTIAL'
        except (sqlite3.Error, OSError, ValueError, KeyError, TypeError):
            eta = {'status': 'UNAVAILABLE', 'message': '에타 저장소를 읽지 못했어요. 접근 권한과 저장 상태를 먼저 확인해 주세요.'}
    return {'tls': tls, 'everytime': eta, 'companion': companion_status(),
            'hosts': host_guidance(host_preference())}


def prepare(only: str | None = None, reconnect: bool = False) -> int:
    # This function runs only in the user's private console, not a captured host PTY.
    current = status()
    failed = False
    for service, label in (('tls', '학교 자료'), ('everytime', '에타 시간표와 강의평')):
        if only and only != service:
            continue
        if current[service]['status'] == 'READY' and not (reconnect and service == 'tls'):
            print(f'{label}는 이미 준비됐어요. 다시 로그인하지 않을게요.', flush=True)
            continue
        print(f'{label}를 준비할게요.', flush=True)
        try:
            if service == 'tls':
                command = [sys.executable, str(ROOT / 'scripts/sync_tls.py'), '--metadata-only']
                command.append('--reconnect' if reconnect else '--ensure')
                result = subprocess.run(command)
                ready = result.returncode == 0 and status()['tls']['status'] == 'READY'
            else:
                from session_store import load
                from everytime import Client, initialize
                from connect import connect
                try:
                    cookies = load()
                    print('저장된 에타 연결을 먼저 사용할게요.', flush=True)
                except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError):
                    print('열리는 공식 화면에서 로그인과 2차 인증을 직접 마쳐주세요.', flush=True)
                    cookies = connect(300)
                # Reuse completed steps even when retrying a partly completed first setup.
                ready = initialize(client=Client(cookies), max_age=-1)['status'] == 'READY'
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
            ready = False
        if not ready:
            failed = True
            print(f'{label}는 아직 준비되지 않았어요. 연결과 저장 권한을 확인해 주세요. 다른 기능은 계속 준비할게요.', flush=True)
        elif service == 'tls' and current[service]['status'] != 'READY':
            try:
                print(install_schedule(), flush=True)
            except (OSError, RuntimeError, subprocess.SubprocessError) as error:
                print(f'학교 자료는 준비됐지만 자동 확인은 아직 켜지 못했어요. {error}', flush=True)
    print('준비를 마쳤어요. 대화로 돌아와 주세요.' if not failed else
          '준비된 기능부터 쓸 수 있어요. 대화에서 아직 연결되지 않은 항목을 확인해 주세요.', flush=True)
    return int(failed)


def main() -> int:
    parser = argparse.ArgumentParser(description='터틀넥 학교·에타 첫 연결')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--status', action='store_true', help='비밀값 없이 준비 상태만 확인')
    mode.add_argument('--run', action='store_true', help='사용자의 별도 터미널에서 직접 설정')
    mode.add_argument('--reconnect', action='store_true', help='TLS 보호 저장소 권한을 명시적으로 다시 연결')
    mode.add_argument('--watch-install', action='store_true', help='6시간마다 학교 자료를 확인하도록 등록')
    mode.add_argument('--watch-uninstall', action='store_true', help='학교 자료 자동 확인 해제')
    mode.add_argument('--companion-decline', action='store_true', help='선택형 보조 앱 권유를 이 기기에서 다시 표시하지 않음')
    mode.add_argument('--host-status', action='store_true', help='Codex·Claude Code CLI 설치 상태만 확인')
    mode.add_argument('--host-select', choices=('auto', 'codex', 'claude'), help='기본으로 사용할 AI 실행 환경 선택')
    parser.add_argument('--only', choices=('tls', 'everytime'), help='빠진 연결 하나만 준비')
    args = parser.parse_args()
    if args.host_status:
        guidance = host_guidance(host_preference())
        print(json.dumps(redact_output(guidance), ensure_ascii=False, indent=2))
        return 0 if guidance['ready'] else 1
    if args.host_select:
        guidance = host_guidance(args.host_select)
        if not guidance['ready']:
            print(guidance['message'])
            return 1
        set_host_preference(args.host_select)
        print(f"{args.host_select}를 기본 AI 실행 환경으로 기억할게요.")
        return 0
    if args.watch_install:
        try:
            print(install_schedule())
            return 0
        except (OSError, RuntimeError, subprocess.SubprocessError) as error:
            print(f'자동 확인을 등록하지 못했어요. {error}')
            return 1
    if args.watch_uninstall:
        print(uninstall_schedule())
        return 0
    if args.companion_decline:
        print(json.dumps({'companion': decline_companion(),
                          'message': '보조 앱은 설치하지 않기로 저장했어요. 핵심 기능은 계속 사용할 수 있어요.'}, ensure_ascii=False))
        return 0
    if args.run:
        result = prepare(args.only, reconnect=args.reconnect)
        return result
    current = status()
    print(json.dumps(redact_output(current), ensure_ascii=False))
    services = ('tls', 'everytime')
    if args.status or all(current[key]['status'] == 'READY' for key in services if not args.only or key == args.only):
        return 0
    if any(current[key]['status'] in ('RUNNING', 'UNAVAILABLE') for key in services if not args.only or key == args.only):
        print('이미 진행 중이거나 저장소 확인이 필요해요. 새 연결창을 열지 않을게요.')
        return 1
    command = [sys.executable, str(Path(__file__).resolve()), '--run']
    if args.only:
        command += ['--only', args.only]
    if args.reconnect:
        command.append('--reconnect')
    try:
        open_connection_terminal(command)
    except (OSError, subprocess.SubprocessError, SystemExit):
        print('연결창을 열지 못했어요. 별도 터미널에서 실행해 주세요: ' + subprocess.list2cmdline(command))
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
