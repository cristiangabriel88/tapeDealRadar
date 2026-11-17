from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse

from retroradar.security import verify_password
from retroradar.web.auth import SESSION_USER, verify_csrf
from retroradar.web.deps import render

router = APIRouter()
log = logging.getLogger(__name__)


@router.get("/login")
def login_form(request: Request):
    if request.session.get(SESSION_USER) or not request.app.state.settings.auth:
        return RedirectResponse("/", status_code=303)
    return render(request, "pages/login.html", {"error": None})


@router.post("/login", dependencies=[Depends(verify_csrf)])
async def login(request: Request, password: str = Form(...)):
    settings = request.app.state.settings
    if verify_password(settings.password_hash.get_secret_value(), password):
        request.session.clear()  # new session on login; csrf_token() issues a fresh token
        request.session[SESSION_USER] = "owner"
        log.info("login succeeded")
        return RedirectResponse("/", status_code=303)
    log.warning("login failed", extra={"client": request.client.host if request.client else None})
    await asyncio.sleep(1)  # slows down password guessing
    return render(request, "pages/login.html", {"error": "Wrong password."}, status_code=401)


@router.post("/logout", dependencies=[Depends(verify_csrf)])
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)
