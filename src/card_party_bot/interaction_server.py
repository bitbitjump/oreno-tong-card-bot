from __future__ import annotations

import html
import json
import os
import secrets
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

from aiohttp import ClientSession, web
from nacl.exceptions import BadSignatureError
from nacl.signing import VerifyKey

from .guild_modules import GAME_MODULES, default_module_settings


@dataclass(slots=True)
class OAuthDashboardSession:
    user_id: int
    display_name: str
    guilds: dict[int, str]
    csrf_token: str
    expires_at: float


class InteractionServer:
    """HTTP receiver for Discord commands/components alongside a tiny Gateway.

    Discord sends slash commands, buttons, selects and modals to this endpoint.
    The Gateway connection remains available only for ordinary message events,
    such as mentioning the bot and session-scoped Party rules.
    """

    def __init__(self, bot: Any, public_key: str | None = None) -> None:
        self.bot = bot
        self.verify_key = (
            VerifyKey(bytes.fromhex(public_key.strip())) if public_key else None
        )
        self.runner: web.AppRunner | None = None
        self._oauth_states: dict[str, float] = {}
        self._dashboard_sessions: dict[str, OAuthDashboardSession] = {}

    def create_app(self) -> web.Application:
        app = web.Application(client_max_size=2 * 1024 * 1024)
        app.router.add_get("/", self.wake_page)
        app.router.add_get("/healthz", self.health)
        app.router.add_get("/oauth/login", self.oauth_login)
        app.router.add_get("/oauth/callback", self.oauth_callback)
        app.router.add_get("/dashboard", self.dashboard)
        app.router.add_post("/dashboard/{guild_id}", self.dashboard_save)
        app.router.add_get("/manage/{token}", self.manage_modules)
        app.router.add_post("/manage/{token}", self.save_modules)
        app.router.add_post("/interactions", self.interactions)
        return app

    async def start(self, host: str, port: int) -> None:
        self.runner = web.AppRunner(self.create_app(), access_log=None)
        await self.runner.setup()
        site = web.TCPSite(self.runner, host, port)
        await site.start()

    async def close(self) -> None:
        if self.runner is not None:
            await self.runner.cleanup()
            self.runner = None

    async def health(self, _request: web.Request) -> web.Response:
        return web.json_response(
            {
                "ok": True,
                "gateway_ready": bool(self.bot.is_ready()),
                "user": str(self.bot.user) if self.bot.user else None,
            }
        )

    async def wake_page(self, _request: web.Request) -> web.Response:
        """Serve a phone-friendly page whose request wakes a sleeping service."""
        client_id = self._discord_client_id()
        invite_button = ""
        if client_id:
            invite_query = urlencode(
                {
                    "client_id": client_id,
                    "permissions": "395674217472",
                    "integration_type": "0",
                    "scope": "bot applications.commands",
                }
            )
            invite_button = (
                '<a class="login invite" href="https://discord.com/oauth2/authorize?'
                f'{html.escape(invite_query, quote=True)}">邀請機器人到我的伺服器</a>'
            )
        return web.Response(
            content_type="text/html",
            charset="utf-8",
            text="""<!doctype html>
<html lang="zh-Hant">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>卡牌活動機器人喚醒器</title>
  <style>
    :root { color-scheme: dark; font-family: system-ui, sans-serif; }
    body { margin: 0; min-height: 100vh; display: grid; place-items: center;
           background: #17181c; color: #f5f5f5; }
    main { width: min(34rem, calc(100% - 2rem)); padding: 2rem;
           box-sizing: border-box; border: 1px solid #34363f; border-radius: 1rem;
           background: #23252b; }
    h1 { margin-top: 0; font-size: 1.6rem; }
    #state { padding: 1rem; border-radius: .7rem; background: #30333c; }
    .ready { color: #78e08f; }
    .waiting { color: #ffd36a; }
    small, .help { color: #b8bbc6; line-height: 1.6; }
    .help { margin-top: 1.25rem; padding-top: 1rem; border-top: 1px solid #3a3d46; }
    code { color: #fff; background: #30333c; padding: .15rem .35rem; border-radius: .3rem; }
    .login { display: block; margin-top: 1rem; padding: .85rem 1rem; border-radius: .65rem;
             background: #5865f2; color: white; text-align: center; text-decoration: none;
             font-weight: 700; }
    .login:hover { background: #4752c4; }
    .invite { background: #248046; }
    .invite:hover { background: #1a6334; }
  </style>
</head>
<body>
  <main>
    <h1>卡牌活動機器人喚醒器</h1>
    <p id="state" class="waiting">正在叫醒機器人，請稍候……</p>
    <small>看到「已上線」後就能回到 Discord 使用指令。免費主機閒置後會再次休眠，下次再開這個網址即可。</small>
    <p class="help"><strong>伺服器遊戲模組</strong><br>
      請由具備「管理伺服器」權限的人，在要設定的 Discord 伺服器輸入
      <code>/card settings</code>。機器人會私下提供一條 10 分鐘內有效、只能儲存一次的管理連結。
      <a class="login" href="/oauth/login">使用 Discord 登入並管理多個伺服器</a>
      %INVITE_BUTTON%
    </p>
  </main>
  <script>
    const state = document.querySelector('#state');
    async function check() {
      try {
        const response = await fetch('/healthz', {cache: 'no-store'});
        const data = await response.json();
        if (data.gateway_ready) {
          state.textContent = `機器人已上線：${data.user || 'Discord Bot'}`;
          state.className = 'ready';
          window.setTimeout(check, 5 * 60 * 1000);
          return;
        }
        state.textContent = '主機醒了，正在登入 Discord……';
      } catch (_) {
        state.textContent = '仍在啟動中，請不要關閉這個頁面……';
      }
      window.setTimeout(check, 2000);
    }
    check();
  </script>
</body>
</html>""".replace("%INVITE_BUTTON%", invite_button),
        )

    def _discord_client_id(self) -> str:
        client_id = os.getenv("DISCORD_CLIENT_ID", "").strip()
        if client_id:
            return client_id
        application_id = getattr(self.bot, "application_id", None)
        return str(application_id or getattr(getattr(self.bot, "user", None), "id", ""))

    def _oauth_config(self, request: web.Request) -> tuple[str, str, str] | None:
        client_id = self._discord_client_id()
        client_secret = os.getenv("DISCORD_CLIENT_SECRET", "").strip()
        if not client_id or not client_secret:
            return None
        redirect_uri = os.getenv("DISCORD_OAUTH_REDIRECT_URI", "").strip()
        if not redirect_uri:
            base_url = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
            if not base_url:
                scheme = request.headers.get("X-Forwarded-Proto", request.scheme).split(",")[0]
                host = request.headers.get("X-Forwarded-Host", request.host).split(",")[0]
                base_url = f"{scheme}://{host}"
            redirect_uri = f"{base_url}/oauth/callback"
        return client_id, client_secret, redirect_uri

    def _prune_oauth_data(self) -> None:
        now = time.time()
        self._oauth_states = {
            state: expires for state, expires in self._oauth_states.items() if expires > now
        }
        self._dashboard_sessions = {
            token: session
            for token, session in self._dashboard_sessions.items()
            if session.expires_at > now
        }

    async def oauth_login(self, request: web.Request) -> web.Response:
        config = self._oauth_config(request)
        if config is None:
            return self._private_html(
                self._message_page(
                    "Discord 登入尚未啟用",
                    "管理者仍可在伺服器使用 /card settings。網站登入需先設定 Discord OAuth Client Secret。",
                ),
                status=503,
            )
        self._prune_oauth_data()
        client_id, _client_secret, redirect_uri = config
        state = secrets.token_urlsafe(32)
        self._oauth_states[state] = time.time() + 10 * 60
        query = urlencode(
            {
                "client_id": client_id,
                "response_type": "code",
                "redirect_uri": redirect_uri,
                "scope": "identify guilds",
                "state": state,
            }
        )
        response = web.HTTPFound(f"https://discord.com/oauth2/authorize?{query}")
        response.set_cookie(
            "oauth_state",
            state,
            max_age=10 * 60,
            httponly=True,
            secure=redirect_uri.startswith("https://"),
            samesite="Lax",
        )
        response.headers["Cache-Control"] = "no-store"
        raise response

    async def _discord_exchange_code(
        self, *, code: str, client_id: str, client_secret: str, redirect_uri: str
    ) -> str:
        async with ClientSession() as session:
            async with session.post(
                "https://discord.com/api/v10/oauth2/token",
                data={
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": redirect_uri,
                },
            ) as response:
                payload = await response.json()
                if response.status != 200 or not payload.get("access_token"):
                    raise web.HTTPBadRequest(text="Discord OAuth token exchange failed")
                return str(payload["access_token"])

    async def _discord_oauth_get(self, access_token: str, path: str) -> Any:
        async with ClientSession() as session:
            async with session.get(
                f"https://discord.com/api/v10{path}",
                headers={"Authorization": f"Bearer {access_token}"},
            ) as response:
                payload = await response.json()
                if response.status != 200:
                    raise web.HTTPBadRequest(text="Discord OAuth API request failed")
                return payload

    async def oauth_callback(self, request: web.Request) -> web.Response:
        config = self._oauth_config(request)
        state = request.query.get("state", "")
        code = request.query.get("code", "")
        cookie_state = request.cookies.get("oauth_state", "")
        self._prune_oauth_data()
        if (
            config is None
            or not code
            or not state
            or not secrets.compare_digest(state, cookie_state)
            or self._oauth_states.pop(state, None) is None
        ):
            return self._private_html(
                self._message_page("登入失敗", "登入請求無效或已逾時，請回首頁重新登入。"),
                status=400,
            )

        client_id, client_secret, redirect_uri = config
        access_token = await self._discord_exchange_code(
            code=code,
            client_id=client_id,
            client_secret=client_secret,
            redirect_uri=redirect_uri,
        )
        user = await self._discord_oauth_get(access_token, "/users/@me")
        guilds = await self._discord_oauth_get(access_token, "/users/@me/guilds")
        manageable: dict[int, str] = {}
        for guild in guilds:
            permissions = int(guild.get("permissions", "0"))
            if guild.get("owner") or permissions & (1 << 5):
                guild_id = int(guild["id"])
                if self.bot.get_guild(guild_id) is not None:
                    manageable[guild_id] = str(guild.get("name") or guild_id)

        token = secrets.token_urlsafe(32)
        self._dashboard_sessions[token] = OAuthDashboardSession(
            user_id=int(user["id"]),
            display_name=str(user.get("global_name") or user.get("username") or user["id"]),
            guilds=manageable,
            csrf_token=secrets.token_urlsafe(24),
            expires_at=time.time() + 60 * 60,
        )
        response = web.HTTPFound("/dashboard")
        response.del_cookie("oauth_state")
        response.set_cookie(
            "dashboard_session",
            token,
            max_age=60 * 60,
            httponly=True,
            secure=redirect_uri.startswith("https://"),
            samesite="Lax",
        )
        response.headers["Cache-Control"] = "no-store"
        raise response

    def _dashboard_session(self, request: web.Request) -> OAuthDashboardSession | None:
        self._prune_oauth_data()
        token = request.cookies.get("dashboard_session", "")
        return self._dashboard_sessions.get(token)

    def _module_rows(self, settings: dict[str, bool]) -> str:
        rows: list[str] = []
        for module in GAME_MODULES:
            checked = " checked" if settings[module.key] else ""
            disabled = " disabled" if not module.available else ""
            badge = '<span class="soon">尚未實作</span>' if not module.available else ""
            rows.append(
                '<label class="module">'
                f'<input type="checkbox" name="module_{html.escape(module.key)}"'
                f'{checked}{disabled}>'
                '<span><strong>'
                f'{html.escape(module.name)}</strong>{badge}<small>{html.escape(module.description)}</small>'
                '</span></label>'
            )
        return "".join(rows)

    async def dashboard(self, request: web.Request) -> web.Response:
        session = self._dashboard_session(request)
        if session is None:
            raise web.HTTPFound("/oauth/login")
        cards: list[str] = []
        for guild_id, guild_name in sorted(session.guilds.items(), key=lambda item: item[1]):
            settings = self.bot.session_store.module_settings(
                guild_id, default_module_settings()
            )
            cards.append(
                f'<section><h2>{html.escape(guild_name)}</h2>'
                f'<form method="post" action="/dashboard/{guild_id}">'
                f'<input type="hidden" name="csrf" value="{html.escape(session.csrf_token, quote=True)}">'
                f'{self._module_rows(settings)}'
                '<button type="submit">儲存這個伺服器</button></form></section>'
            )
        if not cards:
            cards.append(
                '<section><p class="hint">找不到可管理且已邀請本機器人的伺服器。'
                '你必須是伺服器擁有者或具備「管理伺服器」權限。</p></section>'
            )
        return self._private_html(
            f"""<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>管理遊戲模組</title>
<style>{self._management_css()}</style></head><body><main><h1>管理遊戲模組</h1>
<p class="hint">已登入為 {html.escape(session.display_name)}。設定依伺服器分開儲存；關閉模組不會中斷已開始的遊戲。</p>
{''.join(cards)}</main></body></html>"""
        )

    async def dashboard_save(self, request: web.Request) -> web.Response:
        session = self._dashboard_session(request)
        try:
            guild_id = int(request.match_info["guild_id"])
        except ValueError:
            raise web.HTTPNotFound()
        if (
            session is None
            or guild_id not in session.guilds
            or self.bot.get_guild(guild_id) is None
        ):
            raise web.HTTPForbidden(text="You cannot manage this guild")
        form = await request.post()
        if not secrets.compare_digest(str(form.get("csrf", "")), session.csrf_token):
            raise web.HTTPForbidden(text="Invalid CSRF token")
        settings = {
            module.key: f"module_{module.key}" in form
            for module in GAME_MODULES
            if module.available
        }
        self.bot.session_store.set_module_settings(
            guild_id, settings, updated_by=session.user_id
        )
        guild_name = html.escape(session.guilds[guild_id])
        return self._private_html(
            self._message_page(
                "設定已儲存",
                f"{guild_name} 的遊戲模組已更新。<a href='/dashboard'>回到所有伺服器</a>",
            )
        )

    @staticmethod
    def _management_css() -> str:
        return """:root{color-scheme:dark;font-family:system-ui,sans-serif}body{margin:0;background:#17181c;color:#f5f5f5}
main{width:min(46rem,calc(100% - 2rem));margin:2rem auto;padding:1.5rem;box-sizing:border-box}
section{margin:1rem 0 1.5rem;padding:1.25rem;background:#23252b;border:1px solid #34363f;border-radius:1rem}
h1{font-size:1.6rem}h2{font-size:1.25rem}.hint{color:#b8bbc6;line-height:1.6}.module{display:flex;gap:.8rem;
align-items:flex-start;padding:.8rem;margin:.6rem 0;background:#30333c;border-radius:.7rem;cursor:pointer}
.module input{margin-top:.25rem;transform:scale(1.3)}.module span{display:block}.module small{display:block;color:#b8bbc6;
margin-top:.2rem;line-height:1.4}.soon{font-size:.75rem;color:#ffd36a;margin-left:.5rem}button{width:100%;padding:.85rem;
border:0;border-radius:.65rem;background:#5865f2;color:white;font-weight:700;font-size:1rem;cursor:pointer}button:hover{background:#4752c4}"""

    def _admin_access(self, token: str):
        store = getattr(self.bot, "session_store", None)
        if store is None:
            return None
        return store.get_admin_access(token)

    @staticmethod
    def _private_html(text: str, *, status: int = 200) -> web.Response:
        response = web.Response(text=text, content_type="text/html", charset="utf-8", status=status)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; style-src 'unsafe-inline'; "
            "form-action 'self'; frame-ancestors 'none'"
        )
        return response

    async def manage_modules(self, request: web.Request) -> web.Response:
        token = request.match_info["token"]
        access = self._admin_access(token)
        if access is None:
            return self._private_html(
                self._message_page("連結已失效", "請回 Discord 重新使用 /card settings。"),
                status=404,
            )

        guild = self.bot.get_guild(access.guild_id)
        guild_name = html.escape(guild.name if guild is not None else str(access.guild_id))
        settings = self.bot.session_store.module_settings(
            access.guild_id, default_module_settings()
        )
        rows: list[str] = []
        for module in GAME_MODULES:
            checked = " checked" if settings[module.key] else ""
            disabled = " disabled" if not module.available else ""
            badge = '<span class="soon">尚未實作</span>' if not module.available else ""
            rows.append(
                '<label class="module">'
                f'<input type="checkbox" name="module_{html.escape(module.key)}"'
                f'{checked}{disabled}>'
                '<span><strong>'
                f'{html.escape(module.name)}</strong>{badge}<small>{html.escape(module.description)}</small>'
                '</span></label>'
            )

        safe_token = html.escape(token, quote=True)
        return self._private_html(
            f"""<!doctype html>
<html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{guild_name}｜遊戲模組</title>
<style>
:root{{color-scheme:dark;font-family:system-ui,sans-serif}}body{{margin:0;background:#17181c;color:#f5f5f5}}
main{{width:min(42rem,calc(100% - 2rem));margin:2rem auto;padding:1.5rem;box-sizing:border-box;
background:#23252b;border:1px solid #34363f;border-radius:1rem}}h1{{font-size:1.5rem;margin:.2rem 0}}
.hint{{color:#b8bbc6;line-height:1.6}}.module{{display:flex;gap:.8rem;align-items:flex-start;padding:1rem;
margin:.7rem 0;background:#30333c;border-radius:.7rem;cursor:pointer}}.module input{{margin-top:.25rem;transform:scale(1.35)}}
.module span{{display:block}}.module small{{display:block;color:#b8bbc6;margin-top:.25rem;line-height:1.45}}
.soon{{font-size:.75rem;color:#ffd36a;margin-left:.5rem}}button{{width:100%;padding:.9rem;border:0;border-radius:.65rem;
background:#5865f2;color:white;font-weight:700;font-size:1rem;cursor:pointer}}button:hover{{background:#4752c4}}
</style></head><body><main><h1>{guild_name}</h1>
<p class="hint">選擇這個伺服器允許建立的遊戲。關閉模組不會強制中斷已經開始的牌局。</p>
<form method="post" action="/manage/{safe_token}">{''.join(rows)}
<button type="submit">儲存這個伺服器的設定</button></form>
<p class="hint">此私人連結只能儲存一次，且會在 10 分鐘後失效。</p>
</main></body></html>"""
        )

    async def save_modules(self, request: web.Request) -> web.Response:
        token = request.match_info["token"]
        access = self._admin_access(token)
        if access is None:
            return self._private_html(
                self._message_page("無法儲存", "這條連結已使用或已過期。"),
                status=404,
            )
        form = await request.post()
        settings = {
            module.key: f"module_{module.key}" in form
            for module in GAME_MODULES
            if module.available
        }
        self.bot.session_store.set_module_settings(
            access.guild_id, settings, updated_by=access.user_id
        )
        self.bot.session_store.consume_admin_link(token)
        guild = self.bot.get_guild(access.guild_id)
        guild_name = html.escape(guild.name if guild is not None else str(access.guild_id))
        return self._private_html(
            self._message_page("設定已儲存", f"{guild_name} 的遊戲模組已更新；這條連結現在已失效。")
        )

    @staticmethod
    def _message_page(title: str, message: str) -> str:
        return f"""<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title>
<style>:root{{color-scheme:dark;font-family:system-ui,sans-serif}}body{{margin:0;min-height:100vh;
display:grid;place-items:center;background:#17181c;color:#f5f5f5}}main{{width:min(34rem,calc(100% - 2rem));
padding:2rem;background:#23252b;border:1px solid #34363f;border-radius:1rem}}p{{color:#c7cad4;line-height:1.6}}
a{{color:#9da5ff}}</style></head><body><main><h1>{title}</h1><p>{message}</p>
<a href="/">回到喚醒頁</a></main></body></html>"""

    async def interactions(self, request: web.Request) -> web.Response:
        if self.verify_key is None:
            raise web.HTTPServiceUnavailable(
                text="Discord interaction verification is not ready"
            )
        signature = request.headers.get("X-Signature-Ed25519", "")
        timestamp = request.headers.get("X-Signature-Timestamp", "")
        body = await request.read()
        try:
            self.verify_key.verify(timestamp.encode("utf-8") + body, bytes.fromhex(signature))
        except (BadSignatureError, ValueError):
            raise web.HTTPUnauthorized(text="invalid request signature")

        try:
            payload = json.loads(body)
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise web.HTTPBadRequest(text="invalid JSON")

        if payload.get("type") == 1:
            return web.json_response({"type": 1})

        # discord.py's normal dispatcher can be reused here. Its interaction
        # response adapter posts the callback to Discord while this HTTP request
        # returns 202, which is the documented out-of-band response flow.
        self.bot._connection.parse_interaction_create(payload)
        return web.Response(status=202)
