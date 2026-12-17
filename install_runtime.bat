@echo off
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0"
title Auto Crop AI - runtime installer
if not defined LOCALAPPDATA goto :noappdata
set "ROOT=%LOCALAPPDATA%\JazzyScripts\AutoCropAIRuntime"
if not exist "%ROOT%" mkdir "%ROOT%"
if not exist "%ROOT%" goto :noappdata
set "SHARED=%LOCALAPPDATA%\JazzyScripts\SharedRuntime"
set "LOCK=%SHARED%\install.lock"
if not exist "%SHARED%" mkdir "%SHARED%"
mkdir "%LOCK%" 2>nul
if errorlevel 1 (
    echo SharedRuntime is locked or inaccessible. After an interrupted installation, remove install.lock only when all installers have stopped.
    pause
    exit /b 1
)
set "LOG=%ROOT%\autocrop_install.log"
>"%LOG%" echo Auto Crop AI - installation 0.2.39 CPU %DATE% %TIME%
set "SYS=%SystemRoot%\System32"
if defined PROCESSOR_ARCHITEW6432 if exist "%SystemRoot%\Sysnative\curl.exe" set "SYS=%SystemRoot%\Sysnative"
set "CURL=%SYS%\curl.exe"
set "TAR=%SYS%\tar.exe"
set "CERT=%SYS%\certutil.exe"
set "UV=%SHARED%\uv\0.12.19\uv.exe"
set "UV_PYTHON_INSTALL_DIR=%SHARED%\python"
set "BASE=%UV_PYTHON_INSTALL_DIR%\cpython-3.11.16-windows-x86_64-none\python.exe"
set "UV_PYTHON_PREFERENCE=only-managed"
set "UV_PYTHON_INSTALL_BIN=0"
set "UV_NO_CONFIG=1"
set "UV_LINK_MODE=hardlink"
set "UV_NO_MODIFY_PATH=1"
set "UV_PYTHON_NO_REGISTRY=true"
set "UV_SYSTEM_CERTS=true"
set "UV_HTTP_RETRIES=5"
set "UV_HTTP_TIMEOUT=120"
set "UV_EXCLUDE_NEWER=2026-12-01"
set "UV_CACHE_DIR=%SHARED%\cache"
set "UV_INDEX="
set "UV_EXTRA_INDEX_URL="
set "UV_DEFAULT_INDEX=https://pypi.org/simple"
set "UV_INDEX_URL=https://pypi.org/simple"
set "UV_INSECURE_HOST="
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PYTHONHOME="
set "PYTHONPATH="
set "WORK=%TEMP%\AutoCropAI_%RANDOM%_%RANDOM%"
set "STAGE=Bootstrap"
echo Auto Crop AI - runtime installer 0.2.39 CPU
echo Log: "%LOG%"
if not exist "%~dp0setup\install_runtime.py" goto :failed
if not exist "%CURL%" goto :failed
if not exist "%TAR%" goto :failed
if not exist "%CERT%" goto :failed
if not exist "%SHARED%\uv\0.12.19" mkdir "%SHARED%\uv\0.12.19"
if not exist "%UV%" goto :download_uv
"%UV%" --version 2>>"%LOG%" | findstr /b /l /c:"uv 0.12.19 " >nul
if errorlevel 1 goto :failed
echo [1/6] uv 0.12.19 already installed.
goto :private_python
:download_uv
set "STAGE=Download and verify uv"
echo [1/6] Downloading uv 0.12.19...
mkdir "%WORK%" >>"%LOG%" 2>&1
if errorlevel 1 goto :failed
"%CURL%" --fail --location --retry 4 --retry-delay 2 --connect-timeout 30 --max-time 300 --proto "=https" --proto-redir "=https" --output "%WORK%\uv.zip" "https://releases.astral.sh/github/uv/releases/download/0.12.19/uv-x86_64-pc-windows-msvc.zip" >>"%LOG%" 2>&1
if errorlevel 1 goto :failed
"%CERT%" -hashfile "%WORK%\uv.zip" SHA256 >"%WORK%\hash.txt" 2>&1
if errorlevel 1 goto :failed
type "%WORK%\hash.txt" >>"%LOG%"
findstr /i /x /c:"6dbb02d79e419522f1c500f0adb1cddcff0cda7d59b0d66ea7f5e3b4a1b2f5f0" "%WORK%\hash.txt" >nul
if errorlevel 1 goto :failed
"%TAR%" -xf "%WORK%\uv.zip" -C "%WORK%" >>"%LOG%" 2>&1
if errorlevel 1 goto :failed
"%WORK%\uv.exe" --version | findstr /b /l /c:"uv 0.12.19 " >nul
if errorlevel 1 goto :failed
copy /b "%WORK%\uv.exe" "%UV%.new" >>"%LOG%" 2>&1
if errorlevel 1 goto :failed
move /y "%UV%.new" "%UV%" >>"%LOG%" 2>&1
if errorlevel 1 goto :failed
:private_python
set "STAGE=Shared Python"
echo [2/6] Shared CPython 3.11.16...
if not exist "%BASE%" goto :download_python
echo       Shared Python already installed.
goto :validate_base
:download_python
"%UV%" python install --no-bin 3.11.16 >>"%LOG%" 2>&1
if errorlevel 1 goto :failed
:validate_base
"%BASE%" -I -c "import sys,struct; assert sys.version_info[:3]==(3,11,16); assert struct.calcsize('P')==8" >>"%LOG%" 2>&1
if errorlevel 1 goto :failed
set "STAGE=Python installation and self-test"
"%BASE%" -I -u "%~dp0setup\install_runtime.py" "%ROOT%"
if errorlevel 1 goto :failed
if not exist "%ROOT%\runtime_version.txt" goto :failed
if not exist "%ROOT%\venv\Scripts\pythonw.exe" goto :failed
if exist "%WORK%" rmdir /s /q "%WORK%"
echo Installation complete.
echo Shared runtime: "%SHARED%"
echo Active venv: "%ROOT%\venv"
echo Installation log: "%LOG%"
echo Install Auto Crop AI.jsx in Bridge Startup Scripts and/or Photoshop Presets/Scripts.
echo Restart the Adobe application after replacing the script.
rmdir "%LOCK%"
pause
exit /b 0
:failed
if exist "%WORK%" rmdir /s /q "%WORK%"
rmdir "%LOCK%"
echo Installation failed at: %STAGE%
echo Failed stage: %STAGE% >>"%LOG%"
echo Please send "%LOG%"
pause
exit /b 1
:noappdata
echo Cannot create private runtime in LOCALAPPDATA.
pause
exit /b 1
