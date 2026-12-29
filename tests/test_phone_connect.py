"""Tests for phone-direct Zepto OAuth /connect, /finishconnect, DM paste, and FastAPI /callback."""

import asyncio
import logging
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from fastapi.testclient import TestClient

from saarthi.api.app import create_app
from saarthi.bot.accounts import (
    CALLBACK_ACCEPTED,
    INVALID_CALLBACK_URL,
    MISSING_CALLBACK_URL,
    NO_ACTIVE_SIGN_IN,
)
from saarthi.config import Settings
from saarthi.db.models import ShopAccount
from saarthi.shops import PracticeShop, SignedIn, SignIn, ZeptoShop, make_shop, zepto_login
from tests.fake_telegram import AMAN, BELA, CHARU, FakeTelegram, _reply
from tests.helpers import rows
from tests.test_shops import ORIGIN, ZeptoServer

SECRET_CODE = "secret-oauth-code-987654"


@pytest.fixture
def pretend_zepto(monkeypatch: pytest.MonkeyPatch) -> ZeptoServer:
    """Replace httpx2 network transport with an in-memory Zepto OAuth + MCP server."""
    fake = ZeptoServer()

    async def handle(_: Any, request: httpx2.Request) -> httpx2.Response:
        await request.aread()
        response = fake.answer(request)
        response.request = request
        return response

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", handle)
    return fake


def _extract_state(auth_url: str) -> str:
    params = parse_qs(urlsplit(auth_url).query)
    return params["state"][0]


def _extract_redirect_uri(auth_url: str) -> str:
    params = parse_qs(urlsplit(auth_url).query)
    return params["redirect_uri"][0]


# --- zepto_login dual-path & validation ---


async def test_phone_direct_callback_completes_without_touching_localhost(
    pretend_zepto: ZeptoServer,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    started_servers: list[Any] = []

    async def forbid_server(*args: Any, **kwargs: Any) -> Any:
        started_servers.append((args, kwargs))
        raise OSError("localhost blocked in test")

    monkeypatch.setattr(asyncio, "start_server", forbid_server)

    # Even with the default localhost:8787 redirect URI, phone-direct submit_callback works
    # without needing localhost:8787 to be reachable.
    shop = ZeptoShop(redirect_uri="http://localhost:8787/callback")
    sign_in = await shop.start_sign_in()
    assert sign_in.link is not None
    assert sign_in.link.startswith(f"{ORIGIN}/authorize?")
    assert sign_in.submit_callback is not None

    state = _extract_state(sign_in.link)
    redirect_uri = _extract_redirect_uri(sign_in.link)
    assert redirect_uri == "http://localhost:8787/callback"
    assert state in zepto_login._ACTIVE_CALLBACKS

    # Reject bad callbacks before submitting the real one
    assert not sign_in.submit_callback(f"{redirect_uri}?code={SECRET_CODE}&state=wrong-state")
    assert not sign_in.submit_callback(f"{redirect_uri}?state={state}")
    assert not sign_in.submit_callback(f"{redirect_uri}?code=&state={state}")
    assert not sign_in.submit_callback("not-a-url")
    assert not sign_in.task.done()

    # Valid callback completes sign-in
    callback_url = f"{redirect_uri}?code={SECRET_CODE}&state={state}&iss={ORIGIN}"
    assert sign_in.submit_callback(callback_url)
    # Replay is rejected
    assert not sign_in.submit_callback(callback_url)

    signed_in = await asyncio.wait_for(sign_in.task, 5)
    assert signed_in.description == "the Zepto account of Asha"
    assert "saved-token" in signed_in.login
    assert state not in zepto_login._ACTIVE_CALLBACKS
    assert SECRET_CODE not in caplog.text


async def test_https_redirect_uri_does_not_bind_loopback_server(
    pretend_zepto: ZeptoServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fail_if_called(*_: Any, **__: Any) -> Any:
        raise AssertionError("Should not bind loopback server for HTTPS redirect_uri")

    monkeypatch.setattr(asyncio, "start_server", fail_if_called)

    shop = ZeptoShop(redirect_uri="https://saarthi.example/callback")
    sign_in = await shop.start_sign_in()
    assert sign_in.link is not None
    assert sign_in.submit_callback is not None
    state = _extract_state(sign_in.link)
    assert _extract_redirect_uri(sign_in.link) == "https://saarthi.example/callback"

    assert sign_in.submit_callback(
        f"https://saarthi.example/callback?code={SECRET_CODE}&state={state}&iss={ORIGIN}"
    )
    signed_in = await asyncio.wait_for(sign_in.task, 5)
    assert signed_in.description == "the Zepto account of Asha"
    assert state not in zepto_login._ACTIVE_CALLBACKS


async def test_cancelled_sign_in_unregisters_state(
    pretend_zepto: ZeptoServer,
) -> None:
    shop = ZeptoShop(redirect_uri="https://saarthi.example/callback")
    sign_in = await shop.start_sign_in()
    assert sign_in.link is not None
    state = _extract_state(sign_in.link)
    assert state in zepto_login._ACTIVE_CALLBACKS

    sign_in.task.cancel()
    await asyncio.gather(sign_in.task, return_exceptions=True)
    assert state not in zepto_login._ACTIVE_CALLBACKS


# --- FastAPI GET /callback ---


async def test_fastapi_callback_endpoint_valid_and_invalid(
    pretend_zepto: ZeptoServer,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    client = TestClient(create_app())

    # Unknown / expired state returns 400
    bad = client.get(f"/callback?code={SECRET_CODE}&state=unknown-state")
    assert bad.status_code == 400
    assert SECRET_CODE not in bad.text

    # Start an active HTTPS sign-in so its state is registered
    shop = ZeptoShop(redirect_uri="https://saarthi.example/callback")
    sign_in = await shop.start_sign_in()
    assert sign_in.link is not None
    state = _extract_state(sign_in.link)

    # Missing code returns 400 and does not finish sign-in
    missing_code = client.get(f"/callback?state={state}")
    assert missing_code.status_code == 400
    assert not sign_in.task.done()

    # Valid code + state returns 200 and finishes sign-in
    ok = client.get(f"/callback?code={SECRET_CODE}&state={state}&iss={ORIGIN}")
    assert ok.status_code == 200
    assert "Connected!" in ok.text
    assert SECRET_CODE not in ok.text

    signed_in = await asyncio.wait_for(sign_in.task, 5)
    assert signed_in.description == "the Zepto account of Asha"
    assert state not in zepto_login._ACTIVE_CALLBACKS
    saarthi_logs = [
        record.getMessage() for record in caplog.records if record.name.startswith("saarthi")
    ]
    assert all(SECRET_CODE not in msg for msg in saarthi_logs)


# --- Bot /finishconnect and private DM callback pasting ---


class PhoneCallbackShop(PracticeShop):
    """Test shop with a real state-checked submit_callback."""

    def __init__(self, expected_state: str = "state-123") -> None:
        super().__init__()
        self.expected_state = expected_state
        self.received_urls: list[str] = []

    async def start_sign_in(self) -> SignIn:
        done: asyncio.Future[str] = asyncio.get_running_loop().create_future()

        def submit(url: str) -> bool:
            if done.done():
                return False
            if not zepto_login._is_valid_callback_url(url.strip(), self.expected_state):
                return False
            self.received_urls.append(url.strip())
            done.set_result(url.strip())
            return True

        async def wait() -> SignedIn:
            await done
            return SignedIn("secret-login-token", "the Zepto account of Bela")

        link = f"https://auth.zepto.co.in/authorize?state={self.expected_state}"
        return SignIn(link, asyncio.create_task(wait()), submit_callback=submit)


async def test_private_dm_callback_paste_completes_sign_in(
    flat: FakeTelegram,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    shop = PhoneCallbackShop(expected_state="dm-state-1")
    flat.app.bot_data["shop"] = shop
    flat.sent.clear()
    flat.private.clear()

    await flat.write(BELA, "/connect")
    assert "On your phone" in flat.last_text
    assert "/finishconnect" in flat.last_text
    assert BELA["id"] in flat.app.bot_data["sign_in_callbacks"]

    # Wrong user pasting Bela's callback URL in DM is rejected
    callback_url = f"http://localhost:8787/callback?code={SECRET_CODE}&state=dm-state-1"
    await flat.write(CHARU, callback_url, chat=CHARU["id"])
    assert flat.private[-1]["text"] == NO_ACTIVE_SIGN_IN
    assert SECRET_CODE not in flat.private[-1]["text"]

    # Bela pasting wrong state in DM is rejected
    wrong_state_url = f"http://localhost:8787/callback?code={SECRET_CODE}&state=wrong"
    await flat.write(BELA, wrong_state_url, chat=BELA["id"])
    assert flat.private[-1]["text"] == INVALID_CALLBACK_URL
    assert SECRET_CODE not in flat.private[-1]["text"]

    # Bela pasting the real callback URL in DM completes sign-in
    saving = list(flat.app.bot_data["sign_ins"].values())
    await flat.write(BELA, callback_url, chat=BELA["id"])
    assert flat.private[-1]["text"] == CALLBACK_ACCEPTED
    assert SECRET_CODE not in flat.private[-1]["text"]

    await asyncio.wait_for(asyncio.gather(*saving), 5)
    assert "Bela, is this your account: the Zepto account of Bela?" in flat.last_text
    assert BELA["id"] not in flat.app.bot_data["sign_in_callbacks"]
    [account] = await rows(ShopAccount)
    assert account.description == "the Zepto account of Bela"
    assert SECRET_CODE not in caplog.text


async def test_finishconnect_in_group_deletes_message_and_completes_sign_in(
    flat: FakeTelegram,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    shop = PhoneCallbackShop(expected_state="grp-state-1")
    flat.app.bot_data["shop"] = shop
    flat.sent.clear()

    deleted_messages: list[dict[str, Any]] = []
    original_do_request = flat.do_request

    async def recording_do_request(
        url: str, method: str, request_data: Any = None, *args: Any, **kwargs: Any
    ) -> tuple[int, bytes]:
        if url.rsplit("/", 1)[1] == "deleteMessage":
            deleted_messages.append(dict(request_data.parameters if request_data else {}))
            return _reply(True)
        return await original_do_request(url, method, request_data, *args, **kwargs)

    monkeypatch.setattr(flat, "do_request", recording_do_request)

    await flat.write(BELA, "/connect")
    saving = list(flat.app.bot_data["sign_ins"].values())

    # /finishconnect without URL asks for the full URL (and still deletes group command)
    await flat.write(BELA, "/finishconnect")
    assert flat.last_text == MISSING_CALLBACK_URL
    assert len(deleted_messages) == 1

    # /finishconnect with valid URL in group deletes the message and finishes sign-in
    callback_url = f"http://localhost:8787/callback?code={SECRET_CODE}&state=grp-state-1"
    await flat.write(BELA, f"/finishconnect {callback_url}")
    assert len(deleted_messages) == 2

    await asyncio.wait_for(asyncio.gather(*saving), 5)
    assert any(CALLBACK_ACCEPTED in msg["text"] for msg in flat.sent)
    assert any("the Zepto account of Bela" in msg["text"] for msg in flat.sent)
    assert all(SECRET_CODE not in msg["text"] for msg in flat.sent)
    assert SECRET_CODE not in caplog.text


async def test_finishconnect_rejected_when_no_active_sign_in(
    flat: FakeTelegram,
) -> None:
    flat.private.clear()
    await flat.write(
        AMAN,
        f"/finishconnect http://localhost:8787/callback?code={SECRET_CODE}&state=expired",
        chat=AMAN["id"],
    )
    assert flat.private[-1]["text"] == NO_ACTIVE_SIGN_IN
    assert SECRET_CODE not in flat.private[-1]["text"]


def test_zepto_redirect_uri_setting_and_make_shop() -> None:
    default_settings = Settings()
    assert default_settings.zepto_redirect_uri == "http://localhost:8787/callback"

    custom = Settings(shop="zepto", zepto_redirect_uri="https://saarthi.example/callback")
    shop = make_shop(custom)
    assert isinstance(shop, ZeptoShop)
    assert shop._redirect_uri == "https://saarthi.example/callback"
