#!/bin/bash
set -e
cd "$(dirname "$0")"
mkdir -p backend/dist
"/Users/sp/Library/Application Support/VenusBrowser/venv/bin/pyinstaller" --noconfirm --onefile   --name venus-backend --distpath backend/dist --paths backend   --add-data "backend/index.html:." --add-data "backend/app.js:." --add-data "backend/style.css:."   --add-data "backend/venus_icon.png:." --add-data "backend/app.ico:."   --hidden-import uvicorn.logging --hidden-import uvicorn.loops --hidden-import uvicorn.loops.auto   --hidden-import uvicorn.protocols --hidden-import uvicorn.protocols.http --hidden-import uvicorn.protocols.http.auto   --hidden-import uvicorn.protocols.websockets --hidden-import uvicorn.protocols.websockets.auto   --hidden-import uvicorn.lifespan --hidden-import uvicorn.lifespan.on --hidden-import multipart   --hidden-import features --hidden-import fp_guard --hidden-import cdp_engine --hidden-import container_proxy   --hidden-import resource_guard --hidden-import saas_cloud --hidden-import sharing_bridge   --hidden-import team_sync --hidden-import camera_bridge backend/_server_entry.py

cd electron
npm install
npm run dist:mac
