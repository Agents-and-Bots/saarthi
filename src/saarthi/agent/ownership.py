"""Decides who an item is for, from the words the model quoted from the message.

The model may be wrong, and a wrong owner pays for someone else's item. So the quoted words must
really say it. If they do not, the item stays undecided and Saarthi asks.
"""

import re
from typing import Any

from saarthi.agent.quotes import find_quotes, read_text
from saarthi.db.models import Cook, Member, Ownership
from saarthi.domain.inventory import plain_words


def _phrases(text: str) -> tuple[str, ...]:
    return tuple(plain_words(phrase) for phrase in text.split(","))


# Words and phrases in the supported languages, also in English letters. If one is missing here,
# Saarthi asks. Polite requests such as "get me" and "mujhe" do not say who an item is for.
_FOR_SENDER = _phrases(
    "for me, mine, my, myself, mere liye, mera, meri, apne liye, apna, apni, khud ke liye, "
    "मेरे लिए, मेरे लिये, मेरा, मेरी, अपने लिए, अपने लिये, अपना, अपनी, खुद के लिए, "
    "majhyasathi, majha, majhe, majhi, माझ्यासाठी, माझा, माझे, माझी, स्वतःसाठी, "
    "amar jonno, আমার জন্য, আমার, নিজের জন্য, "
    "enakku, enakkaga, ennoda, எனக்கு, எனக்காக, என்னுடைய, என்னோட, "
    "naaku, naku, naakosam, నాకు, నాకోసం, నా కోసం, నాది, "
    "mara mate, maru, મારા માટે, મારું, મારી, "
    "nanage, nanagagi, nanna, ನನಗೆ, ನನಗಾಗಿ, ನನ್ನ, "
    "enikku, enikk, ente, എനിക്ക്, എനിക്കു, എനിക്കായി, എന്റെ, "
    "mere layi, ਮੇਰੇ ਲਈ, ਮੇਰਾ, ਮੇਰੀ, ਆਪਣੇ ਲਈ, mo pain, ମୋ ପାଇଁ, ମୋର"
)
_FOR_EVERYONE = _phrases(
    "common, shared, for everyone, for everybody, for all, for us, for us all, for home, "
    "for flat, for the flat, for our flat, for the whole flat, for the entire flat, "
    "for house, for the house, for our house, for the whole house, for the household, "
    "sabke liye, sab ke liye, sabhi ke liye, sab logon ke liye, sabka hai, ghar ke liye, "
    "flat ke liye, सबके लिए, सबके लिये, सब के लिए, सभी के लिए, सब लोगों के लिए, सबका है, "
    "घर के लिए, घर के लिये, फ्लैट के लिए, कॉमन, "
    "saglyansathi, sarvansathi, gharasathi, सगळ्यांसाठी, सर्वांसाठी, घरासाठी, घरच्यासाठी, "
    "sobar jonno, shobar jonno, barir jonno, সবার জন্য, সকলের জন্য, বাড়ির জন্য, বাসার জন্য, কমন, "
    "ellarukkum, ellorukkum, veettukku, எல்லாருக்கும், எல்லோருக்கும், அனைவருக்கும், வீட்டுக்கு, "
    "வீட்டிற்கு, காமன், "
    "andariki, andari kosam, intiki, అందరికీ, అందరికి, అందరి కోసం, ఇంటికి, ఇంటి కోసం, కామన్, "
    "badha mate, ghar mate, બધા માટે, બધાં માટે, બધાના માટે, ઘર માટે, કોમન, "
    "ellarigu, ellarigoo, manege, ಎಲ್ಲರಿಗೂ, ಎಲ್ಲರಿಗು, ಎಲ್ಲರಿಗಾಗಿ, ಮನೆಗೆ, ಕಾಮನ್, "
    "ellavarkkum, veettilekku, എല്ലാവർക്കും, വീട്ടിലേക്ക്, വീട്ടിലേക്കു, കോമൺ, "
    "sareyan layi, ghar layi, ਸਾਰਿਆਂ ਲਈ, ਸਭ ਲਈ, ਘਰ ਲਈ, ਕਾਮਨ, "
    "samastanka pain, ghara pain, ସମସ୍ତଙ୍କ ପାଇଁ, ସବୁଙ୍କ ପାଇଁ, ଘର ପାଇଁ, କମନ୍"
)
_NOT = _phrases(
    "not, no, never, except, without, isnt, dont, nahi, nahin, nai, na, naa, mat, "
    "नहीं, नही, ना, न, मत, nako, nahit, नाही, नको, নয়, না, illai, illa, vendam, இல்லை, இல்ல, "
    "அல்ல, வேண்டாம், kaadu, kadu, vaddu, కాదు, లేదు, వద్దు, nathi, નથી, નહીં, નહિ, ના, "
    "alla, beda, ಅಲ್ಲ, ಇಲ್ಲ, ಬೇಡ, venda, അല്ല, ഇല്ല, വേണ്ട, ਨਹੀਂ, ਨਾ, nuhe, ନୁହେଁ, ନାହିଁ, ନା"
)
# A Telegram name can start with one of these, but then the word alone does not name the person.
_NOT_FIRST_NAMES = frozenset(
    "the a an my your our his her their this that for on in at to of and or is it me i we us you "
    "all any one no not new old good big little just only home house flat room mr mrs ms miss dr "
    "sir madam uncle aunty bhai bhaiya didi shri sri md mohd".split()
)


def read_ownership(
    arguments: dict[str, Any], message: str, sender: Member | Cook, flatmates: list[Member]
) -> tuple[Ownership, Member | None]:
    """Return who an item is for: common, one flatmate, or unknown."""
    claim = read_text(arguments.get("ownership"))
    places = find_quotes(arguments.get("owner_words"), message)
    # Without the item's own words, so "honey" is never a person.
    item_words = plain_words(read_text(arguments.get("name")) or "").split()
    quote = plain_words(places[0][1]).split() if places else []
    words = " ".join(word for word in quote if word not in item_words)

    named = find_flatmates(words, flatmates)
    says_sender = _contains(words, _FOR_SENDER)
    says_everyone = _contains(words, _FOR_EVERYONE)
    if (named or says_sender or says_everyone) and any(_is_negated(*place) for place in places):
        return Ownership.UNKNOWN, None

    if claim == Ownership.COMMON and says_everyone:
        return Ownership.COMMON, None
    if claim == Ownership.PERSONAL and not says_everyone:
        person = sender if says_sender else named[0] if named else None
        is_clear = len(named) + says_sender == 1 and isinstance(person, Member)
        if is_clear and _may_mean(arguments.get("owner"), person, sender, flatmates):
            return Ownership.PERSONAL, person

    # The cook asks for the flat, unless the words try to name someone.
    names_someone = named or says_sender or (words and claim == Ownership.PERSONAL)
    if isinstance(sender, Cook) and not names_someone:
        return Ownership.COMMON, None
    return Ownership.UNKNOWN, None


def _contains(words: str, phrases: tuple[str, ...]) -> bool:
    return any(f" {phrase} " in f" {words} " for phrase in phrases)


def _is_negated(before: str, quote: str, after: str) -> bool:
    """Check for a word such as "not" in the quote, or directly before or after it."""
    before, quote, after = (
        plain_words(re.sub(r"n['’]t\b", " not", text)).split() for text in (before, quote, after)
    )
    return _contains(" ".join(before[-1:] + quote + after[:1]), _NOT)


def _may_mean(owner: Any, person: Member, sender: Member | Cook, flatmates: list[Member]) -> bool:
    """Check that the model's own answer does not name someone else."""
    name = plain_words(read_text(owner) or "")
    if person is sender and (name in ("me", "sender", "self") or _contains(name, _FOR_SENDER)):
        return True
    return not name or person in find_flatmates(name, flatmates)


def find_flatmates(words: str, flatmates: list[Member]) -> list[Member]:
    """Return the flatmates named by their first or full name. A surname alone names nobody."""
    names = {flatmate.id: plain_words(flatmate.name) for flatmate in flatmates}
    # Full names are taken out first, so "Aman Singh" does not also name another Aman.
    full_names = set()
    for name in sorted(set(names.values()), key=len, reverse=True):
        if " " in name and _contains(words, (name,)):
            full_names.add(name)
            words = f" {words} ".replace(f" {name} ", " | ").strip()
    first_names = {word for word in words.split() if len(word) > 1} - _NOT_FIRST_NAMES
    return [
        flatmate
        for flatmate in flatmates
        if names[flatmate.id] in full_names or names[flatmate.id].split(" ")[0] in first_names
    ]
