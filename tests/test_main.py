import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord

from card_party_bot.__main__ import run_bot


def rate_limit_error() -> discord.HTTPException:
    return discord.HTTPException(
        SimpleNamespace(status=429, reason="Too Many Requests"),
        {"code": 0, "message": "temporarily rate limited"},
    )


class StartupTest(unittest.IsolatedAsyncioTestCase):
    async def test_rate_limited_gateway_retries_without_stopping_http_server(self) -> None:
        bot = AsyncMock()
        bot.http.clear = Mock()
        bot.start = AsyncMock(side_effect=[rate_limit_error(), None])

        with unittest.mock.patch("asyncio.sleep", AsyncMock()) as sleep:
            await run_bot(
                "token",
                bot=bot,
                initial_backoff=2,
                max_backoff=8,
            )

        bot.ensure_interaction_server.assert_awaited_once_with(
            lookup_public_key=False
        )
        self.assertEqual(bot.start.await_count, 2)
        bot.http.close.assert_awaited_once()
        bot.http.clear.assert_called_once()
        self.assertIs(bot.http.connector, discord.utils.MISSING)
        sleep.assert_awaited_once_with(2)
        bot.close.assert_awaited_once()

    async def test_non_rate_limit_http_error_is_not_hidden(self) -> None:
        error = discord.HTTPException(
            SimpleNamespace(status=401, reason="Unauthorized"),
            {"code": 0, "message": "bad token"},
        )
        bot = AsyncMock()
        bot.start = AsyncMock(side_effect=error)

        with self.assertRaises(discord.HTTPException):
            await run_bot("token", bot=bot)

        bot.close.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
