"""The page where a person links their Jira account, once. Whoever signs in at Atlassian proves
which account is theirs, so nobody can link someone else's."""

import html
import logging
import secrets

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from contracts.ports import PeopleVault, SignIn, SignInFailed

log = logging.getLogger("linking")
_COOKIE = "link_state"
_HEADERS = {
    "cache-control": "no-store",
    "referrer-policy": "no-referrer",
    "content-security-policy": "default-src 'none'; style-src 'unsafe-inline'",
}


def _page(title: str, text: str, status: int = 200, button: str = "") -> HTMLResponse:
    link = f'<p><a href="/link/start">{html.escape(button)}</a></p>' if button else ""
    return HTMLResponse(
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width">'
        f"<title>{html.escape(title)}</title>"
        "<style>body{font:1.1rem/1.5 system-ui;max-width:36rem;margin:4rem auto;padding:0 1rem;"
        "color-scheme:light dark}</style>"
        f"<h1>{html.escape(title)}</h1><p>{html.escape(text)}</p>{link}</html>",
        status_code=status,
        headers=_HEADERS,
    )


def create_linker(sign_in: SignIn, people: PeopleVault, *, secure: bool) -> FastAPI:
    app = FastAPI(title="Link your Jira account", docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/link")
    async def explain() -> HTMLResponse:
        return _page(
            "Link your Jira account",
            "The software factory does only what you may do yourself. To check that, it asks Jira"
            " as you. It can read with this sign-in, and can't change anything.",
            button="Continue to Atlassian",
        )

    @app.get("/link/start")
    async def start() -> Response:
        state = secrets.token_urlsafe(32)
        answer = RedirectResponse(sign_in.address(state), status_code=303, headers=_HEADERS)
        answer.set_cookie(
            _COOKIE, state, max_age=600, path="/link", httponly=True, samesite="lax", secure=secure
        )
        return answer

    @app.get("/link/done")
    async def done(request: Request, code: str = "", state: str = "") -> Response:
        expected = request.cookies.get(_COOKIE, "")
        if not expected or not secrets.compare_digest(expected.encode(), state.encode()):
            return _page("Please start again", "This sign-in has expired.", 400, "Start again")
        if not code:
            return _page("Not linked", "You didn't give permission.", 400, "Start again")
        try:
            grant = await sign_in.finish(code)
        except SignInFailed as why:
            return _page("Not linked", str(why), 400, "Start again")
        await people.save(grant)
        log.info("linked a Jira account")
        answer = _page(
            "Linked",
            f"You are linked as {grant.display_name}. Go back to Jira and give your command again.",
        )
        answer.delete_cookie(_COOKIE, path="/link")
        return answer

    return app
