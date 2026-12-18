import threading
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware

from config import settings
from routes import auth, clips, cover, editor, mobile, moments, platforms, precheck, storage, studio

app = FastAPI(
    title="RRK Clip Studio",
    version="1.0.0",
    docs_url="/api/docs" if settings.demo_mode else None,
    redoc_url=None,
    openapi_url="/api/openapi.json" if settings.demo_mode else None,
)

origins = (
    [o.strip() for o in settings.allowed_origins.split(",") if o.strip()]
    if settings.allowed_origins
    else []
)
if not settings.demo_mode:
    # The phone app's own pages. Its login is a token it sends itself, never a cookie.
    origins += ["https://localhost", "capacitor://localhost"]

if settings.server_mode:
    threading.Thread(target=mobile.scheduler, daemon=True).start()

# The web app is served from this same address, so no other site needs access
# unless ALLOWED_ORIGINS names it.
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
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
        # Videos have their own, larger limit, checked while they are written.
        if request.url.path == "/api/app/upload":
            return await call_next(request)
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
app.include_router(mobile.router, prefix="/api")
app.include_router(mobile.media, prefix="/api")
app.include_router(moments.router, prefix="/api")
app.include_router(moments.media, prefix="/api")
app.include_router(editor.router, prefix="/api")
app.include_router(editor.media, prefix="/api")
app.include_router(cover.router, prefix="/api")
app.include_router(cover.media, prefix="/api")
app.include_router(storage.router, prefix="/api")
app.include_router(precheck.router, prefix="/api")
app.include_router(clips.router, prefix="/api")


@app.get("/api/health")
async def health():
    return {"status": "ok"}


# ------------------------------------------------------------------- web frontend
# Serve the built Vite app from the same origin, so the studio needs one process
# (uvicorn) instead of a separate dev server. Run `npm run build` in frontend/
# after changing the UI; Start Shorts Studio.cmd does that when dist/ is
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
