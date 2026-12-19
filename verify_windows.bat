@echo off
setlocal EnableExtensions EnableDelayedExpansion
REM ============================================================
REM  PC Agent - Phase 1 final Windows verification
REM
REM  Checks the installed environment and exercises the CLI:
REM    [1/4] .venv exists
REM    [2/4] .venv\Scripts\pc-agent.exe exists
REM    [3/4] pc-agent --version runs (exit code captured)
REM    [4/4] pc-agent normal readiness run (exit code captured)
REM  Prints a final VERIFICATION PASS or VERIFICATION FAIL summary.
REM
REM  Read-only with respect to application files: it never modifies
REM  source code or configuration. Safe to re-run.
REM  Exit code: 0 = all checks passed, 1 = at least one failed.
REM ============================================================

cd /d "%~dp0"

set "FAIL_COUNT=0"

echo ============================================================
echo   PC Agent - Phase 1 verification (Windows)
echo ============================================================
echo Project folder: "%CD%"
echo.

REM --- [1/4] virtual environment exists ---
echo [1/4] Checking for virtual environment ".venv" ...
if not exist ".venv\" (
    echo       [FAIL] ".venv" not found. Run setup.bat first, then re-run this script.
    set /a FAIL_COUNT+=1
    goto :summary
)
echo       [OK] .venv found

REM --- [2/4] CLI executable exists ---
echo [2/4] Checking for .venv\Scripts\pc-agent.exe ...
if not exist ".venv\Scripts\pc-agent.exe" (
    echo       [FAIL] pc-agent.exe not found. Re-run setup.bat to repair the install.
    set /a FAIL_COUNT+=1
    goto :summary
)
echo       [OK] pc-agent.exe found

REM --- [3/4] version command ---
echo [3/4] Running: pc-agent --version
echo       ------------------------------------------------------------
".venv\Scripts\pc-agent.exe" --version
set "RC_VERSION=!errorlevel!"
echo       ------------------------------------------------------------
echo       Exit code for --version: !RC_VERSION!
if not "!RC_VERSION!"=="0" (
    echo       [FAIL] version command returned a non-zero exit code.
    set /a FAIL_COUNT+=1
) else (
    echo       [OK] version command succeeded
)

REM --- [4/4] normal readiness command ---
echo [4/4] Running: pc-agent  ^(normal readiness start^)
echo       ------------------------------------------------------------
".venv\Scripts\pc-agent.exe"
set "RC_READY=!errorlevel!"
echo       ------------------------------------------------------------
echo       Exit code for readiness run: !RC_READY!
if not "!RC_READY!"=="0" (
    echo       [FAIL] readiness command returned a non-zero exit code.
    set /a FAIL_COUNT+=1
) else (
    echo       [OK] readiness command succeeded
)

:summary
echo.
if !FAIL_COUNT! EQU 0 (
    echo ============================================================
    echo   VERIFICATION PASS - all checks succeeded
    echo ============================================================
    echo     [OK] .venv present
    echo     [OK] .venv\Scripts\pc-agent.exe present
    echo     [OK] pc-agent --version exit code 0
    echo     [OK] pc-agent readiness exit code 0
    echo.
    echo   Note: this script must actually run on Windows to produce
    echo   this result. If you are reading it in the source file, it
    echo   has not been executed yet.
    echo.
    pause
    exit /b 0
)

echo ============================================================
echo   VERIFICATION FAIL - !FAIL_COUNT! check^(s^) failed
echo ============================================================
echo   Review the messages above. The usual fix is to run setup.bat
echo   and then re-run verify_windows.bat.
echo.
pause
exit /b 1
