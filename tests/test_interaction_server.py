import json
import os
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import TestClient, TestServer
from nacl.signing import SigningKey

from card_party_bot.interaction_server import InteractionServer
from card_party_bot.guild_modules import default_module_settings
from card_party_bot.session_store import SessionStore


class _Connection:
    def __init__(self) -> None:
        self.payloads = []

    def parse_interaction_create(self, payload) -> None:
        self.payloads.append(payload)


class _Bot:
    def __init__(self, database_path: Path) -> None:
        self._connection = _Connection()
        self.user = None
        self.session_store = SessionStore(database_path)

    def is_ready(self) -> bool:
        return True

    def get_guild(self, guild_id: int):
        return type("Guild", (), {"id": guild_id, "name": "測試伺服器"})()


class InteractionServerTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.temp_directory = tempfile.TemporaryDirectory()
        self.signing_key = SigningKey.generate()
        self.bot = _Bot(Path(self.temp_directory.name) / "state.sqlite3")
        self.receiver = InteractionServer(
            self.bot, self.signing_key.verify_key.encode().hex()
        )
        self.client = TestClient(TestServer(self.receiver.create_app()))
        await self.client.start_server()

    async def asyncTearDown(self) -> None:
        await self.client.close()
        self.temp_directory.cleanup()

    def _signed_headers(self, body: bytes, timestamp: str = "123456") -> dict[str, str]:
        signature = self.signing_key.sign(timestamp.encode() + body).signature.hex()
        return {
            "X-Signature-Ed25519": signature,
            "X-Signature-Timestamp": timestamp,
            "Content-Type": "application/json",
        }

    async def test_ping_is_verified_and_acknowledged_inline(self) -> None:
        body = json.dumps({"type": 1}).encode()
        response = await self.client.post(
            "/interactions", data=body, headers=self._signed_headers(body)
        )
        self.assertEqual(response.status, 200)
        self.assertEqual(await response.json(), {"type": 1})

    async def test_wake_page_runs_without_public_key(self) -> None:
        receiver = InteractionServer(self.bot)
        client = TestClient(TestServer(receiver.create_app()))
        await client.start_server()
        try:
            health = await client.get("/healthz")
            interaction = await client.post("/interactions", data=b"{}")
            self.assertEqual(health.status, 200)
            self.assertEqual(interaction.status, 503)
        finally:
            await client.close()

    async def test_root_page_wakes_and_reports_gateway_status(self) -> None:
        response = await self.client.get("/")
        text = await response.text()

        self.assertEqual(response.status, 200)
        self.assertIn("卡牌活動機器人喚醒器", text)
        self.assertIn("/healthz", text)
        self.assertIn("機器人已上線", text)
        self.assertIn("/card settings", text)
        self.assertIn("/oauth/login", text)

    async def test_oauth_login_requires_server_secret(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            response = await self.client.get("/oauth/login")
        self.assertEqual(response.status, 503)
        self.assertIn("/card settings", await response.text())

    async def test_wake_page_contains_invite_button_when_client_id_is_known(self) -> None:
        with patch.dict(os.environ, {"DISCORD_CLIENT_ID": "1549442873722798213"}):
            response = await self.client.get("/")
        text = await response.text()
        self.assertIn("邀請機器人到我的伺服器", text)
        self.assertIn("applications.commands", text)
        self.assertNotIn("permissions=8", text)

    async def test_oauth_dashboard_lists_only_manageable_guilds_and_saves(self) -> None:
        oauth_env = {
            "DISCORD_CLIENT_ID": "1234",
            "DISCORD_CLIENT_SECRET": "secret-for-test",
            "PUBLIC_BASE_URL": "http://cards.example",
        }
        with patch.dict(os.environ, oauth_env, clear=True):
            login = await self.client.get("/oauth/login", allow_redirects=False)
            self.assertEqual(login.status, 302)
            location = login.headers["Location"]
            query = parse_qs(urlparse(location).query)
            state = query["state"][0]
            self.assertEqual(query["scope"], ["identify guilds"])
            self.assertEqual(
                query["redirect_uri"], ["http://cards.example/oauth/callback"]
            )

            with (
                patch.object(
                    self.receiver,
                    "_discord_exchange_code",
                    AsyncMock(return_value="access-token"),
                ),
                patch.object(
                    self.receiver,
                    "_discord_oauth_get",
                    AsyncMock(
                        side_effect=[
                            {"id": "20", "username": "tester"},
                            [
                                {
                                    "id": "10",
                                    "name": "可管理伺服器",
                                    "permissions": "32",
                                    "owner": False,
                                },
                                {
                                    "id": "11",
                                    "name": "一般成員伺服器",
                                    "permissions": "0",
                                    "owner": False,
                                },
                            ],
                        ]
                    ),
                ),
            ):
                callback = await self.client.get(
                    f"/oauth/callback?code=abc&state={state}",
                    allow_redirects=False,
                )
            self.assertEqual(callback.status, 302)
            self.assertEqual(callback.headers["Location"], "/dashboard")

            dashboard = await self.client.get("/dashboard")
            text = await dashboard.text()
            self.assertEqual(dashboard.status, 200)
            self.assertIn("可管理伺服器", text)
            self.assertNotIn("一般成員伺服器", text)
            session = next(iter(self.receiver._dashboard_sessions.values()))

            saved = await self.client.post(
                "/dashboard/10",
                data={"csrf": session.csrf_token, "module_old_maid": "on"},
            )
            self.assertEqual(saved.status, 200)
            settings = self.bot.session_store.module_settings(
                10, default_module_settings()
            )
            self.assertTrue(settings["old_maid"])
            self.assertFalse(settings["big_two"])

    async def test_oauth_dashboard_rejects_bad_csrf(self) -> None:
        from card_party_bot.interaction_server import OAuthDashboardSession

        self.receiver._dashboard_sessions["session"] = OAuthDashboardSession(
            user_id=20,
            display_name="tester",
            guilds={10: "測試伺服器"},
            csrf_token="expected",
            expires_at=10**12,
        )
        self.client.session.cookie_jar.update_cookies({"dashboard_session": "session"})
        response = await self.client.post(
            "/dashboard/10", data={"csrf": "wrong", "module_big_two": "on"}
        )
        self.assertEqual(response.status, 403)

    async def test_private_module_page_saves_once(self) -> None:
        token = self.bot.session_store.create_admin_link(10, 20)
        response = await self.client.get(f"/manage/{token}")
        text = await response.text()
        self.assertEqual(response.status, 200)
        self.assertIn("測試伺服器", text)
        self.assertIn("大老二", text)
        self.assertIn("狼人殺", text)
        self.assertEqual(response.headers["Cache-Control"], "no-store")

        response = await self.client.post(
            f"/manage/{token}",
            data={"module_old_maid": "on", "module_tarot": "on"},
        )
        self.assertEqual(response.status, 200)
        self.assertIn("設定已儲存", await response.text())
        settings = self.bot.session_store.module_settings(
            10,
            {
                "big_two": True,
                "old_maid": True,
                "ninety_nine": True,
                "tarot": True,
                "story": True,
                "oracle": True,
                "werewolf": False,
            },
        )
        self.assertFalse(settings["big_two"])
        self.assertTrue(settings["old_maid"])
        self.assertTrue(settings["tarot"])
        self.assertFalse(settings["story"])

        response = await self.client.get(f"/manage/{token}")
        self.assertEqual(response.status, 404)

    async def test_component_is_dispatched_and_returns_accepted(self) -> None:
        payload = {"type": 3, "data": {"component_type": 2, "custom_id": "x"}}
        body = json.dumps(payload).encode()
        response = await self.client.post(
            "/interactions", data=body, headers=self._signed_headers(body)
        )
        self.assertEqual(response.status, 202)
        self.assertEqual(self.bot._connection.payloads, [payload])

    async def test_invalid_signature_is_rejected(self) -> None:
        body = json.dumps({"type": 1}).encode()
        response = await self.client.post(
            "/interactions",
            data=body,
            headers={
                "X-Signature-Ed25519": "00" * 64,
                "X-Signature-Timestamp": "123456",
            },
        )
        self.assertEqual(response.status, 401)


if __name__ == "__main__":
    unittest.main()
