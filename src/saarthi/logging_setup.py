"""Logging that never writes the bot token."""

import logging


class _HideToken(logging.Formatter):
    """Removes the bot token from the finished log text, including error traces.

    python-telegram-bot puts the token in the text of its "invalid token" error.
    """

    def __init__(self, token: str) -> None:
        super().__init__("%(asctime)s %(levelname)s %(name)s: %(message)s")
        self._token = token

    def format(self, record: logging.LogRecord) -> str:
        text = super().format(record)
        return text.replace(self._token, "[bot token]") if self._token else text


def setup_logging(bot_token: str) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(_HideToken(bot_token))
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    # At INFO, httpx logs every request address, and Telegram's addresses contain the token. The
    # MCP package logs the ID of its connection to a shop.
    for name in ("httpx", "httpcore", "httpx2", "mcp"):
        logging.getLogger(name).setLevel(logging.WARNING)
