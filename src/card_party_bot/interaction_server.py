from __future__ import annotations

import json
from typing import Any

from aiohttp import web
from nacl.exceptions import BadSignatureError
from nacl.signing import VerifyKey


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
  <title>撲克台喚醒器</title>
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
    small { color: #b8bbc6; line-height: 1.6; }
  </style>
</head>
<body>
  <main>
    <h1>撲克台喚醒器</h1>
    <p id="state" class="waiting">正在叫醒機器人，請稍候……</p>
    <small>看到「已上線」後就能回到 Discord 使用指令。免費主機閒置後會再次休眠，下次再開這個網址即可。</small>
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
