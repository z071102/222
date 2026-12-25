@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
where py >nul 2>&1 || (echo 请先安装 Python 3.11，并勾选 Add Python to PATH。 & pause & exit /b 1)
where node >nul 2>&1 || (echo 请先安装 Node.js LTS。 & pause & exit /b 1)
where npm >nul 2>&1 || (echo 请先安装 Node.js LTS。 & pause & exit /b 1)
where ffmpeg >nul 2>&1 || (echo 请先安装 FFmpeg 并将 bin 目录加入 PATH。 & pause & exit /b 1)
where ffprobe >nul 2>&1 || (echo 请先安装包含 ffprobe 的 FFmpeg 完整版。 & pause & exit /b 1)
if not exist ".venv\Scripts\python.exe" (
  echo 首次运行：创建 Python 环境...
  py -3 -m venv .venv || goto :error
)
echo 安装后端依赖...
".venv\Scripts\python.exe" -m pip install -r backend\requirements.txt || goto :error
echo 安装界面依赖并构建...
call npm install --prefix frontend --no-audit --no-fund || goto :error
call npm run build --prefix frontend || goto :error
echo.
echo 已准备就绪。请保持此窗口打开，浏览器将打开 http://127.0.0.1:8000
start "" "http://127.0.0.1:8000"
".venv\Scripts\python.exe" -m uvicorn backend.app:app --host 127.0.0.1 --port 8000
if errorlevel 1 goto :error
exit /b 0
:error
echo 安装或启动失败。请查看上方错误和 README 安装说明。
pause
exit /b 1
