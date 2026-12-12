import os, sys
from pathlib import Path

os.environ.setdefault("VENUS_DATA_DIR", str(Path.home() / "Library" / "Application Support" / "VenusBrowser"))
sys.path.insert(0, os.environ["VENUS_DATA_DIR"])

import uvicorn
import app

if __name__ == "__main__":
    host = os.environ.get("VENUS_HOST", "127.0.0.1")
    port = int(os.environ.get("VENUS_PORT", "8090"))
    uvicorn.run(app.app, host=host, port=port, log_level="info")
