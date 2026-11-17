"""Single-user session login and CSRF protection.

Login is required even on the LAN; it can be switched off (RETRORADAR_AUTH=0) only while the server listens on
loopback. CSRF protection stays on either way, so other websites can't trigger actions.

Every state-changing request must carry the session's CSRF token, either as a `csrf_token` form field or an
`X-CSRF-Token` header (HTMX sends the header automatically, see base.html).
"""

from __future__ import annotations

from fastapi import HTTPException, Request

from retroradar.security import new_csrf_token, tokens_match

SESSION_USER = "user"
SESSION_CSRF = "csrf"


class LoginRequired(Exception):
    """Raised by `require_user`; turned into a redirect to /login by the app's exception handler."""


def csrf_token(request: Request) -> str:
    token = request.session.get(SESSION_CSRF)
    if not token:
        token = new_csrf_token()
        request.session[SESSION_CSRF] = token
    return token


def require_user(request: Request) -> str:
    if not request.app.state.settings.auth:
        return "owner"
    user = request.session.get(SESSION_USER)
    if not user:
        raise LoginRequired
    return user


async def verify_csrf(request: Request) -> None:
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    given = request.headers.get("x-csrf-token")
    if given is None:
        form = await request.form()  # Starlette caches the parsed form for the route handler
        given = form.get("csrf_token")
    if not tokens_match(request.session.get(SESSION_CSRF), given if isinstance(given, str) else None):
        raise HTTPException(status_code=403, detail="CSRF token missing or invalid. Reload the page.")
