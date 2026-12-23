#!/usr/bin/env python3
"""Saved-secret commands for a host app (Lapal's Keychain list).

Secrets arrive only as JSON on stdin, never as arguments, and replies carry no
secret values. Usage: vault_cli.py put-tls|activate-tls|forget-tls|list  < request.json
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from features.secret_boundary import redact_output
from providers import credentials


def run(command: str, request: dict) -> dict:
    site = credentials.site_key(request.get("site") or credentials.DEFAULT_SITE)
    alias = credentials.normalize_alias(request.get("alias"))
    if command in {"activate-tls", "forget-tls", "put-tls"} and not str(request.get("alias") or "").strip():
        raise ValueError("계정 이름을 입력해 주세요.")
    if command == "activate-tls":
        credentials.set_active_alias(alias, site)
        return {"ok": True, "site": site, "alias": alias}
    if command == "put-tls":
        username = str(request.get("username") or "").strip()
        password = str(request.get("password") or "")
        if not username or not password:
            raise ValueError("아이디와 비밀번호를 모두 입력해 주세요.")
        accounts = credentials.list_accounts(site)
        if any(a["alias"].casefold() == alias.casefold() and
               (a["alias"] != alias or a["username"] != username) for a in accounts):
            raise ValueError("이미 다른 계정이 쓰는 이름입니다. 새 이름을 입력해 주세요.")
        if not any(a["alias"] == alias for a in accounts) and credentials.profile_db_path(site, alias).exists():
            raise ValueError("기존 학습 기록이 있는 이름입니다. 새 이름을 입력해 주세요.")
        credentials.save(username, password, alias, site, preserve_active=True)
        return {"ok": True, "site": site, "alias": alias, "username": username}
    if command == "forget-tls":
        credentials.forget_account(alias, site)
        return {"ok": True, "site": site, "alias": alias}
    if command == "list":
        profiles = [{key: item[key] for key in ("site", "alias", "username", "active") if key in item}
                    for item in credentials.list_profiles()]
        return {"ok": True, "profiles": profiles}
    raise ValueError(f"unknown command: {command}")


def main() -> int:
    command = sys.argv[1] if len(sys.argv) == 2 else ""
    try:
        if sys.stdin.isatty():
            raise ValueError("요청은 stdin JSON으로만 받아요.")
        request = json.loads(sys.stdin.read() or "{}")
        if not isinstance(request, dict):
            raise ValueError("요청은 JSON 객체여야 해요.")
        result = run(command, request)
    except ValueError as error:
        result = {"ok": False, "error": str(error)}
    except Exception:
        result = {"ok": False, "error": "계정 저장소에 접근할 수 없어요."}
    print(json.dumps(redact_output(result), ensure_ascii=False))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
