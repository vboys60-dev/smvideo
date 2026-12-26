#!/bin/sh
# 建置 smartcut.app（Apple Silicon、ad-hoc 簽章）。用法：packaging/build.sh [輸出資料夾，預設 dist]
# 需要 Homebrew 的 python@3.15 與 ffmpeg。中間產物與打包用 venv 都在 build/。
set -eu
REPO=$(cd "$(dirname "$0")/.." && pwd)
OUT=$(mkdir -p "${1:-$REPO/dist}" && cd "${1:-$REPO/dist}" && pwd)
PYTHON=${PYTHON:-/opt/homebrew/bin/python3.15}
cd "$REPO"

"$PYTHON" -m venv build/venv
build/venv/bin/pip install --quiet --disable-pip-version-check -r packaging/requirements.txt

rm -rf build/icon.iconset && mkdir -p build/icon.iconset
build/venv/bin/python packaging/make_icon.py build/icon.png
for s in 16 32 128 256 512; do
    sips -z $s $s build/icon.png --out build/icon.iconset/icon_${s}x${s}.png >/dev/null
    sips -z $((s * 2)) $((s * 2)) build/icon.png --out "build/icon.iconset/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns build/icon.iconset -o build/smartcut.icns

# 先輸出到每次新建的唯一資料夾，不可能和 $OUT 相同，所以不會先清掉 $OUT 裡的舊 app
CAND=$(mktemp -d "$REPO/build/candidate.XXXXXX")
trap 'rm -rf "$CAND"' EXIT
build/venv/bin/pyinstaller --noconfirm --clean --log-level WARN --workpath build/pyi --distpath "$CAND" packaging/smartcut.spec
NEW="$CAND/smartcut.app"
# 不得殘留指向 Homebrew、使用者資料夾或 repo 的動態函式庫路徑（install name 與 rpath）
BAD=$(find "$NEW" -type f -print0 | xargs -0 file | grep 'Mach-O' | sed 's/:.*//; s/ (for architecture.*//' | sort -u |
    while IFS= read -r f; do
        { otool -L "$f" | tail -n +2; otool -l "$f" | grep -A2 'cmd LC_RPATH' | grep ' path '; } |
            grep -E "/opt/homebrew|/usr/local|/Users/|$REPO" | sed "s|^|$f:|" || true
    done)
if [ -n "$BAD" ]; then
    printf '殘留外部函式庫路徑：\n%s\n' "$BAD" >&2
    exit 1
fi
codesign --verify --deep --strict "$NEW"
# 全部通過才替換：舊 app 先改名備份，新 app 搬進去失敗就還原
APP="$OUT/smartcut.app"
OLD="$OUT/.smartcut.app.old.$$"
if [ -e "$APP" ]; then mv "$APP" "$OLD"; fi
if mv "$NEW" "$APP"; then
    rm -rf "$OLD"
else
    rm -rf "$APP"
    if [ -e "$OLD" ]; then mv "$OLD" "$APP"; fi
    exit 1
fi
echo "完成：${APP}（$(du -sh "$APP" | cut -f1)，需要 macOS $(plutil -extract LSMinimumSystemVersion raw "$APP/Contents/Info.plist") 以上）"
