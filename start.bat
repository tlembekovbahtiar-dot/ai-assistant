@echo off
REM === EvoMind - запуск ИИ-помощника на Windows ===
where python >nul 2>nul
if errorlevel 1 (
  echo [ОШИБКА] Python не найден. Установите с python.org и поставьте галочку "Add Python to PATH"
  pause
  exit /b 1
)
python -m pip install -r requirements.txt --quiet
echo.
echo ================================================
echo   EvoMind запущен! Откройте в браузере:
echo   http://localhost:8000
echo   (эту окно держите открытым, Ctrl+C - остановить)
echo ================================================
echo.
start "" http://localhost:8000
python -m app.server
pause
