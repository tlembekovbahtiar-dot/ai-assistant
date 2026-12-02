#!/usr/bin/env bash
# === EvoMind - запуск на macOS/Linux ===
cd "$(dirname "$0")"
python3 -m pip install -r requirements.txt --quiet
echo "EvoMind запущен -> откройте http://localhost:8000"
python3 -m app.server
