#!/bin/zsh
# 雙擊啟動導線測試 GUI（第一次執行會自動建立 Python 環境）
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  echo "第一次執行：建立 Python 環境並安裝套件，請稍候…"
  if command -v uv >/dev/null 2>&1; then
    uv venv .venv && uv pip install --python .venv/bin/python -r requirements.txt
  else
    python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
  fi || { echo "安裝失敗，請參考 README。按 Enter 關閉。"; read; exit 1; }
fi
exec ./.venv/bin/python cable_test_gui.py
