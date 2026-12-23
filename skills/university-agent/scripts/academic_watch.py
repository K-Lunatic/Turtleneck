#!/usr/bin/env python3
"""Keep local TLS data fresh and surface new academic work on the user's device."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import plistlib
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from features.academic_alerts import collect_alerts, fingerprint, format_alerts, format_daily_report, notice_ids, resource_fingerprint
from features.autonomous_sync import PENDING_KEY, merge_pending_ids
from features.deadlines import deadline
from features.secret_boundary import redact_output
from providers.credentials import load_active_alias, load_username, profile_db_path, site_key
from storage.local_db import LocalDatabase


INTERVAL_SECONDS = 6 * 60 * 60
MORNING_HOUR = 7
MORNING_MINUTE = 0
TASK_NAME = "Turtleneck Academic Watch"
PLIST_NAME = "com.k-lunatic.turtleneck-watch.plist"
COMPANION_STATE_PATH = Path.home() / ".university-agent" / "companion.json"
LOCK_NAME = "academic-watch.lock"
MIN_SCHEDULE_INTERVAL = 5 * 60 * 60
SCHEDULE_JITTER_SECONDS = 15 * 60


def paths() -> tuple[Path, str]:
    base_url = os.environ.get("TLS_BASE_URL", "https://tls.kku.ac.kr")
    alias = os.environ.get("TLS_ACCOUNT_ALIAS") or load_active_alias(site_key(base_url))
    db_path = profile_db_path(base_url, alias)
    user_id = os.environ.get("UNIVERSITY_AGENT_USER_ID")
    if not user_id:
        try:
            user_id = load_username(alias, site_key(base_url))
        except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError):
            user_id = ""
    return db_path, user_id


def notify(message: str) -> None:
    """Best-effort native notification; the DB remains the source of truth."""
    try:
        state = json.loads(COMPANION_STATE_PATH.read_text(encoding="utf-8"))
        if state.get("status") == "INSTALLED" and not state.get("notifications", False):
            return
    except (OSError, ValueError, TypeError):
        pass
    title = "터틀넥"
    body = message.replace("\n", " ")[:240]
    try:
        if sys.platform == "darwin":
            subprocess.run(["osascript", "-e", f'display notification {json.dumps(body, ensure_ascii=False)} with title {json.dumps(title)}'],
                           check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        elif os.name == "nt":
            script = (
                "Add-Type -AssemblyName System.Windows.Forms; "
                "$n=New-Object System.Windows.Forms.NotifyIcon; "
                "$n.Icon=[System.Drawing.SystemIcons]::Information; $n.Visible=$true; "
                f"$n.ShowBalloonTip(10000,{json.dumps(title)},{json.dumps(body)},[System.Windows.Forms.ToolTipIcon]::Info); "
                "Start-Sleep -Seconds 10; $n.Dispose()"
            )
            subprocess.run(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", script],
                           check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
    except (OSError, subprocess.SubprocessError):
        pass


def run_sync(*, academic_only=False) -> tuple[bool, str]:
    mode = ['--academic-only', '--force'] if academic_only else ['--ensure', '--metadata-only']
    try:
        result = subprocess.run([sys.executable, str(Path(__file__).with_name("sync_tls.py")), *mode],
                                capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120)
    except subprocess.TimeoutExpired:
        return False, '학교 확인이 2분 안에 끝나지 않아 최신 데이터를 확인하지 못했어요. 이전 기록으로 추정하지 않을게요.'
    except OSError:
        return False, '학교 확인을 시작하지 못했어요. 이전 기록으로 추정하지 않을게요.'
    if result.returncode:
        detail = next((line.strip() for line in reversed((result.stderr or '').splitlines()) if line.strip()), '')
        if detail:
            return False, f'학교 자료를 새로 확인하지 못했어요. {redact_output(detail[:180])}'
        return False, '학교 자료를 새로 확인하지 못했어요. 이전 기록으로 추정하지 않을게요.'
    autonomous = [line.strip() for line in (getattr(result, 'stdout', '') or '').splitlines()
                  if line.strip().startswith('자율강좌')]
    return True, '\n'.join(autonomous)


def _lock_path(db_path: Path) -> Path:
    return db_path.parent / LOCK_NAME


def _acquire_lock(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.write(descriptor, str(os.getpid()).encode('ascii'))
        return descriptor
    except FileExistsError:
        try:
            if time.time() - path.stat().st_mtime > 2 * 60 * 60:
                path.unlink()
                descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                os.write(descriptor, str(os.getpid()).encode('ascii'))
                return descriptor
        except OSError:
            pass
        return None


def _release_lock(path: Path, descriptor) -> None:
    inode = None
    try:
        inode = os.fstat(descriptor).st_ino
        os.close(descriptor)
    finally:
        try:
            # Do not remove a newer process's lock if stale-lock recovery raced us.
            if inode is not None and os.stat(path).st_ino == inode:
                path.unlink(missing_ok=True)
        except OSError:
            pass


def _recently_checked(db_path: Path, user_id: str) -> bool:
    try:
        with closing(LocalDatabase(db_path, read_only=True)) as database:
            value = database.get_sync_state(user_id).get('watch_checked_at')
        return bool(value and (datetime.now(timezone.utc) - datetime.fromisoformat(value)).total_seconds() < MIN_SCHEDULE_INTERVAL)
    except (OSError, sqlite3.Error, ValueError, TypeError):
        return False


def run_once(*, sync: bool = True, send_notification: bool = True, force_report: bool = False,
             daily_report=False, scheduled: bool = False) -> int:
    db_path, user_id = paths()
    if not user_id or not db_path.exists():
        print("터틀넥 자동 확인을 시작하려면 학교 연결을 먼저 마쳐 주세요.")
        return 1
    lock_path = _lock_path(db_path)
    lock = _acquire_lock(lock_path)
    if lock is None:
        print('이미 학교 확인이 진행 중이라 이번 실행은 겹치지 않게 건너뛰었어요.')
        return 0
    try:
        if scheduled and _recently_checked(db_path, user_id):
            print('최근에 학교를 확인해서 중복 실행을 건너뛰었어요.')
            return 0
        if scheduled:
            # Deterministic per-device spread avoids a morning burst without random retry storms.
            delay = int.from_bytes(hashlib.sha256(user_id.encode()).digest()[:2], 'big') % SCHEDULE_JITTER_SECONDS
            if delay:
                time.sleep(delay)
        return _run_once(sync=sync, send_notification=send_notification,
                         force_report=force_report, daily_report=daily_report)
    finally:
        _release_lock(lock_path, lock)


def _run_once(*, sync: bool = True, send_notification: bool = True, force_report: bool = False, daily_report=False) -> int:
    db_path, user_id = paths()
    if not user_id or not db_path.exists():
        print("터틀넥 자동 확인을 시작하려면 학교 연결을 먼저 마쳐 주세요.")
        return 1
    started = datetime.now(timezone.utc)
    if daily_report and not sync:
        print('일일 보고는 새로 확인한 학교 정보가 필요해요. 이전 기록으로 추정하지 않을게요.')
        return 1
    if sync:
        print('학교에서 최신 상태를 확인하고 있어요… 파일을 받지 않고 먼저 살펴볼게요.', flush=True)
        ok, message = run_sync(academic_only=daily_report)
        if not ok:
            print(message)
            return 1
        if message:
            print(message)
            if send_notification:
                notify(message)
    try:
        with closing(LocalDatabase(db_path, read_only=True)) as database:
            state = database.get_sync_state(user_id)
            if daily_report:
                checked = deadline(state.get('academic_checked_at'))
                if checked is None or checked < started or checked > datetime.now(timezone.utc):
                    print('이번 확인에서 최신 데이터 저장을 확인하지 못했어요. 이전 기록으로 추정하지 않을게요.')
                    return 1
                print(format_daily_report(database, user_id, state['academic_checked_at']))
                return 0
            data = collect_alerts(database, user_id)
        previous_fingerprint = state.get("watch_alert_fingerprint")
        previous_notice_ids = set(json.loads(state.get("watch_notice_ids", "[]")))
        previous_resources = json.loads(state.get("watch_resource_fingerprint", "{}"))
        current_notice_ids = set(notice_ids(data))
        data["newNotices"] = [item for item in data["notices"] if item["id"] in current_notice_ids - previous_notice_ids] if previous_notice_ids else []
        current_resources = resource_fingerprint(data)
        data["resourceChanges"] = [] if not previous_resources else [
            item for item in data.get("resources", [])
            if current_resources.get(str(item.get("id"))) != previous_resources.get(str(item.get("id")))
        ]
        changed_resource_ids = {str(item.get("id")) for item in data["resourceChanges"] if item.get("id")}
        current_pending = json.loads(merge_pending_ids(state, changed_resource_ids))
        data["autonomousPendingCount"] = len(current_pending)
        changed = force_report or previous_fingerprint is None or previous_fingerprint != fingerprint(data) or bool(data["resourceChanges"])
        report = format_alerts(data, changed=changed)
        with closing(LocalDatabase(db_path)) as database:
            database.merge_sync_state(user_id, {
                "watch_alert_fingerprint": fingerprint(data),
                "watch_notice_ids": json.dumps(sorted(current_notice_ids), ensure_ascii=False),
                "watch_resource_fingerprint": json.dumps(current_resources, ensure_ascii=False, sort_keys=True),
                PENDING_KEY: json.dumps(current_pending, ensure_ascii=False),
                "watch_checked_at": datetime.now(timezone.utc).isoformat(),
            })
        if report:
            print(report)
            if send_notification:
                notify(report)
        else:
            print("새로 확인할 학사 변경이 없어요.")
        return 0
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
        print("저장된 학교 정보를 읽지 못했어요. 연결 상태와 저장 권한을 확인해 주세요.")
        return 1


def _plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / PLIST_NAME


def install_schedule() -> str:
    script = Path(__file__).resolve()
    if sys.platform == "darwin":
        path = _plist_path()
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        payload = {
            "Label": "com.k-lunatic.turtleneck-watch",
            "ProgramArguments": [sys.executable, str(script), "--once", "--scheduled"],
            "RunAtLoad": True,
            "StartInterval": INTERVAL_SECONDS,
            "StartCalendarInterval": {"Hour": MORNING_HOUR, "Minute": MORNING_MINUTE},
            "ThrottleInterval": 300,
            "ProcessType": "Background",
            "LowPriorityIO": True,
            "StandardOutPath": str(path.parent / "turtleneck-watch.log"),
            "StandardErrorPath": str(path.parent / "turtleneck-watch.error.log"),
        }
        temporary = path.with_suffix(path.suffix + ".tmp")
        with temporary.open("wb") as stream:
            plistlib.dump(payload, stream, fmt=plistlib.FMT_XML)
        os.replace(temporary, path)
        subprocess.run(["launchctl", "unload", str(path)], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run(["launchctl", "load", str(path)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        return f"매일 오전 {MORNING_HOUR:02d}:{MORNING_MINUTE:02d}와 6시간 간격으로 자동 확인을 켰어요. ({path})"
    if os.name == "nt":
        command = subprocess.list2cmdline([sys.executable, str(script), "--once", "--scheduled"])
        subprocess.run(["schtasks", "/Create", "/SC", "MINUTE", "/MO", "360", "/ST", f"{MORNING_HOUR:02d}:{MORNING_MINUTE:02d}", "/TN", TASK_NAME, "/TR", command, "/F"],
                       check=True, capture_output=True, text=True)
        return f"오전 {MORNING_HOUR:02d}:{MORNING_MINUTE:02d}부터 6시간 간격으로 자동 확인을 켰어요."
    raise RuntimeError("이 운영체제의 예약 작업은 아직 지원하지 않아요.")


def uninstall_schedule() -> str:
    if sys.platform == "darwin":
        path = _plist_path()
        subprocess.run(["launchctl", "unload", str(path)], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        path.unlink(missing_ok=True)
        return "자동 확인을 껐어요."
    if os.name == "nt":
        subprocess.run(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return "자동 확인을 껐어요."
    return "이 운영체제에는 등록된 예약 작업이 없어요."


def main() -> int:
    parser = argparse.ArgumentParser(description="터틀넥 로컬 학사 자동 확인")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true", help="빠른 동기화 후 학사 변경 확인")
    mode.add_argument("--report", action="store_true", help="저장된 학사 상태만 표시")
    mode.add_argument('--daily-report', action='store_true', help='과제·강의만 새로 확인하고 전체 과목별 보고; 파일·공지 제외')
    mode.add_argument("--install", action="store_true", help="운영체제 예약 작업 등록")
    mode.add_argument("--uninstall", action="store_true", help="운영체제 예약 작업 해제")
    parser.add_argument("--show-current", action="store_true", help="변경이 없어도 현재 할 일을 표시")
    parser.add_argument("--scheduled", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.install:
        try:
            print(install_schedule())
            return 0
        except (OSError, RuntimeError, subprocess.SubprocessError) as error:
            print(f"자동 확인을 등록하지 못했어요. {error}")
            return 1
    if args.uninstall:
        print(uninstall_schedule())
        return 0
    return run_once(sync=not args.report, send_notification=not (args.report or args.daily_report),
                    force_report=args.report or args.show_current, daily_report=args.daily_report,
                    scheduled=args.scheduled)


if __name__ == "__main__":
    raise SystemExit(main())
