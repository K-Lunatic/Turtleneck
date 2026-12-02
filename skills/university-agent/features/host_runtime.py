"""Detect optional local AI hosts without reading credentials or starting a session."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


HOSTS = (
    {
        "id": "codex",
        "label": "Codex CLI",
        "executable": "codex",
        "guide": "https://developers.openai.com/codex/cli/",
    },
    {
        "id": "claude",
        "label": "Claude Code CLI",
        "executable": "claude",
        "guide": "https://code.claude.com/docs/en/quickstart",
    },
)


def _version(executable: str) -> str | None:
    """Read only the CLI version; never pass environment secrets or prompts."""
    try:
        result = subprocess.run(
            [executable, "--version"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    output = (result.stdout or result.stderr or "").strip().splitlines()
    return output[0][:160] if output else None


def detect_hosts() -> list[dict[str, object]]:
    """Return safe availability markers for supported local AI hosts."""
    result = []
    for definition in HOSTS:
        path = shutil.which(definition["executable"])
        result.append({
            "id": definition["id"],
            "label": definition["label"],
            "installed": bool(path),
            "path": str(Path(path).resolve()) if path else None,
            "version": _version(path) if path else None,
            "guide": definition["guide"],
        })
    return result


def host_guidance(preferred: str | None = None) -> dict[str, object]:
    """Build a beginner-friendly status without attempting installation."""
    hosts = detect_hosts()
    installed = [item for item in hosts if item["installed"]]
    missing = [item for item in hosts if not item["installed"]]
    selected = next((item for item in installed if item["id"] == preferred), None)
    if selected is None and preferred in (None, "auto") and installed:
        selected = installed[0]
    if preferred not in (None, "auto") and selected is None:
        message = f"선택한 {preferred} 실행 환경을 찾지 못했어요. 설치하거나 자동 선택으로 바꿔 주세요."
    elif installed:
        message = "사용할 수 있는 AI 실행 환경을 확인했어요. 터틀넥은 설치된 환경을 우선 사용해요."
    else:
        message = "Codex CLI 또는 Claude Code CLI 중 하나를 설치하면 터틀넥을 대화형으로 사용할 수 있어요."
    return {
        "hosts": hosts,
        "ready": bool(selected),
        "preferred": preferred or "auto",
        "selected": selected["id"] if selected else None,
        "message": message,
    }
