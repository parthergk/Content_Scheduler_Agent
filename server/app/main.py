import os
from pathlib import Path
import sys

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

# Ensure `app.*` imports work whether launched from `server/` or `server/app/`.
SERVER_DIR = str(Path(__file__).resolve().parent.parent)
if SERVER_DIR not in sys.path:
    sys.path.insert(0, SERVER_DIR)

from app.routers.images import router as images_router  # noqa: E402

load_dotenv()

app = FastAPI(
    title="Content_Scheduler_Agent",
    description="Agent to schedule the content",
    version="0.0.1",
)

cors_origins = [
    origin.strip()
    for origin in os.getenv("CORS_ORIGINS", "http://localhost:3000").split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(images_router)


@app.get("/")
def root():
    return {"message": "hello"}
