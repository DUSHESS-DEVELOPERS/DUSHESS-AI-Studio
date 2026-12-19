@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0" || exit /b 1
set "VER="
set "PYTHON=%LocalAppData%\Programs\Python\Python314\python.exe"
if exist "%PYTHON%" goto launch
set "PYTHON=%ProgramFiles%\Python314\python.exe"
if exist "%PYTHON%" goto launch
where py.exe >nul 2>nul
if errorlevel 1 goto fallback
py -3.14 -c "import sys" >nul 2>nul
if errorlevel 1 goto fallback
set "PYTHON=py"
set "VER=-3.14"
goto launch
:fallback
set "PYTHON=python"
:launch
"%PYTHON%" %VER% -c "import sys; sys.exit(0 if sys.version_info[:2]==(3,14) and sys.maxsize>2**32 else 1)" || goto fail
if not exist ".venv\Scripts\python.exe" (
  "%PYTHON%" %VER% -m venv .venv || goto fail
)
set "STUDIO_PY=.venv\Scripts\python.exe"
"%STUDIO_PY%" -I -c "import sys; sys.exit(0 if sys.version_info[:2]==(3,14) and sys.maxsize>2**32 else 1)" || goto badenv
if not exist ".venv\ready" goto install
fc /b "requirements.txt" ".venv\ready" >nul
if errorlevel 1 goto install
"%STUDIO_PY%" -I -c "from importlib.metadata import version; from pathlib import Path; import sys; pins = (row.split('==') for row in Path('requirements.txt').read_text().splitlines() if row); sys.exit(not all(version(pkg)==pin for pkg,pin in pins))" >nul 2>nul
if not errorlevel 1 goto run
:install
"%STUDIO_PY%" -m pip install -r requirements.txt || goto fail
copy /b /y "requirements.txt" ".venv\ready" >nul || goto fail
:run
"%STUDIO_PY%" -X utf8 Chat.py %* || goto fail
exit /b 0
:badenv
echo Существующее окружение .venv несовместимо. Сохраните его отдельно и повторите запуск.
pause
exit /b 1
:fail
echo Запуск прерван. Проверьте сообщение выше и установку Python 3.14 x64.
pause
exit /b 1
