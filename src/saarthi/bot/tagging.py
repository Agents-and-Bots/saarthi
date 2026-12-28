"""Finds out if a message is meant for Saarthi: it tags the bot, or replies to its message."""

from telegram import Bot, Message, MessageEntity


def is_tagged(message: Message, bot: Bot) -> bool:
    replied_to = message.reply_to_message
    is_reply = bool(replied_to and replied_to.from_user and replied_to.from_user.id == bot.id)
    return is_reply or bool(_find_tags(message, bot))


def without_tags(message: Message, bot: Bot) -> str:
    """Return the text without "@saarthi_bot", so that the agent reads only what was asked."""
    units = (message.text or "").encode("utf-16-le")  # Telegram counts in these units of two bytes
    for tag in sorted(_find_tags(message, bot), key=lambda tag: tag.offset, reverse=True):
        units = units[: tag.offset * 2] + units[(tag.offset + tag.length) * 2 :]
    return units.decode("utf-16-le").strip()


def _find_tags(message: Message, bot: Bot) -> list[MessageEntity]:
    kinds = [MessageEntity.MENTION, MessageEntity.TEXT_MENTION]
    if message.text:
        found = message.parse_entities(kinds)
    elif message.caption:  # the text under a voice note
        found = message.parse_caption_entities(kinds)
    else:
        return []
    username = f"@{bot.username}".casefold()
    return [
        tag
        for tag, text in found.items()
        if (tag.user.id == bot.id if tag.user else text.casefold() == username)
    ]
