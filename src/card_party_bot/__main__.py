import asyncio
import os

import discord
from dotenv import load_dotenv

from .discord_app import CardPartyBot


async def run_bot(
    token: str,
    *,
    bot: CardPartyBot | None = None,
    initial_backoff: float = 30.0,
    max_backoff: float = 10 * 60.0,
) -> None:
    """Keep the web service healthy while Discord temporarily rate-limits login."""

    client = bot or CardPartyBot()
    backoff = initial_backoff
    try:
        # Render must be able to answer /healthz before the Gateway login succeeds.
        # DISCORD_PUBLIC_KEY is configured in production, so this does not need an
        # authenticated Discord API request.
        await client.ensure_interaction_server(lookup_public_key=False)
        while True:
            try:
                await client.start(token, reconnect=True)
                return
            except discord.HTTPException as error:
                if error.status != 429:
                    raise
                # A failed login happens before discord.py enters its normal
                # client context, so close the temporary HTTP session ourselves.
                # Its session owns the TCP connector; reset both so static_login
                # can create a fully fresh pair on the next attempt.
                await client.http.close()
                client.http.connector = discord.utils.MISSING
                client.http.clear()
                print(
                    "Discord 暫時限制登入；網站保持在線，"
                    f"{backoff:.0f} 秒後重試 Gateway。"
                )
                await asyncio.sleep(backoff)
                backoff = min(max_backoff, max(initial_backoff, backoff * 2))
    finally:
        await client.close()


def main() -> None:
    load_dotenv()
    token = os.getenv("DISCORD_TOKEN", "").strip()
    if not token:
        raise SystemExit("找不到 DISCORD_TOKEN；請複製 .env.example 為 .env 並填入 Bot Token。")
    asyncio.run(run_bot(token))


if __name__ == "__main__":
    main()
