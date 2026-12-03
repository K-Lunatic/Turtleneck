# Standalone desktop window for the local Turtleneck dashboard.
from pathlib import Path
import sys

from PyInstaller.building.build_main import Analysis, EXE, PYZ
if sys.platform == "darwin":
    from PyInstaller.building.osx import BUNDLE
from PyInstaller.utils.hooks import collect_all


ROOT = Path(SPEC).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "university-agent"))
datas, binaries, hiddenimports = [], [], [
    "pystray", "PIL", "PIL.Image", "sqlite3", "zoneinfo", "zoneinfo._common", "zoneinfo._tzpath",
]
for package in ("webview",):
    package_datas, package_binaries, package_hiddenimports = collect_all(package)
    datas.extend(package_datas)
    binaries.extend(package_binaries)
    hiddenimports.extend(package_hiddenimports)
datas.extend([
    (str(ROOT / "skills" / "university-agent"), "skills/university-agent"),
    (str(ROOT / "plugin.json"), "."),
    (str(ROOT / "skills" / "university-agent" / "assets" / "turtleneck.png"), "assets"),
    (str(ROOT / "skills" / "university-agent" / "assets" / "companion.html"), "assets"),
])

a = Analysis(
    [str(ROOT / "skills" / "university-agent" / "scripts" / "companion.py")],
    pathex=[str(ROOT), str(ROOT / "skills" / "university-agent")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name="turtleneck-app", console=False)
if sys.platform == "darwin":
    BUNDLE(
        exe,
        name="Turtleneck.app",
        bundle_identifier="org.k-lunatic.turtleneck.app",
        info_plist={"LSUIElement": False, "CFBundleDisplayName": "Turtleneck"},
    )
