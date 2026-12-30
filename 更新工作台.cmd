@echo off
set "WB_DIR=%~dp0"
if "%WB_DIR:~-1%"=="\" set "WB_DIR=%WB_DIR:~0,-1%"
chcp 65001 >nul
title 更新本地网页工作台
cd /d "%WB_DIR%"
set "PYTHON=%WORKBENCH_PYTHON%"
if not defined PYTHON set "PYTHON=python.exe"
"%PYTHON%" -c "import sys" >nul 2>&1
if errorlevel 1 (
  echo 无法运行 Python：%PYTHON%
  pause
  exit /b 1
)
set "PACKAGE=%~1"
set "HASH=%~2"
if defined PACKAGE if defined HASH (
  "%PYTHON%" "%WB_DIR%\更新工作台.py" --root "%WB_DIR%" --package "%PACKAGE%" --sha256 "%HASH%"
) else if defined PACKAGE (
  "%PYTHON%" "%WB_DIR%\更新工作台.py" --root "%WB_DIR%" --package "%PACKAGE%"
) else (
  "%PYTHON%" "%WB_DIR%\更新工作台.py" --root "%WB_DIR%"
)
set "CODE=%ERRORLEVEL%"
if not "%CODE%"=="0" pause
exit /b %CODE%
