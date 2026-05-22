@echo off
echo Starting CC-Switch Codex Adapters...
echo.
echo   MiniMax  : port 18661  model: MiniMax-M2.7
echo   DeepSeek : port 18662  model: deepseek-v4-flash
echo   GLM      : port 18663  model: glm-5.1
echo.

start "Adapter-MiniMax" /min pythonw "%~dp0adapter.py" --port 18661 --upstream "https://api.minimaxi.com/v1" --model "MiniMax-M2.7" --log-file "%~dp0logs\adapter_18661.log"
start "Adapter-DeepSeek" /min pythonw "%~dp0adapter.py" --port 18662 --upstream "https://api.deepseek.com" --model "deepseek-v4-flash" --log-file "%~dp0logs\adapter_18662.log"
start "Adapter-GLM" /min pythonw "%~dp0adapter.py" --port 18663 --upstream "https://open.bigmodel.cn/api/coding/paas/v4" --model "glm-5.1" --log-file "%~dp0logs\adapter_18663.log"

timeout /t 2 /nobreak >nul
echo.
echo All adapters started in background.
echo   Logs: %~dp0logs\
echo   Health: http://127.0.0.1:18661/health
echo   Health: http://127.0.0.1:18662/health
echo   Health: http://127.0.0.1:18663/health
pause
