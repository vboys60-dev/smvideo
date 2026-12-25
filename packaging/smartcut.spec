# PyInstaller 設定。由 build.sh 呼叫（需要先產生 build/smartcut.icns）。
import re
import shutil
import subprocess
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, copy_metadata

REPO = Path(SPECPATH).parent
VERSION = re.search(r'^version = "([^"]+)"', (REPO / "pyproject.toml").read_text(encoding="utf-8"), re.M)[1]

binaries = []
for name in ("ffmpeg", "ffprobe"):
    found = shutil.which(name, path="/opt/homebrew/bin")
    if not found:
        raise SystemExit(f"找不到 /opt/homebrew/bin/{name}，請先 brew install ffmpeg")
    binaries.append((found, "."))

datas = [
    (str(REPO / "smartcut" / "web"), "smartcut/web"),
    (str(REPO / "smartcut" / "data"), "smartcut/data"),
    (str(Path(SPECPATH) / "LICENSES-NOTICE.txt"), "licenses"),
    *collect_data_files("docx"),
]
# dist-info 內含各 Python 套件的授權文字
for package in ("fastapi", "uvicorn", "python-docx", "pydantic", "pywebview"):
    datas += copy_metadata(package, recursive=True)

a = Analysis(
    [str(Path(SPECPATH) / "app_main.py")],
    pathex=[str(REPO)],
    binaries=binaries,
    datas=datas,
    excludes=["anthropic", "tkinter"],  # Claude API（路徑 C）不打包：Finder 開啟的 app 拿不到金鑰環境變數
)

# 收進來的每個 Homebrew 函式庫，附上它的授權檔與 SBOM（內有原始碼下載網址與版本）
cellars = set()
for _dest, source, _kind in a.binaries:
    parts = Path(source).resolve().parts
    if "Cellar" in parts:
        i = parts.index("Cellar")
        cellars.add(Path(*parts[: i + 3]))
for root in sorted(cellars):
    for f in root.iterdir():
        if f.is_file() and re.match(r"(?i)(copying|licen[cs]e|copyright|patents|sbom\.spdx)", f.name):
            a.datas.append((f"licenses/{root.parent.name}-{root.name}/{f.name}", str(f), "DATA"))

# Homebrew 的 bottle 只保證能在建置它的 macOS 版本以上執行；用實際收進來的檔案算出下限
minimum = max(
    (
        tuple(map(int, v.split(".")))
        for _dest, source, _kind in a.binaries
        for v in re.findall(r"minos ([\d.]+)", subprocess.run(["otool", "-l", source], capture_output=True, text=True).stdout)
    ),
)

exe = EXE(PYZ(a.pure), a.scripts, [], exclude_binaries=True, name="smartcut", console=False, target_arch="arm64")
coll = COLLECT(exe, a.binaries, a.datas, name="smartcut")
app = BUNDLE(
    coll,
    name="smartcut.app",
    icon=str(REPO / "build" / "smartcut.icns"),
    bundle_identifier="local.smartcut",
    version=VERSION,
    info_plist={
        "NSHighResolutionCapable": True,
        "LSMinimumSystemVersion": ".".join(map(str, minimum)),
        "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
        **{
            f"NS{folder}UsageDescription": "smartcut 需要讀寫你選的影片、字幕、大綱與輸出資料夾。"
            for folder in ("DesktopFolder", "DocumentsFolder", "DownloadsFolder", "RemovableVolumes", "NetworkVolumes")
        },
    },
)
