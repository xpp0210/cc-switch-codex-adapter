@echo off
setlocal enabledelayedexpansion

:: adapter definitions
set "ADAPTERS=minimax deepseek glm"
set "A_minimax_port=18661"
set "A_minimax_url=https://api.minimaxi.com/v1"
set "A_minimax_model=MiniMax-M2.7"
set "A_deepseek_port=18662"
set "A_deepseek_url=https://api.deepseek.com"
set "A_deepseek_model=deepseek-v4-flash"
set "A_glm_port=18663"
set "A_glm_url=https://open.bigmodel.cn/api/coding/paas/v4"
set "A_glm_model=glm-5.1"

:: alias mapping
set "ALIAS_mm=minimax"
set "ALIAS_minimax=minimax"
set "ALIAS_ds=deepseek"
set "ALIAS_deepseek=deepseek"
set "ALIAS_glm=glm"

:: parse arguments
set "START_LIST="
set "HAS_UNKNOWN="

if "%~1"=="" (
    set "START_LIST=%ADAPTERS%"
    goto :do_start
)
if /i "%~1"=="all" (
    set "START_LIST=%ADAPTERS%"
    goto :do_start
)

:parse_args
if "%~1"=="" goto :do_start
set "key=ALIAS_%~1"
if defined ALIAS_%~1 (
    call set "resolved=%%ALIAS_%~1%%"
    set "START_LIST=!START_LIST! !resolved!"
) else (
    echo   Warning: unknown adapter '%~1' ^(skipped^)
    set "HAS_UNKNOWN=1"
)
shift
goto :parse_args

:: start selected adapters
:do_start
echo Starting CC-Switch Codex Adapters...
echo.

for %%a in (%START_LIST%) do (
    call set "port=%%A_%%a_port%%"
    call set "url=%%A_%%a_url%%"
    call set "model=%%A_%%a_model%%"
    echo   %%a  : port !port!  model: !model!
    start "Adapter-%%a" /min pythonw "%~dp0adapter.py" --port !port! --upstream "!url!" --model "!model!" --log-file "%~dp0logs\adapter_!port!.log"
)

timeout /t 2 /nobreak >nul
echo.
echo All selected adapters started in background.
echo   Logs: %~dp0logs\
for %%a in (%START_LIST%) do (
    call set "port=%%A_%%a_port%%"
    echo   Health: http://127.0.0.1:!port!/health
)

if defined HAS_UNKNOWN (
    echo.
    echo   Available adapters: minimax ^(mm^), deepseek ^(ds^), glm, all
)
pause
