"""Languages a person can choose, as Sarvam language codes with button labels."""

LANGUAGES: dict[str, str] = {
    "en-IN": "English",
    "hi-IN": "Hindi · हिन्दी",
    "bn-IN": "Bengali · বাংলা",
    "ta-IN": "Tamil · தமிழ்",
    "te-IN": "Telugu · తెలుగు",
    "gu-IN": "Gujarati · ગુજરાતી",
    "kn-IN": "Kannada · ಕನ್ನಡ",
    "ml-IN": "Malayalam · മലയാളം",
    "mr-IN": "Marathi · मराठी",
    "pa-IN": "Punjabi · ਪੰਜਾਬੀ",
    "od-IN": "Odia · ଓଡ଼ିଆ",
}

DEFAULT_MEMBER_LANGUAGE = "en-IN"
DEFAULT_COOK_LANGUAGE = "hi-IN"

# Labels of the two buttons under "is it still needed?": (found it, still needed)
RECENT_ANSWERS: dict[str, tuple[str, str]] = {
    "en-IN": ("Found it", "Still needed"),
    "hi-IN": ("मिल गया", "अब भी चाहिए"),
    "bn-IN": ("পেয়েছি", "এখনও লাগবে"),
    "ta-IN": ("கிடைத்தது", "இன்னும் வேண்டும்"),
    "te-IN": ("దొరికింది", "ఇంకా కావాలి"),
    "gu-IN": ("મળી ગયું", "હજી જોઈએ છે"),
    "kn-IN": ("ಸಿಕ್ಕಿತು", "ಇನ್ನೂ ಬೇಕು"),
    "ml-IN": ("കിട്ടി", "ഇനിയും വേണം"),
    "mr-IN": ("सापडले", "अजून हवे आहे"),
    "pa-IN": ("ਮਿਲ ਗਿਆ", "ਅਜੇ ਵੀ ਚਾਹੀਦਾ ਹੈ"),
    "od-IN": ("ମିଳିଗଲା", "ଏବେ ବି ଦରକାର"),
}
