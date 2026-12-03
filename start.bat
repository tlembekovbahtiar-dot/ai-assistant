@echo off
chcp 65001 >nul
REM === TyrtamAI - запуск ИИ-помощника на Windows ===
cd /d "%~dp0"

set PY=
where py >nul 2>nul && set PY=py -3
if not defined PY (
  where python >nul 2>nul && set PY=python
)
if not defined PY (
  echo [OSHIBKA] Python ne najden!
  echo Ustanovite Python s https://www.python.org/downloads/
  echo I OBYAZATELNO postavte galochku "Add python.exe to PATH" pri ustanovke.
  pause
  exit /b 1
)

echo [1/3] Ustanovka zavisimostej (nuzhen internet, podozhdite)...
%PY% -m pip install -r requirements.txt --quiet --disable-pip-version-check
if errorlevel 1 (
  echo [OSHIBKA] Ne udalos' ustanovit' zavisimosti.
  echo Poprobuyte vrychnuyu: %PY% -m pip install flask requests markdown
  pause
  exit /b 1
)

echo [2/3] Zapusk servera TyrtamAI...
start "" http://localhost:8000

echo ================================================
echo   TyrtamAI zapushchen! Otkroyte v brauzere:
echo   http://localhost:8000
echo   ETO OKNO DERSHITE OTKRYTYM vsyo vremya raboty.
echo   Ctrl+C - ostanovit'.
echo ================================================
%PY% -m app.server
pause
