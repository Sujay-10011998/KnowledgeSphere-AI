import os
from pathlib import Path

import uvicorn
from fastapi.staticfiles import StaticFiles

from app.main import app

STATIC_DIR = Path(__file__).resolve().parent / "static"

# Mount before uvicorn.run(): that call blocks, so anything after it never runs.
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

if __name__ == "__main__":
    # Local default: 127.0.0.1:8002; hosted services can set PORT and BACKEND_HOST.
    host = os.getenv("BACKEND_HOST", "127.0.0.1")
    port = int(os.getenv("PORT", os.getenv("BACKEND_PORT", "8002")))
    uvicorn.run(app, host=host, port=port)