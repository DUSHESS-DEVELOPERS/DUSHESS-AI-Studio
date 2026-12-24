@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0" || exit /b 1
set "VER="
set "PYTHON=%LocalAppData%\Programs\Python\Python314\python.exe"
if exist "%PYTHON%" goto launch
set "PYTHON=%ProgramFiles%\Python314\python.exe"
if exist "%PYTHON%" goto launch
"%SystemRoot%\System32\where.exe" py.exe >nul 2>nul
if errorlevel 1 goto fallback
py -3.14 -I -S -c "import sys" >nul 2>nul
if errorlevel 1 goto fallback
set "PYTHON=py"
set "VER=-3.14"
goto launch
:fallback
set "PYTHON=python"
:launch
"%PYTHON%" %VER% -I -S -c "import sys; sys.exit(0 if sys.version_info[:2]==(3,14) and sys.maxsize>2**32 else 1)" || goto fail
"%PYTHON%" %VER% -I -S -B -X utf8 Qwen.py || goto fail
pause
exit /b 0
:fail
echo Проверьте установку Python 3.14 x64 и подключение к интернету.
pause
exit /b 1
