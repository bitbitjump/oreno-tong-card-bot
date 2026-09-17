from __future__ import annotations

import html
import json
from typing import Any

from aiohttp import web
from nacl.exceptions import BadSignatureError
from nacl.signing import VerifyKey

from .guild_modules import GAME_MODULES, default_module_settings


class InteractionServer:
    """HTTP receiver for Discord commands/components alongside a tiny Gateway.

    Discord sends slash commands, buttons, selects and modals to this endpoint.
    The Gateway connection remains available only for ordinary message events,
    such as mentioning the bot and session-scoped Party rules.
    """

    def __init__(self, bot: Any, public_key: str) -> None:
        self.bot = bot
        self.verify_key = VerifyKey(bytes.fromhex(public_key.strip()))
        self.runner: web.AppRunner | None = None

    def create_app(self) -> web.Application:
        app = web.Application(client_max_size=2 * 1024 * 1024)
        app.router.add_get("/", self.wake_page)
        app.router.add_get("/healthz", self.health)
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
</html>""",
        )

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
