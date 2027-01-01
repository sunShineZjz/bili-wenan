@echo off
chcp 65001 >nul
cd /d "%~dp0"
".venv\Scripts\python.exe" build_exe.py
if errorlevel 1 (
  echo.
  echo 打包失败，请查看上方错误信息
)
pause
