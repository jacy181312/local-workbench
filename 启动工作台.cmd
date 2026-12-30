@echo off
set "WB_DIR=%~dp0"
if "%WB_DIR:~-1%"=="\" set "WB_DIR=%WB_DIR:~0,-1%"
chcp 65001 >nul
title 本地网页工作台
cd /d "%WB_DIR%"
set "PYTHON=%WORKBENCH_PYTHON%"
if not defined PYTHON set "PYTHON=python.exe"
set "PYTHONW=%WORKBENCH_PYTHONW%"
if not defined PYTHONW set "PYTHONW=pythonw.exe"
"%PYTHON%" -c "import sys" >nul 2>&1
if errorlevel 1 (
  echo 无法运行 Python：%PYTHON%
  pause
  exit /b 1
)
"%PYTHONW%" -c "import sys" >nul 2>&1
if errorlevel 1 set "PYTHONW=%PYTHON%"
"%PYTHON%" -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8766/', timeout=1)" >nul 2>&1
if errorlevel 1 (
  start "" /min "%PYTHONW%" -B -X utf8 "%WB_DIR%serve.py" --port 8766
  for /l %%i in (1,1,10) do (
    timeout /t 1 /nobreak >nul
    "%PYTHON%" -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8766/', timeout=1)" >nul 2>&1
    if not errorlevel 1 goto :open
  )
  echo 工作台服务启动失败，请检查 Python 环境或端口 8766。
  pause
  exit /b 1
)
:open
start "" http://127.0.0.1:8766/
exit /b 0
