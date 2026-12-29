"""Puts long texts into messages that Telegram accepts, without leaving anything out."""

from dataclasses import dataclass, field

from telegram import InlineKeyboardButton, MessageEntity

from saarthi.bot.telegram_tools import link_words, tag_person, telegram_length
from saarthi.db.models import Member

MAX_LENGTH = 4000  # Telegram allows 4096 units. The rest is for "(Part 1 of 2)".
MAX_BUTTONS = 90  # Telegram allows 100. The cart adds a few at the end.
MAX_TAGS = 90  # of people and links. Telegram ignores all after the first 100.


@dataclass(frozen=True)
class Link:
    """Words that open a web page. People see only the words."""

    text: str
    url: str


@dataclass
class Line:
    """One line of text. Between its two texts, it can tag a person or have a link."""

    text: str
    person: Member | None = None
    text_after: str = ""
    button: InlineKeyboardButton | None = None
    link: Link | None = None  # only without a person

    @property
    def middle(self) -> str:
        if self.person:
            return self.person.name
        return self.link.text if self.link else ""

    @property
    def plain(self) -> str:
        return self.text + self.middle + self.text_after

    @property
    def length(self) -> int:
        return telegram_length(f"\n\n{self.plain}")


@dataclass
class Section:
    """A heading with its lines. If they need two messages, both messages show the heading."""

    heading: Line
    lines: list[Line] = field(default_factory=list)

    @property
    def plain(self) -> str:
        return "\n".join(line.plain for line in [self.heading, *self.lines])


@dataclass
class Draft:
    """A message that is not sent yet."""

    text: str = ""
    tags: list[MessageEntity] = field(default_factory=list)
    buttons: list[InlineKeyboardButton] = field(default_factory=list)

    def has_room_for(self, lines: list[Line]) -> bool:
        length = telegram_length(self.text) + sum(line.length for line in lines)
        buttons = len(self.buttons) + sum(line.button is not None for line in lines)
        tags = len(self.tags) + sum(bool(line.person or line.link) for line in lines)
        return length <= MAX_LENGTH and buttons <= MAX_BUTTONS and tags <= MAX_TAGS

    def add(self, line: Line, space_before: str = "\n") -> None:
        self.text += (space_before if self.text else "") + line.text
        offset = telegram_length(self.text)
        if line.person:
            self.tags.append(tag_person(line.person.telegram_user_id, line.person.name, offset))
        elif line.link:
            self.tags.append(link_words(line.link.text, line.link.url, offset))
        self.text += line.middle + line.text_after
        if line.button:
            self.buttons.append(line.button)


def write_drafts(sections: list[Section]) -> list[Draft]:
    drafts = [Draft()]
    for section in sections:
        # The heading is never alone at the end of a message.
        _add(drafts, section.heading, section.lines[:1])
        for line in section.lines[1:]:
            if drafts[-1].has_room_for([line]):
                drafts[-1].add(line)
            else:
                _add(drafts, section.heading, [line])
    if len(drafts) > 1:
        for number, draft in enumerate(drafts, start=1):
            draft.text += f"\n\n(Part {number} of {len(drafts)})"
    return drafts


def _add(drafts: list[Draft], heading: Line, lines: list[Line]) -> None:
    if not drafts[-1].has_room_for([heading, *lines]):
        drafts.append(Draft())
    drafts[-1].add(heading, space_before="\n\n")
    for line in lines:
        drafts[-1].add(line)
