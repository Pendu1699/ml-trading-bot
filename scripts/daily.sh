#!/bin/zsh
# Daily job (run by macOS launchd at 8:30am, after the US market closes).
# 1. runs the bot (sync records, safety checks, trade toward targets)
# 2. in PAPER mode only: commits + pushes records/paper/ to GitHub
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
cd "${0:A:h}/.." || exit 1
mkdir -p logs
{
  echo "===== $(date) ====="
  .venv/bin/python -m tradebot run 2>&1 | grep -v "Warning"
  if grep -q '^TRADING_MODE=paper' .env && [ -n "$(git status --porcelain records/paper)" ]; then
    git add records/paper && git commit -q -m "Paper trading log $(date +%F)" && git push -q && echo "Pushed paper log to GitHub"
  fi
  echo
} >> logs/run.log 2>&1
