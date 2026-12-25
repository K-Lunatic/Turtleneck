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
        raise ExecutionPolicyError(
            "원격 활동·문항 변경은 미리보기만으로 저장하지 않아요. 대상과 변경 내용을 확인한 뒤 --apply를 지정해 주세요."
        )
    if command == "mesh":
        from features.mesh import GRANTS, HOST_ONLY

        mesh_args = list(getattr(args, "mesh_args", None) or [])
        action = mesh_args[0] if mesh_args else ""
        if action in HOST_ONLY:
            raise ExecutionPolicyError("Mesh 데몬은 앱이 직접 실행해요. 실행기에서는 시작하지 않아요.")
        if action in GRANTS and "--confirm" not in mesh_args:
            raise ExecutionPolicyError(
                "다른 기기에 접근을 허용하는 명령이에요. 사용자가 두 기기의 확인 코드를 비교해 승인한 뒤 --confirm을 지정해 주세요."
            )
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


def validate_script_invocation(script: str, argv: list[str]) -> None:
    """Enforce the same boundary when a script is launched directly.

    Markdown guidance is useful for an agent, but it is not a security boundary:
    users and agents can invoke a Python entry point without ``run_agent.py``.
    High-impact remote writers therefore call this small entry hook before
    parsing credentials or opening a session.  It deliberately validates only
    command shape; secrets are still handled by the credential providers.
    """
    values = {"script": script, "argv": argv}
    _reject_secret_arguments(values)  # catches future secret-shaped wrappers
    for token in argv:
        option = str(token).split("=", 1)[0].lstrip("-")
        if option and _SECRET_NAME.search(option):
            raise ExecutionPolicyError(
                f"보안 정보는 명령 인자로 받지 않아요({token}). 연결 화면과 보호 저장소를 사용해 주세요."
            )
    if script in {
        "control_tls_activities.py",
        "control_tls_quiz_questions.py",
        "update_autonomous_course.py",
        "update_autonomous_section.py",
    } and "--apply" not in argv:
        raise ExecutionPolicyError(
            "원격 변경은 미리보기만으로 저장하지 않아요. 대상과 변경 내용을 확인한 뒤 --apply를 지정해 주세요."
        )
    if script == "restore_moodle_backup.py" and "--execute" in argv and "--apply" not in argv:
        raise ExecutionPolicyError("실제 복구는 --apply와 --execute를 함께 지정해야 해요.")
    if script == "submit_tls_assignment.py" and "--apply" in argv and "--confirm" not in argv:
        raise ExecutionPolicyError("실제 제출은 --confirm 제출을 함께 지정해야 해요.")


__all__ = ["ExecutionPolicyError", "require_apply", "validate_command", "validate_script_invocation"]
