@echo off
chcp 65001 >nul
echo ^>^>^> 启动智铣工坊 (Windows)...
cd /d "%~dp0"

if not exist "backend\.venv\Scripts\python.exe" (
  echo [1/2] 正在创建 Python 后端虚拟环境并安装依赖...
  cd backend
  python -m venv .venv
  .venv\Scripts\pip install -r requirements.txt
  cd ..
)

if not exist "frontend\node_modules" (
  echo [2/2] 正在安装前端依赖...
  cd frontend
  npm install
  cd ..
)

start "AICNC-Backend" cmd /k "cd /d %~dp0backend && .venv\Scripts\uvicorn app.main:app --host 127.0.0.1 --port 8000"
start "AICNC-Frontend" cmd /k "cd /d %~dp0frontend && npm run dev"
echo 服务已启动，请在浏览器打开 http://127.0.0.1:5173
