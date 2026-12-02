# Turtleneck desktop release

The desktop bundle is an onedir PyInstaller artifact. It contains its own Python
runtime, but keeps credentials, SQLite databases, cached files and session data
outside the bundle in `~/.university-agent` (macOS) or `%USERPROFILE%\\.university-agent`
(Windows).

## Local unsigned validation

```bash
python3 -m pip install pyinstaller==6.11.1
python3 -m pip install -r packaging/desktop-requirements.txt
pyinstaller packaging/turtleneck.spec --noconfirm --clean
dist/turtleneck/turtleneck --version

# 메뉴 바(macOS)·알림 영역(Windows) 보조 앱
dist/turtleneck/turtleneck companion

# 시험지·점수 대시보드만 열기
dist/turtleneck/turtleneck companion --dashboard

# 메뉴바가 아닌 독립 데스크톱 창으로 열기
dist/turtleneck/turtleneck companion --app

# macOS 메뉴 바 앱으로 실행하려면
pyinstaller packaging/companion.spec --noconfirm --clean
open "dist/Turtleneck Companion.app"

# 독립 데스크톱 앱 번들(macOS)
pyinstaller packaging/companion_app.spec --noconfirm --clean \
  --distpath dist/app --workpath build/app
open "dist/app/Turtleneck.app"

# Windows 알림 영역 앱으로 실행하려면
pyinstaller packaging/companion.spec --noconfirm --clean
dist/companion/turtleneck-companion.exe

# 로그인 시 자동 시작(선택)
dist/turtleneck/turtleneck companion --install-startup
dist/turtleneck/turtleneck companion --uninstall-startup
```

The public release workflow builds both the optional menu-bar/notification-area
companion and a normal desktop-window app. macOS places them in separate app
bundles; Windows exposes separate GUI executables. Both expose the same local
dashboard, profile summary and login flow.
It does
not call the network, school login, or a real account during packaging tests.

The desktop bundle also carries the host hook manifest and runtime guard. A host
that supports lifecycle hooks can enforce the local command contract; the hook
does not open a login window or start synchronization by itself. Hosts without
hooks still use the Python execution guard.

## Public release policy

Public desktop artifacts are intentionally unsigned because no Apple Developer or
Windows code-signing certificate is currently used. macOS may block the first launch
with a Gatekeeper warning, and Windows may show a SmartScreen warning. This means the
operating system cannot verify the publisher signature; it is not a missing-Python
error and it is not proof that the file is safe.

Before extracting or running, confirm that the file came from the official repository
release and compare its SHA-256 value with the published `.sha256` file. Stop if the
checksum differs or the source is unclear.

The companion is optional. It reads profile markers, local file counts and saved exam
summary fields only; it does not display passwords, cookies, session values or exam
question bodies. Its dashboard is loopback-only and uses a per-run access token. The
academic skill remains usable if the companion is not installed.

## Check the AI host before first use

The bundled runtime does not silently install an AI host or read its credentials. Run
the following from the extracted folder to see whether Codex CLI or Claude Code CLI is
available and to open the official installation guidance shown in the result:

```bash
python3 skills/university-agent/scripts/setup_turtleneck.py --host-status
```

The no-install desktop bundle can run the local Turtleneck commands without Python or
Git. An interactive Codex/Claude Code conversation still requires at least one of those
official host applications to be installed and signed in separately.

## First-run installer

The frozen executable exposes the same environment check without requiring Python:

```text
macOS:   ./turtleneck install
Windows: .\turtleneck.exe install
등록 승인: ./turtleneck install --apply
```

The check reports the operating system, architecture, Python and Git availability, and the
detected AI host executable/version. It never reads credentials and never installs Python or an
AI host silently. If the bundle is unavailable, use `install-macos.command` or
`install-windows.ps1`; those wrappers use Python when present and otherwise explain how to get
the official no-install release.

Notifications and login-at-startup are opt-in. Their settings are stored in the local
companion marker, separate from credentials and session data. The startup registration
uses the current user's macOS LaunchAgent or Windows Run key; it never requires administrator access.
