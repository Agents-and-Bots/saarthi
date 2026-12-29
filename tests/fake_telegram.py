"""A pretend Telegram server.

Everybody writes in the group if a test does not say where, but a cook in their private chat.

The tests use the real bot application and the real handlers. Only the network is replaced: this
class answers the bot's requests from memory and remembers what the bot sent.
"""

import json
import re
from datetime import UTC, datetime
from typing import Any

from telegram import Update
from telegram.ext import Application
from telegram.request import BaseRequest, RequestData

from saarthi.bot.app import add_handlers
from saarthi.bot.processor import ChatProcessor
from saarthi.bot.timer import do_what_is_due
from saarthi.shops import PracticeShop, Shop
from tests.fake_sarvam import FakeSarvam

BOT = {"id": 999, "is_bot": True, "first_name": "Saarthi", "username": "saarthi_test_bot"}
TOKEN = "999:TEST-TOKEN"
GROUP = -100
NOW = int(datetime(2026, 12, 27, 12, 0, tzinfo=UTC).timestamp())


def person(user_id: int, name: str, is_bot: bool = False) -> dict[str, Any]:
    return {"id": user_id, "is_bot": is_bot, "first_name": name}


AMAN = person(1, "Aman")
BELA = person(2, "Bela")
CHARU = person(3, "Charu")
DEV = person(4, "Dev")
DIDI = person(50, "Didi")
SUNITA = person(51, "Sunita")
COOKS = (DIDI, SUNITA)
OTHER_BOT = person(70, "Music Bot", is_bot=True)


class FakeTelegram(BaseRequest):
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []  # new messages in groups
        self.private: list[dict[str, Any]] = []  # new messages in private chats
        self.log: list[dict[str, Any]] = []  # both, in their order
        self.edits: list[dict[str, Any]] = []
        self.with_buttons: list[dict[str, Any]] = []  # all messages and edits so far
        self.answers: list[dict[str, Any]] = []  # notes shown after a tap
        self.voices: list[RequestData] = []  # voice notes the bot sent
        self.actions: list[dict[str, Any]] = []  # such as "typing"
        self.downloads = 0
        self.sarvam = FakeSarvam()
        self.shop: Shop = PracticeShop()
        self.people: dict[tuple[int, int], dict[str, Any]] = {}
        self.reads_everything = False  # True if privacy mode is off. Then call bot.get_me().
        self.set_status(BOT, "administrator")
        self.failing: set[str] = set()  # names of methods that Telegram refuses
        self.refused_words = ""  # messages with these words are refused
        self.failure_status = 400
        self.blocked_by: set[int] = set()  # IDs of people who blocked the bot
        self.app: Application = None  # set by start()
        self._last_id = 0

    # --- Setting up ---

    async def start(self) -> None:
        builder = Application.builder().token(TOKEN).request(self).get_updates_request(self)
        self.app = builder.concurrent_updates(ChatProcessor()).build()
        add_handlers(self.app)
        self.app.bot_data["sarvam"] = self.sarvam
        self.app.bot_data["chat_model"] = self.sarvam.model
        self.app.bot_data["shop"] = self.shop
        await self.app.initialize()

    def set_status(self, user: dict[str, Any], status: str, group: int = GROUP) -> None:
        self.people[(group, user["id"])] = _chat_member(user, status)

    # --- Things people do ---

    async def write(
        self, user: dict[str, Any], text: str, chat: int | None = None, **extra: Any
    ) -> None:
        entities = []
        if text.startswith("/"):
            length = len(text.split()[0])
            entities = [{"type": "bot_command", "offset": 0, "length": length}]
        await self.message(user, chat, text=text, entities=entities, **extra)

    async def ask(self, user: dict[str, Any], question: str, chat: int | None = None) -> None:
        """Tag Saarthi in a message."""
        tag = "@saarthi_test_bot"
        entities = [{"type": "mention", "offset": 0, "length": len(tag)}]
        await self.message(user, chat, text=f"{tag} {question}", entities=entities)

    async def edit(self, user: dict[str, Any], text: str, chat: int | None = None) -> None:
        """Change an old message."""
        message = self._message(user, chat, text=text, edit_date=NOW)
        await self._receive({"edited_message": message})

    async def message(self, user: dict[str, Any], chat: int | None = None, **content: Any) -> None:
        await self._receive({"message": self._message(user, chat, **content)})

    async def speak(
        self, user: dict[str, Any], text: str, chat: int | None = None, **extra: Any
    ) -> None:
        """Send a voice note. The pretend Sarvam hears the text."""
        self.sarvam.heard = text
        voice = {"file_id": "v", "file_unique_id": "v", "duration": 5, "file_size": 9000} | extra
        await self.message(user, chat, voice=voice)

    async def tap_label(self, user: dict[str, Any], label: str, nth: int = -1) -> None:
        """Tap a button that the bot really sent. By default the newest one with this start."""
        found = [
            (button["callback_data"], message)
            for message in self.with_buttons
            for row in message.get("reply_markup", {}).get("inline_keyboard", [])
            for button in row
            if button["text"].startswith(label)
        ]
        data, message = found[nth]
        await self.tap(user, data, message["chat_id"], reply_markup=message["reply_markup"])

    async def tap(
        self, user: dict[str, Any], data: str, chat: int | None = None, **message: Any
    ) -> None:
        query = {
            "id": str(self._next_id()),
            "from": user,
            "chat_instance": "x",
            "data": data,
            "message": self._message(BOT, chat or chat_of(user), text="buttons") | message,
        }
        await self._receive({"callback_query": query})

    async def change_bot_status(self, old: str, new: str, chat: int | None = None) -> None:
        change = {
            "chat": _chat(chat or GROUP),
            "from": AMAN,
            "date": NOW,
            "old_chat_member": _chat_member(BOT, old),
            "new_chat_member": _chat_member(BOT, new),
        }
        await self._receive({"my_chat_member": change})

    async def tick(self) -> None:
        """Let the timer look once at what is due."""
        await do_what_is_due(self.app)

    async def _receive(self, content: dict[str, Any]) -> None:
        update = Update.de_json({"update_id": self._next_id(), **content}, self.app.bot)
        await self.app.update_processor.process_update(update, self.app.process_update(update))

    def _message(self, user: dict[str, Any], chat: int | None, **content: Any) -> dict[str, Any]:
        chat = chat or chat_of(user)
        base = {"message_id": self._next_id(), "date": NOW, "chat": _chat(chat), "from": user}
        return base | content

    def _next_id(self) -> int:
        self._last_id += 1
        return self._last_id

    # --- What the bot said ---

    def texts_since(self, count: int) -> list[str]:
        """Return the newest texts in the group, without the lines about what the cook has said.

        Those lines are tested in test_cook.py, and all_texts_since() has them too.
        """
        return [text for text in self.all_texts_since(count) if " (cook) " not in text]

    def all_texts_since(self, count: int) -> list[str]:
        return [message["text"] for message in self.sent[count:]]

    def heard_since(self, count: int, user: dict[str, Any]) -> list[str]:
        """Return the texts after this place in the log, in the chat where this person writes."""
        chat = chat_of(user)
        texts = [message["text"] for message in self.log[count:] if message["chat_id"] == chat]
        return [text for text in texts if " (cook) " not in text]

    @property
    def last_labels(self) -> list[str]:
        """The buttons under the newest message."""
        markup = self.sent[-1].get("reply_markup", {"inline_keyboard": []})
        return [button["text"] for row in markup["inline_keyboard"] for button in row]

    @property
    def last_tagged(self) -> list[str]:
        """The people who are tagged in the newest message."""
        return tagged_in(self.sent[-1])

    @property
    def last_text(self) -> str:
        return self.sent[-1]["text"]

    @property
    def last_answer(self) -> str:
        return self.answers[-1].get("text", "")

    # --- The network ---

    async def initialize(self) -> None: ...

    async def shutdown(self) -> None: ...

    @property
    def read_timeout(self) -> float:
        return 1

    async def do_request(
        self, url: str, method: str, request_data: RequestData | None = None, *_: Any, **__: Any
    ) -> tuple[int, bytes]:
        name = url.rsplit("/", 1)[1]
        if "/file/" in url:
            self.downloads += 1
            return 200, b"OggS"
        values = request_data.parameters if request_data else {}
        if name in self.failing:
            return _refuse("Test failure", self.failure_status)
        if name == "getMe":
            return _reply(BOT | {"can_read_all_group_messages": self.reads_everything})
        if name == "getChatMember":
            found = self.people.get((values["chat_id"], values["user_id"]))
            return _reply(found) if found else _refuse("Bad Request: user not found")
        if name == "sendMessage" and self.refused_words and self.refused_words in values["text"]:
            return _refuse("Test failure", self.failure_status)
        if name == "sendMessage":
            _check_message(values)
            if values["chat_id"] in self.blocked_by:
                return _refuse("Forbidden: bot was blocked by the user", 403)
            self.log.append(values)
            (self.private if values["chat_id"] > 0 else self.sent).append(values)
            self.with_buttons.append(values)
            return _reply(self._message(BOT, values["chat_id"], text=values["text"]))
        if name == "sendVoice":
            self.voices.append(request_data)
            voice = {"file_id": "x", "file_unique_id": "x", "duration": 3}
            return _reply(self._message(BOT, values["chat_id"], voice=voice))
        if name == "sendChatAction":
            self.actions.append(values)
            return _reply(True)
        if name == "getFile":
            return _reply({"file_id": "v", "file_unique_id": "v", "file_path": "voice/1.oga"})
        if name in ("editMessageText", "editMessageReplyMarkup"):
            _check_message(values) if name == "editMessageText" else _check_buttons(values)
            if self.edits and self.edits[-1] == values:
                return _refuse("Bad Request: message is not modified")
            self.edits.append(values)
            self.with_buttons.append(values)
            return _reply(self._message(BOT, values["chat_id"], text=values.get("text", "old")))
        if name == "answerCallbackQuery":
            assert len(values.get("text", "")) <= 200
            self.answers.append(values)
            return _reply(True)
        raise AssertionError(f"The bot used an unexpected Telegram method: {name}")


def tagged_in(message: dict[str, Any]) -> list[str]:
    """Return the names of the people who are tagged in a message."""
    tags = message.get("entities", [])
    return [tag["user"]["first_name"] for tag in tags if tag["type"] == "text_mention"]


def links_in(message: dict[str, Any]) -> dict[str, str]:
    """Return the words that open a page, as Telegram cuts them out of the text."""
    units = message["text"].encode("utf-16-le")
    return {
        units[tag["offset"] * 2 : (tag["offset"] + tag["length"]) * 2].decode("utf-16-le"): tag[
            "url"
        ]
        for tag in message.get("entities", [])
        if tag["type"] == "text_link"
    }


def chat_of(user: dict[str, Any]) -> int:
    """Return where this person normally writes."""
    return user["id"] if user in COOKS else GROUP


def _chat(chat_id: int) -> dict[str, Any]:
    if chat_id > 0:
        return {"id": chat_id, "type": "private", "first_name": "Someone"}
    kind = "supergroup" if chat_id <= -1000 else "group"
    return {"id": chat_id, "type": kind, "title": "Flat 402"}


def _chat_member(user: dict[str, Any], status: str) -> dict[str, Any]:
    member: dict[str, Any] = {"user": user, "status": status}
    if status == "creator":
        member["is_anonymous"] = False
    if status == "kicked":
        member["until_date"] = 0
    if status == "administrator":
        rights = (
            "can_be_edited is_anonymous can_manage_chat can_delete_messages "
            "can_manage_video_chats can_restrict_members can_promote_members can_change_info "
            "can_invite_users can_post_stories can_edit_stories can_delete_stories"
        )
        member |= dict.fromkeys(rights.split(), False)
    return member


def _check_message(values: dict[str, Any]) -> None:
    """Check Telegram's own limits, that no text can be read as formatting, and the tags."""
    units = values["text"].encode("utf-16-le")
    entities = values.get("entities", [])
    assert len(entities) <= 100
    for tag in entities:
        if tag["type"] == "text_link":
            assert values["chat_id"] < 0  # a private chat never has links
            continue
        start, end = tag["offset"] * 2, (tag["offset"] + tag["length"]) * 2
        assert units[start:end].decode("utf-16-le") == tag["user"]["first_name"]
    assert 0 < len(values["text"].encode("utf-16-le")) // 2 <= 4096
    assert "parse_mode" not in values
    if values["chat_id"] > 0:  # a private chat never has money or links
        assert not re.search(r"₹|://|\brs\b|rupee", values["text"], re.IGNORECASE)
    _check_buttons(values)


def _check_buttons(values: dict[str, Any]) -> None:
    rows = values.get("reply_markup", {}).get("inline_keyboard", [])
    assert sum(map(len, rows)) <= 100
    for row in rows:
        for button in row:
            assert 1 <= len(button["callback_data"].encode()) <= 64


def _reply(result: Any) -> tuple[int, bytes]:
    return 200, json.dumps({"ok": True, "result": result}).encode()


def _refuse(reason: str, status: int = 400) -> tuple[int, bytes]:
    return status, json.dumps({"ok": False, "error_code": status, "description": reason}).encode()
