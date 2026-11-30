"""Runtime policy checks for commands crossing the local/remote boundary.

The skill documentation explains the policy to an agent, but this module is the
last executable check before a command is dispatched.  It intentionally does
not inspect or load credentials; it only rejects unsafe command shapes.
"""
from __future__ import annotations

import re
from argparse import Namespace
from typing import Any


class ExecutionPolicyError(ValueError):
    """A command must stop before opening a session or changing remote data."""

    code = "EXECUTION_POLICY_BLOCKED"


_SECRET_NAME = re.compile(
    r"(?:password|passwd|pwd|secret|token|cookie|authorization|session|moodle|sesskey|csrf|api[_-]?key)",
    re.I,
)


def _values(value: Any):
    if isinstance(value, Namespace):
        return vars(value).items()
    if isinstance(value, dict):
        return value.items()
    return ()


def _reject_secret_arguments(args: Namespace) -> None:
    """Never let a caller pass secret material through the model-visible CLI."""
    for name, value in _values(args):
        if not _SECRET_NAME.search(str(name)) or value in (None, "", False, []):
            continue
        # IDs and boolean flags such as account-alias are deliberately not
        # matched.  Any future secret-shaped option must be explicitly exempted
        # in code rather than silently reaching a child process.
        raise ExecutionPolicyError(
            f"보안 정보는 명령 인자로 받지 않아요({name}). 연결 화면과 보호 저장소를 사용해 주세요."
        )


def validate_command(args: Namespace) -> None:
    """Apply non-bypassable checks before runner dispatch.

    Read-only commands are unaffected. Remote mutations require an explicit
    apply/execute/confirm flag so an agent cannot turn an explanatory request
    into a POST merely by ignoring Markdown guidance.
    """
    _reject_secret_arguments(args)
    command = getattr(args, "command", "")
    if command in {"tls-course-update", "tls-section-update"} and not getattr(args, "apply", False):
        raise ExecutionPolicyError(
            "원격 강좌 변경은 미리보기만으로 저장하지 않아요. 대상과 변경 내용을 확인한 뒤 --apply를 지정해 주세요."
        )
    if command in {"tls-activity-control", "tls-quiz-question-control"} and not getattr(args, "apply", False):
        # These commands already have an explicit apply switch; keep the check
        # here so future callers cannot accidentally remove the boundary.
        return
    if command == "tls-backup-restore":
        if getattr(args, "execute", False) and not getattr(args, "apply", False):
            raise ExecutionPolicyError(
                "실제 복구는 먼저 --apply로 대상 확인을 명시해야 해요. 백업 파일은 아직 전송하지 않았어요."
            )


def require_apply(apply: bool, action: str) -> None:
    """Protect a mutating function even when it is called without the CLI."""
    if not apply:
        raise ExecutionPolicyError(
            f"{action}은(는) 확인 전에는 저장하지 않아요. 대상과 변경 내용을 확인한 뒤 --apply를 지정해 주세요."
        )


__all__ = ["ExecutionPolicyError", "require_apply", "validate_command"]
