#!/bin/zsh
# Double-clickable first-run helper. It never installs Python or an AI host silently.
set -e

ROOT="$(cd "$(dirname "$0")" && pwd)"
BUNDLE="${ROOT}/turtleneck/turtleneck"
SOURCE="${ROOT}/skills/university-agent/scripts/install_turtleneck.py"

if [[ -x "$BUNDLE" ]]; then
  exec "$BUNDLE" skills/university-agent/scripts/install_turtleneck.py "$@"
fi

if command -v python3 >/dev/null 2>&1; then
  exec python3 "$SOURCE" "$@"
fi

cat >&2 <<'EOF'
터틀넥 설치기를 실행하려면 Python이 필요합니다.
Python을 따로 설치하지 않으려면 GitHub Release에서 macOS 무설치 번들을 받아
압축을 푼 뒤 그 폴더의 설치기를 다시 실행하세요.
Codex CLI 또는 Claude Code CLI도 대화형 사용 전에 별도로 설치·로그인해야 합니다.
EOF
exit 2
