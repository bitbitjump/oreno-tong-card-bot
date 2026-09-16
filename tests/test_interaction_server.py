import json
import unittest

from aiohttp.test_utils import TestClient, TestServer
from nacl.signing import SigningKey

from card_party_bot.interaction_server import InteractionServer


class _Connection:
    def __init__(self) -> None:
        self.payloads = []

    def parse_interaction_create(self, payload) -> None:
        self.payloads.append(payload)


class _Bot:
    def __init__(self) -> None:
        self._connection = _Connection()
        self.user = None

    def is_ready(self) -> bool:
        return True


class InteractionServerTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.signing_key = SigningKey.generate()
        self.bot = _Bot()
        receiver = InteractionServer(
            self.bot, self.signing_key.verify_key.encode().hex()
        )
        self.client = TestClient(TestServer(receiver.create_app()))
        await self.client.start_server()

    async def asyncTearDown(self) -> None:
        await self.client.close()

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

    async def test_root_page_wakes_and_reports_gateway_status(self) -> None:
        response = await self.client.get("/")
        text = await response.text()

        self.assertEqual(response.status, 200)
        self.assertIn("撲克台喚醒器", text)
        self.assertIn("/healthz", text)
        self.assertIn("機器人已上線", text)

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
