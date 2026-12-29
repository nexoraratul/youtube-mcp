"""Connect page: which YouTube channels belong to which Claude.

This is a small OAuth authorization server for the MCP endpoint. Claude opens
/authorize, the person names that Claude, and Claude gets a token that points
at a "connection". Channels are added to a connection, or removed, at any time:
by its owner on the home page, or by someone else through an invite link.

People sign in with Google, and each one's connections live in one encrypted
document (store.py) found by their Google account ID. A signed-in person can
also create API keys there (only their hashes are stored) that reach their own
connected channels as a Bearer token, for clients that cannot do this OAuth
flow or when a token is lost. Everything else handed out (client
IDs, codes, tokens, invite links) is sealed with CONNECT_SECRET and carries its
own state. An authorization code can therefore not be marked as used; PKCE and
a short lifetime stand in for that.
"""

import base64
import hashlib
import hmac
import html
import json
import logging
import os
import secrets
import time
from contextvars import ContextVar
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlencode, urlsplit

from cryptography.fernet import Fernet, InvalidToken
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2 import id_token
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from mcp.types import TextContent, Tool
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.routing import Route

from youtube_mcp import store
from youtube_mcp.auth import SCOPES, request_refresh_token
from youtube_mcp.pages import base_url, exchange_code, google_flow, page, redirect_uri
from youtube_mcp.server import mcp

log = logging.getLogger(__name__)

MIN_SECRET_LENGTH = 32
COOKIE = "__Host-yt-connect"  # Claude's pending request
HOME_COOKIE = "__Host-yt-home"  # who is signed in
HOME_AGE = 400 * 24 * 3600
OLD_COOKIE = "__Host-yt-channels"  # channels added before connections were stored
INVITE_AGE = 7 * 24 * 3600
STATE_PREFIX = "c."
PAGE_AGE = 900
CODE_AGE = 300
ACCESS_AGE = 3600
CACHE_AGE = 30
LOGIN_SCOPES = ["openid", "https://www.googleapis.com/auth/userinfo.email"]
MAX_CHANNELS = 20
MAX_CLAUDES = 20
MAX_NAME = 30
MAX_API_KEYS = 10
API_KEY_PREFIX = "ytk_"
CSRF_AGE = 3600

# Only these places may receive a connection, so a stranger's page cannot use
# this site to collect access to someone's channel. Local addresses are for
# Claude Code, which listens on the person's own computer.
CLAUDE_CALLBACKS = (
    "https://claude.ai/api/mcp/auth_callback",
    "https://claude.com/api/mcp/auth_callback",
)

# What the current MCP request may use: {"ch": channels}, plus "h" and "c" when
# they come from a stored connection. None for the owner's own token.
current_access: ContextVar[dict | None] = ContextVar("current_access", default=None)


# --- Sealed values ---


def _fernet() -> Fernet | None:
    secret = os.environ.get("CONNECT_SECRET", "").strip()
    if len(secret) < MIN_SECRET_LENGTH:
        return None
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest()))


def _seal(kind: str, data: dict) -> str:
    fernet = _fernet()
    if fernet is None:
        raise RuntimeError("CONNECT_SECRET is not configured")
    raw = json.dumps({"k": kind, **data}, ensure_ascii=False, separators=(",", ":"))
    return fernet.encrypt(raw.encode()).decode()


def _open(kind: str, sealed: str, max_age: int | None = None) -> dict | None:
    fernet = _fernet()
    if fernet is None or not sealed:
        return None
    try:
        data = json.loads(fernet.decrypt(sealed.encode(), ttl=max_age))
    except (InvalidToken, ValueError):
        return None
    return data if data.pop("k", None) == kind else None


# --- Connections ---
#
# A home is {connection ID: {"n": name, "ch": [{"i": id, "t": title, "r": token}]}}.

# A home from before accounts existed may instead say which account it moved to.

_cache: dict[str, tuple[float, dict]] = {}


def _path(home: str) -> str:
    return f"homes/{hashlib.sha256(home.encode()).hexdigest()}"


async def _read(home: str, fresh: bool = True) -> tuple[dict, str | None]:
    raw, version = await store.read(_path(home), fresh)
    if raw is None:
        return {"claudes": {}, "keys": []}, None
    data = _open("home", raw.decode())
    if data is None:
        raise store.StoreError("document cannot be decrypted")
    data.setdefault("claudes", {})
    data.setdefault("keys", [])
    return data, version


async def _find(home: str, fresh: bool = True) -> tuple[str, dict, str | None]:
    data, version = await _read(home, fresh)
    if "moved" in data:
        home = data["moved"]
        data, version = await _read(home, fresh)
    return home, data, version


async def load(home: str, fresh: bool = True) -> dict:
    return (await _find(home, fresh))[1]["claudes"]


async def _doc(home: str, fresh: bool = True) -> dict:
    """The whole home document: connections ("claudes") and API keys ("keys")."""
    return (await _find(home, fresh))[1]


async def _change_doc(home: str, edit) -> dict:
    """Apply edit(document) to the stored document, retrying if it moved."""
    for _ in range(5):
        found, data, version = await _find(home)
        if edit(data) is False:
            return data
        if await store.write(_path(found), _seal("home", data).encode(), version):
            _cache.clear()
            return data
    raise store.StoreError("document kept changing")


async def change(home: str, edit) -> dict:
    """Apply edit(claudes) to the stored document, retrying if it moved."""
    return (await _change_doc(home, lambda data: edit(data["claudes"])))["claudes"]


async def move(old: str, account: str) -> None:
    """Give a list made before accounts existed to the account that signed in."""
    for _ in range(5):
        data, version = await _read(old)
        if not data.get("claudes"):
            return
        await change(account, lambda claudes, add=data["claudes"]: claudes.update(add))
        if await store.write(_path(old), _seal("home", {"moved": account}).encode(), version):
            _cache.clear()
            return
    raise store.StoreError("document kept changing")


async def _api_key_access(token: str) -> dict | None:
    """What a user-created API key may use: that person's own connected channels.

    The key itself is a sealed pointer (home, key ID, secret); only the
    secret's SHA-256 hash is stored, so a leaked document reveals no key.
    Read fresh so a revoked key stops working at once.
    """
    data = _open("apikey", token[len(API_KEY_PREFIX) :])
    if data is None:
        return None
    doc = await _doc(data["h"])
    record = next((k for k in doc["keys"] if k["i"] == data["i"]), None)
    digest = hashlib.sha256(data["s"].encode()).hexdigest()
    if record is None or not hmac.compare_digest(digest, record["hash"]):
        return None
    channels, seen = [], set()
    for connection in doc["claudes"].values():
        for channel in connection["ch"]:
            if channel["i"] not in seen:
                seen.add(channel["i"])
                channels.append(channel)
    return {"ch": channels}


async def access(token: str) -> dict | None:
    """What an access token may use now, or None if it is not valid."""
    if token.startswith(API_KEY_PREFIX):
        return await _api_key_access(token)
    data = _open("access", token, ACCESS_AGE)
    if data is None or "ch" in data:
        return data
    kept = _cache.get(data["h"])
    if kept is None or time.monotonic() - kept[0] > CACHE_AGE:
        claudes = await load(data["h"], fresh=False)
        if data["c"] not in claudes:
            claudes = await load(data["h"])
        if len(_cache) >= 200:
            _cache.clear()
        kept = _cache[data["h"]] = (time.monotonic(), claudes)
    connection = kept[1].get(data["c"])
    return {**data, "ch": connection["ch"]} if connection else None


# --- OAuth metadata and client registration ---


def challenge(request: Request) -> str:
    url = f"{base_url(request)}/.well-known/oauth-protected-resource/mcp"
    return f'Bearer resource_metadata="{url}"'


async def resource_metadata(request: Request):
    base = base_url(request)
    return JSONResponse({"resource": f"{base}/mcp", "authorization_servers": [base]})


async def server_metadata(request: Request):
    base = base_url(request)
    return JSONResponse(
        {
            "issuer": base,
            "authorization_endpoint": f"{base}/authorize",
            "token_endpoint": f"{base}/token",
            "registration_endpoint": f"{base}/register",
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none"],
        }
    )


def _allowed_redirect(uri: object) -> bool:
    if not isinstance(uri, str):
        return False
    if uri in CLAUDE_CALLBACKS:
        return True
    try:
        parts = urlsplit(uri)
        local = parts.hostname in ("localhost", "127.0.0.1")
    except ValueError:
        return False
    return parts.scheme == "http" and local and "@" not in parts.netloc and not parts.fragment


def _same_redirect(registered: str, given: str) -> bool:
    """Exact match, except that a local client may pick its port each time."""
    if registered == given:
        return True
    a, b = urlsplit(registered), urlsplit(given)
    return a.scheme == "http" and (a.hostname, a.path, a.query) == (b.hostname, b.path, b.query)


async def register(request: Request):
    if _fernet() is None:
        return JSONResponse({"error": "temporarily_unavailable"}, 503)
    try:
        body = await request.json()
        uris = body["redirect_uris"]
        valid = isinstance(uris, list) and 0 < len(uris) <= 5 and all(map(_allowed_redirect, uris))
    except (ValueError, KeyError, TypeError):
        valid = False
    if not valid:
        return JSONResponse({"error": "invalid_redirect_uri"}, 400)
    return JSONResponse(
        {
            "client_id": _seal("client", {"r": uris}),
            "client_id_issued_at": int(time.time()),
            "redirect_uris": uris,
            "token_endpoint_auth_method": "none",
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
        },
        201,
        {"Cache-Control": "no-store"},
    )


# --- The page ---

CONNECT_STYLE = """
h1{text-align:center}.mid{text-align:center;color:var(--soft)}
.tool{display:grid;grid-template-columns:minmax(0,1fr) clamp(32px,14vw,150px) minmax(0,1fr);
}
.heads h2{font-size:17px;font-weight:600;text-align:center;color:var(--soft);margin:0}
.tool svg{display:block;width:100%;color:var(--ink)}
.side form,.n{margin-bottom:12px}.tool{margin:0}.row{margin:28px 0}
.heads{display:grid;grid-template-columns:minmax(0,1fr) clamp(32px,14vw,150px) minmax(0,1fr);
margin-top:32px}
.heads h2:last-child{grid-column:3}
.n,.side button{width:100%;height:60px;border-radius:14px;padding:4px 12px;font-weight:600;
line-height:1.3;display:flex;align-items:center;justify-content:center;text-align:center}
.n{border:1.5px solid var(--ink)}
.n span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.n .x{width:44px;height:44px;min-height:0;border:0;padding:0;font-size:22px;color:var(--soft)}
.n form{margin:0 -8px 0 auto}.n:has(.x) span{margin-left:auto}
.side button{background:none;color:var(--ink);border:1.5px dashed var(--soft)}
form{margin:0}.go{text-align:center}.go button{min-width:min(100%,260px)}
.note{padding:12px 16px;border-radius:12px;background:#8882;text-align:center}
.links{display:flex;flex-wrap:wrap;gap:4px 20px}
.links button{min-height:44px;padding:0;background:none;color:var(--ink);font-size:16px;
text-decoration:underline;text-underline-offset:4px}
label{display:block;font-weight:600}input{margin:8px 0 16px;min-height:48px;border-radius:12px;
border:1.5px solid var(--soft);background:none;color:inherit;font:inherit;padding:8px 14px}
.me{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:0 16px;
margin-bottom:20px;color:var(--soft)}.me span{overflow-wrap:anywhere}
footer{margin-top:40px;padding-top:12px;border-top:1px solid #8885;text-align:center;
color:var(--soft);font-size:16px}
hr{border:0;border-top:1px solid #8885;margin:36px 0}
.copy{display:flex;flex-wrap:wrap;gap:10px;margin:24px 0}
.copy .url{flex:1 1 260px;padding:12px 14px;border-radius:12px;background:#8882;font-size:15px}
"""


HEADS = "<div class='heads'><h2>Claude</h2><h2>YouTube</h2></div>"

COPY_SCRIPT = """<script>document.querySelectorAll('[data-copy]').forEach(b=>b.onclick=()=>
navigator.clipboard.writeText(b.dataset.copy).then(()=>b.textContent='Copied ✓',
()=>prompt('Copy',b.dataset.copy)));
document.querySelectorAll('[data-ask]').forEach(f=>f.onsubmit=()=>confirm(f.dataset.ask))</script>"""


def _row(key: str, connection: dict, invite: str) -> str:
    """One Claude on the left, its channels on the right, a line to each."""
    channels, name = connection["ch"], html.escape(connection["n"])
    height = 72 * max(1, len(channels))
    lines = cards = ""
    for i, channel in enumerate(channels):
        y = 30 + 72 * i
        lines += f"<path d='M0 30C50 30 50 {y} 100 {y}' vector-effect='non-scaling-stroke'/>"
        title = html.escape(channel["t"])
        cards += (
            f"<div class='n'><span title='{title}'>{title}</span>"
            f"<form method='post' action='/connect/remove' data-ask='Remove {title}?'>"
            f"<input type='hidden' name='c' value='{key}'><button class='x' name='id' "
            f"value='{html.escape(channel['i'])}' aria-label='Remove {title}'>×</button></form></div>"
        )
    if len(channels) < MAX_CHANNELS:
        label = "+ Add another channel" if channels else "+ Add channel"
        cards += (
            "<form method='post' action='/connect/add'>"
            f"<button name='c' value='{key}'>{label}</button></form>"
        )
    return (
        f"<section class='row'><div class='tool'><div class='side'>"
        f"<div class='n'><span title='{name}'>{name}</span></div></div>"
        f"<svg viewBox='0 0 100 {height}' height='{height}' preserveAspectRatio='none' "
        f"fill='none' stroke='currentColor' stroke-width='2' aria-hidden='true'>{lines}</svg>"
        f"<div class='side'>{cards}</div></div><div class='links'>"
        f"<button type='button' data-copy='{html.escape(invite)}'>Copy client link</button>"
        f"<form method='post' action='/connect/remove' "
        f"data-ask='Delete {name} and disconnect all its channels?'>"
        f"<button name='c' value='{key}'>Delete this Claude</button></form></div></section>"
    )


# Brand Accounts only appear in Google's chooser for their Owner/Manager;
# a Studio Permissions invite alone never shows there.
BRAND_ACCOUNT_NOTE = (
    "<p><b>Brand Account channels:</b> on Google's screen, pick the Brand "
    "Account / channel name, not your personal account. If the name does not "
    "appear, the Google account you sign in with must be an Owner or Manager in "
    "<a href='https://myaccount.google.com/brandaccounts'>Brand Account "
    "settings</a> — a YouTube Studio Permissions invite alone will not show up "
    "in OAuth.</p>"
)

# What a new deployer needs, shown on the home and /setup pages so nobody
# has to guess the requirements before deploying their own copy.
DEPLOYMENT_REQUIREMENTS = (
    "<hr><section><h2>Deployment requirements</h2>"
    "<p>Deploying your own copy? You need:</p><ul>"
    "<li>A <b>Vercel account</b> (free tier works) with a <b>private Blob store</b> "
    "attached to the project (Storage &rarr; Create &rarr; Blob, private access). "
    "Attaching it sets <code>BLOB_READ_WRITE_TOKEN</code> automatically.</li>"
    "<li>Environment variables in Vercel: <code>CONNECT_SECRET</code> (random, "
    "at least 32 characters), <code>MCP_ACCESS_TOKEN</code> (random, at least 24 "
    "characters, owner only — never share it), <code>GOOGLE_CLIENT_ID</code>, "
    "<code>GOOGLE_CLIENT_SECRET</code> and <code>GOOGLE_REFRESH_TOKEN</code> "
    "(from the <a href='/setup'>/setup</a> page after first deploy). Optional: "
    "<code>YOUTUBE_API_KEY</code> and <code>PUBLIC_HOSTS</code>. Redeploy after "
    "changing any variable.</li>"
    "<li>A <b>Google Cloud project</b> with <b>YouTube Data API v3</b>, "
    "<b>YouTube Analytics API</b> and <b>YouTube Reporting API</b> enabled.</li>"
    "<li>An <b>OAuth consent screen</b> (External). While it stays in "
    "Testing mode, add every channel owner's Google account as a "
    "<b>test user</b>, or sign-in will be refused.</li>"
    "<li>An OAuth client of type <b>Web application</b> with this authorized "
    "redirect URI: <code>https://&lt;your-domain&gt;/oauth/callback</code></li>"
    "<li>For a <b>Brand Account</b> channel, the Google account signing in must "
    "be an <b>Owner or Manager</b> in Brand Account settings — a YouTube Studio "
    "Permissions invite alone will not appear in Google's chooser.</li>"
    "<li><b>Quota:</b> per Google project, 100 video uploads/day and 100 "
    "searches/day in their own buckets, plus 10,000 units/day for all other "
    "endpoints (reset at midnight Pacific Time).</li>"
    "</ul></section>"
)


def _problem(message: str, status: int = 400) -> Response:
    return page(f"<h1>Could not connect</h1><p>{message}</p>", status)


EXPIRED = "This session has expired. Go back to Claude and click <b>Connect</b> again."


def _session(request: Request) -> dict:
    """Short-lived: Claude's request (r, s, p) and a Google sign-in (g, to)."""
    return _open("page", request.cookies.get(COOKIE, ""), PAGE_AGE) or {}


def _me(request: Request) -> dict:
    """h: the person's home, e: their email. Without e, a list from before accounts."""
    return _open("me", request.cookies.get(HOME_COOKIE, "")) or {}


def _home(request: Request) -> str | None:
    me = _me(request)
    return me["h"] if "e" in me else None


def _old_channels(request: Request) -> list[dict]:
    data = _open("channels", request.cookies.get(OLD_COOKIE, ""))
    return [{k: c[k] for k in ("i", "t", "r")} for c in data["ch"]] if data else []


async def _form(request: Request) -> dict[str, str]:
    body = (await request.body()).decode("utf-8", "replace")
    return {k: v[0].strip() for k, v in parse_qs(body).items()}


def _set(response: Response, name: str, value: str, age: int) -> None:
    response.set_cookie(
        name, value, max_age=age, path="/", httponly=True, secure=True, samesite="lax"
    )


def _save(response: Response, session: dict) -> None:
    _set(response, COOKIE, _seal("page", session), PAGE_AGE)


def _csrf(home: str) -> str:
    """A sealed, short-lived form token, so other sites cannot post as this person."""
    return _seal("csrf", {"h": home})


def _valid_csrf(form: dict, home: str) -> bool:
    data = _open("csrf", form.get("csrf", ""), CSRF_AGE)
    return data is not None and hmac.compare_digest(data["h"].encode(), home.encode())


def _api_keys_section(keys: list[dict], csrf: str) -> str:
    rows = ""
    for key in keys:
        created = datetime.fromtimestamp(key["created"], timezone.utc).strftime("%Y-%m-%d")
        rows += (
            f"<div class='n'><span>API key &bull;&bull;&bull;&bull;{html.escape(key['last4'])}"
            f" &middot; {created}</span>"
            "<form method='post' action='/api-keys/revoke' "
            "data-ask='Revoke this API key? It will no longer work.'>"
            f"<input type='hidden' name='csrf' value='{csrf}'>"
            f"<button class='x' name='key' value='{html.escape(key['i'])}' "
            "aria-label='Revoke API key'>×</button></form></div>"
        )
    if not rows:
        rows = "<p class='mid'>No API keys yet.</p>"
    return (
        "<hr><section id='api-keys'><h2>API key</h2>"
        "<p>Lost your token? Create a new API key here. Use it as "
        "<code>Authorization: Bearer &lt;key&gt;</code> to access your connected "
        "channels. A key is shown only once when created, so store it somewhere safe.</p>"
        + rows
        + "<form method='post' action='/api-keys/create'>"
        f"<input type='hidden' name='csrf' value='{csrf}'>"
        "<button>Create API key</button></form></section>"
    )


def _forget(response: Response, *names: str) -> None:
    for name in names:
        response.delete_cookie(name, path="/", secure=True, httponly=True, samesite="lax")


async def authorize(request: Request):
    """Check Claude's request, remember it in the cookie, and show the page."""
    if _fernet() is None:
        return _problem("CONNECT_SECRET is not set.", 503)
    query = request.query_params
    client = _open("client", query.get("client_id", ""))
    target = query.get("redirect_uri", "")
    # Never redirect to an address that has not been checked.
    if not client or not _allowed_redirect(target):
        return _problem("That request is not valid. Please try again from Claude.")
    if not any(_same_redirect(uri, target) for uri in client["r"]):
        return _problem("That request is not valid. Please try again from Claude.")
    pkce = query.get("code_challenge", "")
    state = query.get("state", "")
    if (
        query.get("response_type") != "code"
        or query.get("code_challenge_method") != "S256"
        or len(pkce) != 43
        or len(state) > 1000
    ):
        return _back(target, {"error": "invalid_request", "state": state[:1000]})
    response = RedirectResponse("/connect", 303, {"Cache-Control": "no-store"})
    _save(response, {"r": target, "s": state, "p": pkce})
    return response


def _back(target: str, params: dict) -> Response:
    params = {k: v for k, v in params.items() if v}
    joiner = "&" if urlsplit(target).query else "?"
    return RedirectResponse(
        f"{target}{joiner}{urlencode(params)}",
        303,
        {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


NOTES = {
    "cancel": "Google sign-in did not finish. Please try again.",
    "scope": "Not all permissions were granted. Try again and tick every box on Google's screen.",
    "none": "That Google account has no YouTube channel. Please pick another account.",
    "full": "No more channels can be added to this Claude.",
    "gone": "That connection no longer exists.",
    "login": "Could not sign in with Google. Please try again.",
}


def _note(request: Request) -> str:
    if "joined" in request.query_params:
        return (
            "<p class='note' role='alert'>Channel connected ✓ "
            "Now <b>create an API key</b> below, then give your agent the MCP link + API key.</p>"
        )
    note = NOTES.get(request.query_params.get("note", ""), "")
    return f"<p class='note' role='alert'>{note}</p>" if note else ""


def _login_page(request: Request, title: str, text: str) -> Response:
    return page(
        f"<p class='mid'><b>My Channel Manager</b></p><h1>{title}</h1>{_note(request)}"
        f"<div class='go'><p>{text}</p>"
        "<form method='post' action='/login/channel'>"
        "<button>Sign in with Google + connect channel</button></form>"
        "<p>On Google's screen, pick your Brand Account / channel name and tick every box. "
        "Then create an API key here and give it to your agent with the MCP link.</p>"
        + BRAND_ACCOUNT_NOTE
        + "<form class='links' method='post' action='/login'>"
        "<button>Sign in with Google only</button></form>"
        "<p class='mid'>By signing in you agree to the <a href='/terms'>Terms</a> and "
        "<a href='/privacy'>Privacy Policy</a>.</p></div>"
        + DEPLOYMENT_REQUIREMENTS + ABOUT,
        style=CONNECT_STYLE,
    )


ABOUT = (
    "<footer lang='en'><p><b>My Channel Manager</b> lets YouTube channel owners view analytics and "
    "manage their own channels through Claude. It uses <b>YouTube API Services</b>.</p>"
    "<p><a href='/privacy'>Privacy Policy</a> &middot; <a href='/terms'>Terms of Service</a> "
    "&middot; <a href='https://www.youtube.com/t/terms'>YouTube Terms of Service</a> &middot; "
    "<a href='https://policies.google.com/privacy'>Google Privacy Policy</a></p></footer>"
)


async def home_page(request: Request):
    """Every Claude of the signed-in person and its channels."""
    if _fernet() is None:
        return _problem("CONNECT_SECRET is not set.", 503)
    home, base = _home(request), base_url(request)
    if home is None:
        text = "New here? Your account is created automatically."
        return _login_page(request, "Connect YouTube to Claude", text)
    doc = await _doc(home)
    claudes = doc["claudes"]
    body = (
        f"<div class='me'><span>{html.escape(_me(request)['e'])}</span>"
        "<form class='links' method='post' action='/logout'><button>Sign out</button></form></div>"
        "<h1>My Claudes and channels</h1>" + _note(request)
    )
    if claudes:
        body += HEADS
        for key, connection in claudes.items():
            invite = f"{base}/invite/{_seal('invite', {'h': home, 'c': key})}"
            body += _row(key, connection, invite)
        body += (
            "<p class='mid'>Client links last 7 days. Whoever opens one can only add their own "
            "channel; they cannot see your list.</p><hr>"
        )
    body += _api_keys_section(doc["keys"], _csrf(home))
    url = html.escape(f"{base}/mcp")
    body += (
        "<hr><h2>MCP link</h2>"
        "<p>Give your agent this MCP link and the API key created above. For Claude, paste it "
        "under <b>Add custom connector</b> on the "
        "<a href='https://claude.ai/customize/connectors'>Connectors</a> page and click "
        "<b>Connect</b>.</p>"
        f"<div class='copy'><span class='url'>{url}</span>"
        f"<button type='button' data-copy='{url}'>Copy</button></div>" + DEPLOYMENT_REQUIREMENTS + ABOUT + COPY_SCRIPT
    )
    return page(body, style=CONNECT_STYLE)


async def connect_page(request: Request):
    """Claude is asking to connect: the person signs in and says which Claude it is."""
    if "r" not in _session(request):
        return RedirectResponse("/", 303)
    home = _home(request)
    if home is None:
        return _login_page(request, "Connect Claude", "Sign in to your account first.")
    claudes = await load(home)
    body = (
        "<h1>Name this Claude</h1>"
        f"<p>Account: <b>{html.escape(_me(request)['e'])}</b></p>"
        "<p>Pick a name you will recognize. Channels can be added later.</p>"
        "<form method='post' action='/connect/done'><label for='n'>Name</label>"
        f"<input id='n' name='n' maxlength='{MAX_NAME}' required autocomplete='off' "
        f"value='Claude {len(claudes) + 1}'><button>Connect to Claude</button></form>"
    )
    if claudes:
        body += "<hr><h2>Or is this an existing one?</h2><p>Its channels will stay connected.</p>"
        body += "<form class='links' method='post' action='/connect/done'>"
        for key, connection in claudes.items():
            body += f"<button name='c' value='{key}'>{html.escape(connection['n'])}</button>"
        body += "</form>"
    return page(body, style=CONNECT_STYLE)


async def login(request: Request):
    return _google(request, {"login": 1}, LOGIN_SCOPES)


async def login_channel(request: Request):
    """One step: sign in and connect the channel picked in Google's chooser.

    Asking for the YouTube scopes in the same sign-in is what makes Google
    offer Brand Accounts to choose from; an email-only sign-in never does.
    """
    return _google(request, {"join": 1}, [*LOGIN_SCOPES, *SCOPES])


async def logout(request: Request):
    response = RedirectResponse("/", 303, {"Cache-Control": "no-store"})
    _forget(response, HOME_COOKIE, COOKIE, OLD_COOKIE)
    return response


async def finish(request: Request):
    """Send Claude a code. The connection is stored when Claude redeems it."""
    session, form = _session(request), await _form(request)
    if "r" not in session:
        return _problem(EXPIRED)
    home = _home(request)
    if home is None:
        return RedirectResponse("/connect", 303)
    claudes = await load(home)
    data = {"r": session["r"], "p": session["p"], "h": home}
    if "c" in form:
        if form["c"] not in claudes:
            return RedirectResponse("/connect", 303)
        data["c"] = form["c"]
    else:
        if len(claudes) >= MAX_CLAUDES:
            return _problem("No more Claudes can be added. Delete one first.")
        name = " ".join(form.get("n", "").split())[:MAX_NAME] or f"Claude {len(claudes) + 1}"
        # Channels this browser remembers from before go to its first Claude.
        old = [] if claudes else _old_channels(request)
        data |= {"c": secrets.token_urlsafe(9), "n": name, "ch": old}
    response = _back(session["r"], {"code": _seal("code", data), "state": session["s"]})
    _forget(response, COOKIE, OLD_COOKIE)
    return response


def _google(request: Request, target: dict, scopes: list[str] | None = None) -> Response:
    """Start a Google sign-in: to an account, or for a channel of the target connection."""
    session = _session(request) | {"g": secrets.token_urlsafe(16), "to": target}
    # YouTube scopes need offline access and a fresh chooser, so Brand
    # Accounts are offered; an email-only sign-in needs neither.
    channel = scopes is None or set(SCOPES) <= set(scopes)
    url, _ = google_flow(redirect_uri(request), scopes).authorization_url(
        access_type="offline" if channel else "online",
        prompt="select_account consent" if channel else "select_account",
        state=STATE_PREFIX + session["g"],
    )
    response = RedirectResponse(url, 303, {"Cache-Control": "no-store"})
    _save(response, session)
    return response


async def add_channel(request: Request):
    home, form = _home(request), await _form(request)
    if not home or form.get("c", "") not in await load(home):
        return RedirectResponse("/?note=gone", 303)
    return _google(request, {"h": home, "c": form["c"]})


async def remove(request: Request):
    """Remove one channel, or the whole connection when no channel is named."""
    home, form = _home(request), await _form(request)

    def edit(claudes: dict):
        connection = claudes.get(form.get("c", ""))
        if connection is None:
            return False
        if "id" in form:
            connection["ch"] = [c for c in connection["ch"] if c["i"] != form["id"]]
        else:
            del claudes[form["c"]]

    if home:
        await change(home, edit)
    return RedirectResponse("/", 303, {"Cache-Control": "no-store"})


async def _api_key_form(request: Request) -> tuple[str, dict] | Response:
    """The signed-in home and form, or the refusal to send instead."""
    home, form = _home(request), await _form(request)
    if home is None:
        return page("<h1>Sign in with Google first</h1><p><a href='/'>Go to the home page</a></p>", 401)
    if not _valid_csrf(form, home):
        return page("<h1>That request is not valid</h1><p><a href='/'>Try again from the home page</a></p>", 403)
    return home, form


async def create_api_key(request: Request):
    checked = await _api_key_form(request)
    if isinstance(checked, Response):
        return checked
    home, _ = checked
    secret = secrets.token_urlsafe(32)
    record = {
        "i": secrets.token_urlsafe(9),
        "hash": hashlib.sha256(secret.encode()).hexdigest(),
        "last4": secret[-4:],
        "email": _me(request)["e"],
        "created": int(time.time()),
    }
    full = False

    def edit(doc: dict):
        nonlocal full
        if len(doc["keys"]) >= MAX_API_KEYS:
            full = True
            return False
        full = False
        doc["keys"].append(record)

    await _change_doc(home, edit)
    if full:
        return _problem(f"You can keep at most {MAX_API_KEYS} API keys. Revoke one first.")
    key = API_KEY_PREFIX + _seal("apikey", {"h": home, "i": record["i"], "s": secret})
    return page(
        "<h1>Your new API key</h1>"
        "<p class='note' role='alert'><b>This is shown only once.</b> Copy it now and store it "
        "somewhere safe — it cannot be shown again. If you lose it, create a new key on the "
        "home page.</p>"
        f"<textarea readonly rows='4'>{html.escape(key)}</textarea>"
        "<div class='copy'><button type='button' "
        f"data-copy='{html.escape(key)}'>Copy</button></div>"
        "<p><a href='/'>Back to the home page</a></p>" + COPY_SCRIPT,
        style=CONNECT_STYLE,
    )


async def revoke_api_key(request: Request):
    checked = await _api_key_form(request)
    if isinstance(checked, Response):
        return checked
    home, form = checked

    def edit(doc: dict):
        kept = [k for k in doc["keys"] if k["i"] != form.get("key", "")]
        if len(kept) == len(doc["keys"]):
            return False
        doc["keys"] = kept

    await _change_doc(home, edit)
    return RedirectResponse("/", 303, {"Cache-Control": "no-store"})


async def invite_page(request: Request):
    """What a client sees: who gets access, to what, and one button."""
    data = _open("invite", request.path_params["link"], INVITE_AGE)
    connection = (await load(data["h"])).get(data["c"]) if data else None
    if connection is None:
        return _problem("This link is no longer active. Ask whoever sent it for a new one.")
    if request.method == "POST":
        link = request.path_params["link"]
        return _google(request, {"h": data["h"], "c": data["c"], "l": link})
    # Only straight after this link's own sign-in, and only if it was really saved.
    done = _session(request).get("ok") if "done" in request.query_params else None
    added = None
    if done and done["c"] == data["c"]:
        added = next((c["t"] for c in connection["ch"] if c["i"] == done["i"]), None)
    if added:
        body = (
            "<h1>Connected ✓</h1>"
            f"<p>The channel <b>{html.escape(added)}</b> is connected. You can close this page.</p>"
            "<form method='post'><button>+ Add another channel</button></form>"
        )
    else:
        body = (
            "<h1>Connect your YouTube channel</h1>"
            f"<p>Whose Claude: <b>{html.escape(connection['n'])}</b></p>"
            "<p>If you connect, whoever sent you this link will be able to view your channel "
            "data and revenue through Claude, and <b>change or delete</b> videos, playlists and "
            "comments. Only continue if you know and trust them.</p>"
            "<form method='post'><button>Connect channel with Google</button></form>"
            "<p>Tick every box when Google sign-in opens.</p>" + BRAND_ACCOUNT_NOTE
        )
    body += (
        "<p>You can revoke access at any time on Google's "
        "<a href='https://myaccount.google.com/connections'>Connections page</a>.</p>" + ABOUT
    )
    return page(_note(request) + body, style=CONNECT_STYLE)


def _identity(token: dict) -> tuple[str, str]:
    """The Google account ID and email in a sign-in, once Google's signature checks out."""
    claims = id_token.verify_oauth2_token(
        token["id_token"], GoogleRequest(), os.environ["GOOGLE_CLIENT_ID"].strip(), 10
    )
    return claims["sub"], claims.get("email", "Google account")


async def _signed_in(request: Request, session: dict) -> Response:
    where = "/connect" if "r" in session else "/"
    try:
        token = await run_in_threadpool(
            exchange_code, redirect_uri(request), request.query_params["code"]
        )
        account, email = await run_in_threadpool(_identity, token)
    except Exception as e:
        log.warning("connect: sign-in failed, %s", type(e).__name__)
        response = RedirectResponse(f"{where}?note=login", 303, {"Cache-Control": "no-store"})
        _save(response, session)
        return response
    home, me = f"google:{account}", _me(request)
    if me and "e" not in me:
        await move(me["h"], home)
    log.warning("connect: signed in")
    response = RedirectResponse(where, 303, {"Cache-Control": "no-store"})
    _save(response, session)
    _set(response, HOME_COOKIE, _seal("me", {"h": home, "e": email}), HOME_AGE)
    return response


def _find_channel(token: dict) -> dict | None:
    youtube = build("youtube", "v3", credentials=Credentials(token["access_token"]))
    items = youtube.channels().list(part="snippet", mine=True).execute().get("items", [])
    if not items:
        return None
    return {"i": items[0]["id"], "t": items[0]["snippet"]["title"][:40]}



async def _joined(request: Request, session: dict) -> Response:
    """One-step sign-in: identity, then the channel picked in the chooser.

    The channel lands in the person's own home document (a default
    connection is made if they have none), so an API key created right
    after reaches it. Nothing is stored unless Google's identity checks
    out and every YouTube scope plus a refresh token came back.
    """
    where = "/connect" if "r" in session else "/"

    def back(note: str = "", home: str = "", email: str = "") -> Response:
        log.warning("connect: one-step sign-in, %s", note or "channel added")
        target = f"{where}?note={note}" if note else f"{where}?joined=1"
        response = RedirectResponse(target, 303, {"Cache-Control": "no-store"})
        _save(response, session)
        if home:
            _set(response, HOME_COOKIE, _seal("me", {"h": home, "e": email}), HOME_AGE)
        return response

    code = request.query_params.get("code")
    if not code:
        return back("cancel")
    try:
        token = await run_in_threadpool(
            exchange_code, redirect_uri(request), code
        )
        account, email = await run_in_threadpool(_identity, token)
    except Exception as e:
        log.warning("connect: one-step identity failed, %s", type(e).__name__)
        return back("login")
    home, me = f"google:{account}", _me(request)
    if me and "e" not in me:
        await move(me["h"], home)
    scope = token.get("scope") or []
    granted = set(scope.split() if isinstance(scope, str) else scope)
    if not set(SCOPES) <= granted or not token.get("refresh_token"):
        return back("scope", home, email)
    try:
        channel = await run_in_threadpool(_find_channel, token)
    except Exception:
        return back("cancel", home, email)
    if channel is None:
        return back("none", home, email)

    problem = ""

    def edit(claudes: dict):
        nonlocal problem
        problem = ""
        entry = {**channel, "r": token["refresh_token"]}
        if not claudes:
            if len(claudes) >= MAX_CLAUDES:
                problem = "full"
                return False
            claudes[secrets.token_urlsafe(9)] = {"n": "My channel", "ch": [entry]}
            return
        for connection in claudes.values():
            for i, kept in enumerate(connection["ch"]):
                if kept["i"] == channel["i"]:
                    connection["ch"][i] = entry  # reconnect: fresh token, no duplicate
                    return
        first = next(iter(claudes.values()))
        if len(first["ch"]) >= MAX_CHANNELS:
            problem = "full"
            return False
        first["ch"].append(entry)

    await change(home, edit)
    return back(problem, home, email)

async def google_callback(request: Request):
    session = _session(request)
    expected = STATE_PREFIX + session.pop("g", secrets.token_urlsafe(16))
    target = session.pop("to", {})
    session.pop("ok", None)
    if not hmac.compare_digest(request.query_params["state"].encode(), expected.encode()):
        return _problem("This session has expired. Go back to the previous page and try again.")
    if "login" in target:
        return await _signed_in(request, session)
    if "join" in target:
        return await _joined(request, session)
    where = f"/invite/{target['l']}" if "l" in target else "/"

    def back(note: str = "") -> Response:
        log.warning("connect: google returned, %s", note or "channel added")
        response = RedirectResponse(
            f"{where}?note={note}" if note else where, 303, {"Cache-Control": "no-store"}
        )
        _save(response, session)
        return response

    code = request.query_params.get("code")
    if not code:
        return back("cancel")
    try:
        token = await run_in_threadpool(exchange_code, redirect_uri(request), code)
    except Exception:
        return back("cancel")
    scope = token.get("scope") or []
    granted = set(scope.split() if isinstance(scope, str) else scope)
    if not set(SCOPES) <= granted or not token.get("refresh_token"):
        return back("scope")
    try:
        channel = await run_in_threadpool(_find_channel, token)
    except Exception:
        return back("cancel")
    if channel is None:
        return back("none")

    problem = ""

    def edit(claudes: dict):
        nonlocal problem
        connection = claudes.get(target["c"])
        if connection is None:
            problem = "gone"
            return False
        kept = [c for c in connection["ch"] if c["i"] != channel["i"]]
        if len(kept) >= MAX_CHANNELS:
            problem = "full"
            return False
        problem = ""
        connection["ch"] = [*kept, {**channel, "r": token["refresh_token"]}]

    await change(target["h"], edit)
    if not problem and "l" in target:
        session["ok"] = {"c": target["c"], "i": channel["i"]}
        where += "?done=1"
    return back(problem)


# --- Tokens ---


async def token(request: Request):
    form = await _form(request)
    grant = None
    if form.get("grant_type") == "authorization_code":
        data = _open("code", form.get("code", ""), CODE_AGE)
        digest = hashlib.sha256(form.get("code_verifier", "").encode()).digest()
        pkce = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
        if (
            data
            and hmac.compare_digest(pkce, data["p"])
            and form.get("redirect_uri", data["r"]) == data["r"]
        ):
            grant = {"h": data["h"], "c": data["c"]}

            def edit(claudes: dict):
                if "n" not in data or data["c"] in claudes:
                    return False
                claudes[data["c"]] = {"n": data["n"], "ch": data["ch"]}

            if data["c"] not in await change(data["h"], edit):
                grant = None
    elif form.get("grant_type") == "refresh_token":
        data = _open("refresh", form.get("refresh_token", ""))
        # Tokens from before connections were stored carry their channels.
        if data and ("ch" in data or data["c"] in (await load(data["h"]))):
            grant = data
    else:
        return JSONResponse({"error": "unsupported_grant_type"}, 400)
    log.warning("connect: token %s %s", form["grant_type"], "issued" if grant else "refused")
    if grant is None:
        return JSONResponse({"error": "invalid_grant"}, 400)
    return JSONResponse(
        {
            "access_token": _seal("access", grant),
            "token_type": "Bearer",
            "expires_in": ACCESS_AGE,
            "refresh_token": _seal("refresh", grant),
        },
        headers={"Cache-Control": "no-store"},
    )


# --- Choosing a channel in tool calls ---


def _names(channels: list[dict]) -> dict[str, dict]:
    titles = [c["t"] for c in channels]
    return {c["t"] if titles.count(c["t"]) == 1 else f"{c['t']} ({c['i']})": c for c in channels}


LIST_TOOL = Tool(
    name="youtube_connected_channels",
    description="List the YouTube channels connected to this Claude, by name.",
    inputSchema={"type": "object", "properties": {}},
)


def _with_channel(tool: Tool) -> Tool:
    """Names are not listed here: channels change while Claude keeps its tool list."""
    schema = dict(tool.inputSchema)
    schema["properties"] = {
        "channel": {
            "type": "string",
            "description": (
                "Name of the connected YouTube channel to act on, from "
                "youtube_connected_channels. May be omitted when only one is connected. "
                "Ask the user if it is unclear."
            ),
        },
        **schema.get("properties", {}),
    }
    return tool.model_copy(update={"inputSchema": schema})


async def _list_tools() -> list[Tool]:
    tools = await mcp.list_tools()
    if current_access.get() is None:
        return tools
    return [LIST_TOOL, *map(_with_channel, tools)]


def _pick(names: dict[str, dict], wanted: str | None) -> dict | None:
    if wanted is None:
        return next(iter(names.values())) if len(names) == 1 else None
    key = str(wanted).strip().casefold()
    found = [c for name, c in names.items() if key in (name.casefold(), c["i"].casefold())]
    return found[0] if len(found) == 1 else None


async def _call_tool(name: str, arguments: dict):
    granted = current_access.get()
    if granted is None:
        return await mcp.call_tool(name, arguments)
    arguments = dict(arguments)
    wanted = arguments.pop("channel", None)
    names = _names(granted["ch"])
    listing = name == LIST_TOOL.name
    if "h" in granted and (listing or _pick(names, wanted) is None):
        # It may have been added a moment ago.
        connection = (await load(granted["h"])).get(granted["c"], {"ch": []})
        names = _names(connection["ch"])
    if listing:
        text = "\n".join(names) or "No channel is connected yet."
        return [TextContent(type="text", text=text)]
    channel = _pick(names, wanted)
    if channel is None and not names:
        raise ValueError(
            "No YouTube channel is connected to this Claude yet. The user can add one on the "
            "connector's website, without reconnecting."
        )
    if channel is None:
        raise ValueError(f"Set channel to one of: {', '.join(names)}")
    reset = request_refresh_token.set(channel["r"])
    try:
        return await mcp.call_tool(name, arguments)
    except Exception as e:
        if "h" in granted and "invalid_grant" in str(e):
            await _forget_channel(granted, channel)
        raise
    finally:
        request_refresh_token.reset(reset)


async def _forget_channel(granted: dict, channel: dict) -> None:
    """The owner revoked access at Google: the token is dead, so delete it."""

    def edit(claudes: dict):
        connection = claudes.get(granted["c"])
        if connection is None or channel not in connection["ch"]:
            return False
        connection["ch"].remove(channel)

    await change(granted["h"], edit)


def install_channel_choice() -> None:
    """Route the MCP server's tool list and calls through the channel choice."""
    mcp._mcp_server.list_tools()(_list_tools)
    mcp._mcp_server.call_tool(validate_input=False)(_call_tool)


routes = [
    Route("/.well-known/oauth-protected-resource", resource_metadata),
    Route("/.well-known/oauth-protected-resource/mcp", resource_metadata),
    Route("/.well-known/oauth-authorization-server", server_metadata),
    Route("/register", register, methods=["POST"]),
    Route("/authorize", authorize),
    Route("/connect", connect_page),
    Route("/connect/add", add_channel, methods=["POST"]),
    Route("/connect/remove", remove, methods=["POST"]),
    Route("/connect/done", finish, methods=["POST"]),
    Route("/api-keys/create", create_api_key, methods=["POST"]),
    Route("/api-keys/revoke", revoke_api_key, methods=["POST"]),
    Route("/login", login, methods=["POST"]),
    Route("/login/channel", login_channel, methods=["POST"]),
    Route("/logout", logout, methods=["POST"]),
    Route("/invite/{link}", invite_page, methods=["GET", "POST"]),
    Route("/token", token, methods=["POST"]),
]
