"""Bridge to the optional native `turtleneck-mesh` binary (docs/PEER_MESH_RFC.md).

Mesh is optional like the Rust parsers: without the binary every command
reports `unavailable` and the rest of Turtleneck is unaffected.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
NAME = "turtleneck-mesh.exe" if os.name == "nt" else "turtleneck-mesh"

# Commands that let another device in. The runner requires --confirm for these.
GRANTS = frozenset({"pair-accept", "peer-approve", "peer-resume", "resume-all"})
# The daemon is started by the host app, never through the model-facing runner.
HOST_ONLY = frozenset({"serve"})


def binary() -> Path | None:
    candidates = [os.environ.get("TURTLENECK_MESH_BIN")]
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        candidates.append(str(Path(bundle) / NAME))
    candidates += [str(ROOT / "native" / "mesh" / "target" / "release" / NAME), shutil.which(NAME)]
    for candidate in candidates:
        if candidate and Path(candidate).is_file() and os.access(candidate, os.X_OK):
            return Path(candidate)
    return None


def run(argv: list[str]) -> dict:
    argv = [a for a in argv if a != "--confirm"]
    exe = binary()
    if exe is None:
        return {"ok": False, "status": "unavailable",
                "error": "Mesh 구성요소(turtleneck-mesh)가 설치되지 않았어요. 다른 터틀넥 기능은 그대로 사용할 수 있어요."}
    try:
        done = subprocess.run([str(exe), *argv], capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "Mesh 명령이 30초 안에 끝나지 않았어요."}
    try:
        return json.loads(done.stdout)
    except json.JSONDecodeError:
        return {"ok": False, "error": "Mesh 응답을 읽지 못했어요.", "exitCode": done.returncode}
