from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware

from config import settings
from db.database import create_db_and_tables, engine
from routes import auth, clips, datasets, exports, models, platforms, studio, training
from services.training_service import manager


@asynccontextmanager
async def lifespan(app: FastAPI):
    create_db_and_tables()
    Path(settings.upload_dir).mkdir(parents=True, exist_ok=True)
    Path(settings.models_dir).mkdir(parents=True, exist_ok=True)
    try:
        yield
    finally:
        engine.dispose()


app = FastAPI(
    title="RRK Clip Studio",
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/api/docs" if settings.demo_mode else None,
    redoc_url=None,
    openapi_url="/api/openapi.json" if settings.demo_mode else None,
)

origins = (
    [o.strip() for o in settings.allowed_origins.split(",") if o.strip()]
    if settings.allowed_origins
    else []
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins or (["*"] if settings.demo_mode else []),
    allow_credentials=True,
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Studio-Client"],
)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-XSS-Protection"] = "1; mode=block"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if "Server" in response.headers:
            del response.headers["Server"]
        return response


app.add_middleware(SecurityHeadersMiddleware)


class RequestSizeLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        content_length = request.headers.get("content-length")
        if content_length and int(content_length) > settings.max_upload_bytes:
            return JSONResponse(
                status_code=413,
                content={"detail": f"Request body exceeds {settings.max_upload_bytes // (1024 * 1024)} MB limit"},
            )
        return await call_next(request)


app.add_middleware(RequestSizeLimitMiddleware)


app.include_router(studio.router, prefix="/api")
app.include_router(platforms.router, prefix="/api")
app.include_router(auth.router, prefix="/api")
app.include_router(clips.router, prefix="/api")
app.include_router(models.router, prefix="/api")
app.include_router(datasets.router, prefix="/api")
app.include_router(training.router, prefix="/api")
app.include_router(exports.router, prefix="/api")


@app.websocket("/api/training/ws/{job_id}")
async def training_ws(websocket: WebSocket, job_id: int):
    await manager.connect(job_id, websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(job_id, websocket)


@app.get("/api/health")
async def health():
    return {"status": "ok"}


# ------------------------------------------------------------------- web frontend
# Serve the built Vite app from the same origin, so the studio needs one process
# (uvicorn) instead of a separate dev server. Run `npm run build` in frontend/
# after changing the UI; Web Studio.bat does that automatically when dist/ is
# missing.

DIST = Path(__file__).resolve().parent.parent / "frontend" / "dist"
if (DIST / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")


@app.get("/{full_path:path}", include_in_schema=False)
async def serve_frontend(full_path: str):
    if full_path.startswith("api/") or full_path == "api":
        raise HTTPException(status_code=404, detail="not found")
    if DIST.is_dir():
        candidate = (DIST / full_path).resolve()
        if candidate.is_file() and DIST.resolve() in candidate.parents:
            return FileResponse(candidate)
        index = DIST / "index.html"
        if index.is_file():
            return FileResponse(index)
    raise HTTPException(
        status_code=404,
        detail="web build not found - run: cd frontend && npm run build",
    )
