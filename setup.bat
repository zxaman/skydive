@echo off
setlocal EnableExtensions EnableDelayedExpansion
REM ============================================================
REM  PC Agent - one-click setup for Windows
REM
REM  Double-click this file, or run from a terminal:
REM      setup.bat          standard install (runtime dependencies)
REM      setup.bat --dev    development install (+ pytest, pytest-cov,
REM                         ruff, mypy - defined in pyproject.toml)
REM
REM  Behaviour:
REM    - Requires Python 3.11+ already installed (never installs Python)
REM    - Creates .venv if missing, reuses it if present (safe to re-run)
REM    - Installs the project from pyproject.toml as the single source
REM      of truth for all dependency versions (current and future phases)
REM    - No administrator privileges required
REM    - Uses only relative paths (works from any project location)
REM ============================================================

cd /d "%~dp0"

set "VENV_DIR=.venv"
set "VENV_PY=%VENV_DIR%\Scripts\python.exe"
set "DEV_MODE=0"
set "EXIT_CODE=0"

REM ---------- parse arguments ----------
if "%~1"=="" goto :args_done
if /i "%~1"=="--dev"  (set "DEV_MODE=1" & goto :args_done)
if /i "%~1"=="-d"     (set "DEV_MODE=1" & goto :args_done)
if /i "%~1"=="--help" goto :usage
if /i "%~1"=="-h"     goto :usage
echo [WARN] Unknown argument "%~1" - ignored. Use --dev for the development setup.
:args_done

echo ============================================================
echo   PC Agent setup
echo ============================================================
echo Project folder: %CD%
if "%DEV_MODE%"=="1" (echo Mode: DEVELOPMENT - runtime plus dev tools) else (echo Mode: standard - runtime only)
echo Note: no administrator privileges are required.
echo.

REM ---------- [1/6] find Python 3.11+ ----------
echo [1/6] Checking for Python 3.11 or newer ...
set "PYTHON_CMD="
set "FOUND_ANY=0"
set "PYVER="

REM Prefer the "py" launcher, then python, then python3.
REM The version gate uses the interpreter itself - no fragile string parsing.
where py >nul 2>nul
if errorlevel 1 goto :try_python
set "FOUND_ANY=1"
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>nul
if errorlevel 1 goto :try_python
set "PYTHON_CMD=py -3"
goto :show_python

:try_python
where python >nul 2>nul
if errorlevel 1 goto :try_python3
set "FOUND_ANY=1"
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>nul
if errorlevel 1 goto :try_python3
set "PYTHON_CMD=python"
goto :show_python

:try_python3
where python3 >nul 2>nul
if errorlevel 1 goto :python_result
set "FOUND_ANY=1"
python3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>nul
if errorlevel 1 goto :python_result
set "PYTHON_CMD=python3"

:show_python
for /f "tokens=2" %%V in ('!PYTHON_CMD! --version 2^>^&1') do set "PYVER=%%V"
echo      Found: !PYVER!  [using: !PYTHON_CMD!]
goto :python_ok

:python_result
if "%FOUND_ANY%"=="1" goto :python_unsupported
goto :python_missing

:python_missing
echo.
echo [FAIL] Python was not found on this system.
echo.
echo        PC Agent requires Python 3.11 or newer.
echo        Install it from https://www.python.org/downloads/windows/
echo          - During installation you may tick "Add python.exe to PATH".
echo          - This script will NOT install Python for you.
echo        Then run setup.bat again.
echo.
set "EXIT_CODE=1"
goto :finish

:python_unsupported
if not defined PYVER set "PYVER=an unknown version"
echo.
echo [FAIL] A Python installation was found (!PYVER!), but PC Agent needs 3.11 or newer.
echo.
echo        Install Python 3.11+ from https://www.python.org/downloads/windows/
echo        (the "py" launcher can keep several versions side by side), then run
echo        setup.bat again.
echo.
set "EXIT_CODE=1"
goto :finish

:python_ok

REM ---------- [2/6] virtual environment ----------
echo [2/6] Preparing virtual environment "%VENV_DIR%" ...
if exist "%VENV_PY%" (
    echo      Existing environment found - reusing it.
) else (
    echo      Creating a new virtual environment ...
    !PYTHON_CMD! -m venv "%VENV_DIR%"
    if errorlevel 1 (
        echo.
        echo [FAIL] Could not create the virtual environment.
        echo        Check folder permissions and that Python works: !PYTHON_CMD! --version
        echo.
        set "EXIT_CODE=1"
        goto :finish
    )
    echo      Virtual environment created.
)

REM ---------- [3/6] activate ----------
echo [3/6] Activating virtual environment ...
call "%VENV_DIR%\Scripts\activate.bat"
if errorlevel 1 (
    echo [FAIL] Activation failed - "%VENV_DIR%\Scripts\activate.bat" is missing or broken.
    echo        Delete the "%VENV_DIR%" folder and run setup.bat again.
    set "EXIT_CODE=1"
    goto :finish
)
echo      Activated: %VENV_DIR%

REM ---------- [4/6] upgrade pip ----------
echo [4/6] Upgrading pip ...
"%VENV_PY%" -m pip install --upgrade pip
if errorlevel 1 (
    echo.
    echo [FAIL] pip upgrade failed.
    echo        Check your internet connection and any proxy settings, then re-run setup.bat.
    echo.
    set "EXIT_CODE=1"
    goto :finish
)

REM ---------- [5/6] install project ----------
if "%DEV_MODE%"=="1" goto :install_dev
echo [5/6] Installing PC Agent and runtime dependencies from pyproject.toml ...
"%VENV_PY%" -m pip install -e .
if errorlevel 1 goto :install_failed
goto :install_done

:install_dev
echo [5/6] Installing PC Agent with development extras [dev] from pyproject.toml ...
"%VENV_PY%" -m pip install -e ".[dev]"
if errorlevel 1 goto :install_failed
goto :install_done

:install_failed
echo.
echo [FAIL] Dependency installation failed.
echo        Read the pip output above. Typical causes: no internet connection,
echo        corporate proxy, or an unreachable package index.
echo        Fix the issue and run setup.bat again.
echo.
set "EXIT_CODE=1"
goto :finish

:install_done

REM ---------- [6/6] verify ----------
echo [6/6] Verifying installation ...
"%VENV_PY%" -c "import pc_agent; print('      pc-agent', pc_agent.__version__, '- import OK')"
if errorlevel 1 (
    echo [FAIL] The pc_agent package did not import after installation.
    set "EXIT_CODE=1"
    goto :finish
)
if not "%DEV_MODE%"=="1" goto :verify_done
echo      Checking development tools ...
for %%T in (pytest ruff mypy) do (
    if not exist "%VENV_DIR%\Scripts\%%T.exe" (
        echo [FAIL] Missing development tool: %%T.exe
        set "EXIT_CODE=1"
        goto :finish
    )
)
echo      Development tools present: pytest, ruff, mypy
:verify_done

:finish
REM ---------- result ----------
echo.
if "!EXIT_CODE!"=="0" (
    echo ============================================================
    echo   SETUP SUCCESSFUL
    echo ============================================================
    if "%DEV_MODE%"=="1" (
        echo Development tools are installed. Useful commands:
        echo     .venv\Scripts\pytest
        echo     .venv\Scripts\ruff check .
        echo     .venv\Scripts\mypy src
    ) else (
        echo Next steps:
        echo     .venv\Scripts\pc-agent --version
        echo     .venv\Scripts\pc-agent
        echo     setup.bat --dev    to add development tools later
    )
) else (
    echo ============================================================
    echo   SETUP FAILED - please review the messages above
    echo ============================================================
)
echo.
pause
exit /b !EXIT_CODE!

:usage
echo Usage: setup.bat [--dev]
echo.
echo   (no args)   Create/reuse .venv and install runtime dependencies
echo   --dev       Same, plus development tools (pytest, pytest-cov,
echo               ruff, mypy) as defined in pyproject.toml
echo.
pause
exit /b 0
