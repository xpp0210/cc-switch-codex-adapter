@echo off
echo Stopping CC-Switch Codex Adapters...
for %%p in (18661 18662 18663) do (
    for /f "tokens=5" %%a in ('netstat -aon ^| findstr ":%%p " ^| findstr "LISTENING"') do (
        taskkill /PID %%a /F >nul 2>&1
        echo   Killed port %%p (PID %%a)
    )
)
echo Done.
