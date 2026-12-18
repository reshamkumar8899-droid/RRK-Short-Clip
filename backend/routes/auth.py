import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import bcrypt
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from jose import JWTError, jwt
from pydantic import BaseModel

from config import settings
from routes.local_access import check_local

router = APIRouter(prefix="/auth", tags=["auth"])

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login")

DEMO_USERNAME = "admin"
DEMO_HASHED = bcrypt.hashpw(b"admin", bcrypt.gensalt()).decode()

ALGORITHM = "HS256"

_login_attempts: dict[str, list[float]] = defaultdict(list)
_MAX_ATTEMPTS = 5
_WINDOW_SECONDS = 300


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


class TokenUser(BaseModel):
    username: str


def _create_token(data: dict) -> str:
    payload = data.copy()
    payload["exp"] = datetime.now(timezone.utc) + timedelta(
        minutes=settings.access_token_expire_minutes
    )
    return jwt.encode(payload, settings.secret_key, algorithm=ALGORITHM)


def get_current_user(token: str = Depends(oauth2_scheme)) -> TokenUser:
    try:
        payload = jwt.decode(token, settings.secret_key, algorithms=[ALGORITHM])
        username: str | None = payload.get("sub")
        if username is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid token")
        return TokenUser(username=username)
    except JWTError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid token")


def local_in_demo_mode(request: Request) -> None:
    """The demo password is public, so in demo mode only this computer is let in."""
    if settings.demo_mode:
        check_local(request)


def create_clip_key(filename: str) -> str:
    """A key for one clip file: a <video> tag cannot send the login header."""
    return _create_token({"clip": filename})


def valid_clip_key(key: str, filename: str) -> bool:
    try:
        return jwt.decode(key, settings.secret_key, algorithms=[ALGORITHM]).get("clip") == filename
    except JWTError:
        return False


def _check_rate_limit(client_ip: str) -> None:
    now = time.monotonic()
    attempts = _login_attempts[client_ip]
    _login_attempts[client_ip] = [t for t in attempts if now - t < _WINDOW_SECONDS]
    if len(_login_attempts[client_ip]) >= _MAX_ATTEMPTS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="too many login attempts, try again later",
        )


def _on_this_pc(request: Request) -> bool:
    try:
        check_local(request)
        return True
    except HTTPException:
        return False


@router.post("/login", response_model=Token)
async def login(request: Request, form: OAuth2PasswordRequestForm = Depends()):
    client_ip = request.client.host if request.client else "unknown"
    local_in_demo_mode(request)
    if not settings.demo_mode and form.password == "admin" and _on_this_pc(request):
        # The browser on this PC signs in by itself; the phone and the private link need the real password.
        return Token(access_token=_create_token({"sub": settings.admin_username}))
    _check_rate_limit(client_ip)

    username = DEMO_USERNAME if settings.demo_mode else settings.admin_username
    password_hash = DEMO_HASHED if settings.demo_mode else settings.admin_password_hash
    try:
        valid = bool(password_hash) and bcrypt.checkpw(form.password.encode(), password_hash.encode())
    except ValueError:
        valid = False
    if form.username != username or not valid:
        _login_attempts[client_ip].append(time.monotonic())
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="incorrect username or password",
        )
    return Token(access_token=_create_token({"sub": form.username}))
