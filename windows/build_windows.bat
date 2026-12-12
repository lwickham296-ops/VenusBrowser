@echo off
setlocal
cd /d "%~dp0..\backend"
if not exist dist mkdir dist
if not exist venv python -m venv venv
call venv\Scripts\activate.bat
pip install --upgrade pip pyinstaller fastapi uvicorn docker python-multipart
pyinstaller --noconfirm --onefile --name venus-backend --icon app.ico --distpath dist ^
  --add-data "index.html;." --add-data "app.js;." --add-data "style.css;." ^
  --add-data "venus_icon.png;." --add-data "app.ico;." ^
  --hidden-import uvicorn.logging --hidden-import uvicorn.loops --hidden-import uvicorn.loops.auto ^
  --hidden-import uvicorn.protocols --hidden-import uvicorn.protocols.http --hidden-import uvicorn.protocols.http.auto ^
  --hidden-import uvicorn.protocols.websockets --hidden-import uvicorn.protocols.websockets.auto ^
  --hidden-import uvicorn.lifespan --hidden-import uvicorn.lifespan.on --hidden-import multipart ^
  --hidden-import features --hidden-import fp_guard --hidden-import cdp_engine --hidden-import container_proxy ^
  --hidden-import resource_guard --hidden-import saas_cloud --hidden-import sharing_bridge ^
  --hidden-import team_sync --hidden-import camera_bridge _server_entry.py

cd /d "%~dp0..\electron"
call npm install
call npm run dist:win
pause
