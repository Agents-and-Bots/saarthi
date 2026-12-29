"""Logging that never writes tokens, API keys, or OAuth credentials."""

import logging
import re

_SECRET_PATTERN = re.compile(
    r"(?i)(bearer\s+|access_token[\"':=\s]+|refresh_token[\"':=\s]+|"
    r"api[-_]subscription[-_]key[\"':=\s]+|cookie[\"':=\s]+|[?&](?:code|token)=)"
    r"[^\s\"',&;]+"
)


class _HideToken(logging.Formatter):
    """Removes configured secrets and common auth tokens from finished log text.

    python-telegram-bot puts the token in the text of its "invalid token" error, and HTTP/OAuth
    libraries can include bearer tokens, cookies, API keys, or callback codes in warnings.
    """

    def __init__(self, token: str, extra_secrets: tuple[str, ...] = ()) -> None:
        super().__init__("%(asctime)s %(levelname)s %(name)s: %(message)s")
        self._token = token
        self._extra_secrets = tuple(secret for secret in extra_secrets if secret)

    def format(self, record: logging.LogRecord) -> str:
        text = super().format(record)
        if self._token:
            text = text.replace(self._token, "[bot token]")
        for secret in self._extra_secrets:
            text = text.replace(secret, "[redacted]")
        return _SECRET_PATTERN.sub(r"\1[redacted]", text)


def setup_logging(bot_token: str, *extra_secrets: str) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(_HideToken(bot_token, extra_secrets))
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    # At INFO, httpx logs every request address, and Telegram's addresses contain the token.
    for name in ("httpx", "httpcore", "httpx2", "sarvamai"):
        logging.getLogger(name).setLevel(logging.WARNING)
    # The MCP package can log a part of a shop's answer, for example an address. "client" is the
    # name that its sessions use.
    for name in ("mcp", "client"):
        logging.getLogger(name).setLevel(logging.CRITICAL)
