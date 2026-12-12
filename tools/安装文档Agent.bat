@echo off
setlocal
cd /d "%~dp0.."
set "agentpy=runtime\deepagents\Scripts\python.exe"
if not exist "%agentpy%" (
    py -3.11 -m venv "runtime\deepagents" || exit /b 1
)
"%agentpy%" -m pip install "deepagents==0.7.44" "langchain-ollama==1.2.0"
exit /b %errorlevel%
