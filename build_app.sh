#!/bin/zsh
# 把 GUI 打包成 macOS .app，並壓成 zip（可上傳到 GitHub Releases）
set -e
cd "$(dirname "$0")"

PY=.venv/bin/python
if [ ! -x "$PY" ]; then
  echo "找不到 .venv，請先執行一次「導線測試.command」或依 README 建立環境。"
  exit 1
fi

echo "==> 安裝 PyInstaller"
if command -v uv >/dev/null 2>&1; then
  uv pip install --python "$PY" -q pyinstaller
else
  "$PY" -m pip install -q pyinstaller
fi

echo "==> 打包"
"$PY" -m PyInstaller --noconfirm --clean CableTester.spec 2>&1 | grep -vE "^[0-9]+ INFO" || true

echo "==> 簽章（ad-hoc）"
# 桌面等資料夾的檔案常帶延伸屬性，會讓 codesign 失敗；Apple Silicon 上未簽章的 app 無法執行
xattr -cr dist/CableTester.app
codesign --force --deep --sign - dist/CableTester.app
codesign --verify --deep --strict dist/CableTester.app && echo "簽章 OK"

ARCH=$(uname -m)
ZIP="dist/CableTester-macOS-${ARCH}.zip"
rm -f "$ZIP"
ditto -c -k --sequesterRsrc --keepParent dist/CableTester.app "$ZIP"

echo ""
echo "完成："
echo "  App : dist/CableTester.app"
echo "  Zip : $ZIP  （上傳到 GitHub Releases 用）"
