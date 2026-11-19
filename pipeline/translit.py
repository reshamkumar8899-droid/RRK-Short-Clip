"""Approximate Devanagari / Urdu-Arabic -> Roman transliteration.

Whisper writes Hindi and Urdu in their own scripts even when the speaker is
speaking Hinglish. Captions default to Roman letters ("Bhai stream ka schedule
kya hai"), so this module converts those scripts letter by letter. It is
deliberately small, dependency-free and idempotent: Latin text passes through
untouched, so applying it twice changes nothing.
"""

from __future__ import annotations

import re
import unicodedata

_DEV_VOWELS = {
    "अ": "a", "आ": "aa", "इ": "i", "ई": "i", "उ": "u", "ऊ": "u", "ऋ": "ri",
    "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au", "ऑ": "o", "ऎ": "e", "ऒ": "o",
}

_DEV_MATRAS = {
    "\u093e": "a", "\u093f": "i", "\u0940": "i", "\u0941": "u", "\u0942": "u",
    "\u0943": "ri", "\u0947": "e", "\u0948": "ai", "\u094b": "o", "\u094c": "au",
    "\u0945": "e", "\u0949": "o", "\u094a": "o", "\u0946": "e",
}

_DEV_CONS = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "ng",
    "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "ny",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n",
    "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m",
    "य": "y", "र": "r", "ल": "l", "व": "v", "श": "sh", "ष": "sh",
    "स": "s", "ह": "h", "ळ": "l",
    "क़": "q", "ख़": "kh", "ग़": "gh", "ज़": "z", "ड़": "r", "ढ़": "rh",
    "फ़": "f", "य़": "y", "ऱ": "r", "ऩ": "n", "ऴ": "zh",
}

_DEV_MARKS = {"ं": "n", "ँ": "n", "ः": "h"}
_DEV_PUNCT = {"।": ".", "॥": ".", "॰": "."}
_DEV_DIGITS = "०१२३४५६७८९"

# Word-final/common Urdu words that letter-by-letter transliteration gets wrong.
_URDU_WORDS = {
    "ہے": "hai", "ہیں": "hain", "کیا": "kya", "نہیں": "nahi", "میں": "main",
    "اور": "aur", "یہ": "ye", "وہ": "wo", "کہ": "ke", "سے": "se", "کا": "ka",
    "کی": "ki", "کو": "ko", "پر": "par", "بھی": "bhi", "تو": "to", "ہو": "ho",
    "کر": "kar", "کیوں": "kyun", "کیسے": "kaise", "کیسا": "kaisa", "بہت": "bahut",
    "اب": "ab", "نے": "ne", "تھا": "tha", "تھی": "thi", "تھے": "the",
}

_AR_LETTERS = {
    "ا": "a", "آ": "aa", "ب": "b", "پ": "p", "ت": "t", "ٹ": "t", "ث": "s",
    "ج": "j", "چ": "ch", "ح": "h", "خ": "kh", "د": "d", "ڈ": "d", "ذ": "z",
    "ر": "r", "ڑ": "r", "ز": "z", "ژ": "zh", "س": "s", "ش": "sh", "ص": "s",
    "ض": "z", "ط": "t", "ظ": "z", "ع": "a", "غ": "gh", "ف": "f", "ق": "q",
    "ک": "k", "گ": "g", "ل": "l", "م": "m", "ن": "n", "ں": "n", "و": "o",
    "ہ": "h", "ھ": "h", "ء": "", "ی": "i", "ے": "e", "ئ": "y", "ؤ": "o",
    "ۃ": "h", "ۂ": "h", "ۓ": "e",
}

_AR_MARKS = {
    "\u064e": "a", "\u0650": "i", "\u064f": "u", "\u0652": "", "\u0651": "",
    "\u0670": "a", "\u064b": "an", "\u064d": "in", "\u064c": "un",
}


def has_devanagari(text: str) -> bool:
    return any("\u0900" <= ch <= "\u097f" for ch in str(text or ""))


def has_arabic(text: str) -> bool:
    for ch in str(text or ""):
        code = ord(ch)
        if (
            0x0600 <= code <= 0x06FF
            or 0x0750 <= code <= 0x077F
            or 0x08A0 <= code <= 0x08FF
            or 0xFB50 <= code <= 0xFDFF
            or 0xFE70 <= code <= 0xFEFF
        ):
            return True
    return False


def script_of(text: str) -> str:
    """The script a caption font has to cover: devanagari, arabic or latin."""
    if has_devanagari(text):
        return "devanagari"
    if has_arabic(text):
        return "arabic"
    return "latin"


def _devanagari_to_roman(text: str) -> str:
    # ज्ञ is the one consonant cluster the letter table cannot infer.
    text = unicodedata.normalize("NFC", text).replace("ज्ञ", "ग्य")
    out: list[str] = []
    pending_vowel = False
    # Was the pending consonant preceded by a matra? Hindi drops that final
    # schwa ("बात" -> baat, not baata) while "कम" -> kam keeps its vowel.
    pending_after_matra = False
    prev_was_matra = False
    for index, ch in enumerate(text):
        if ch in _DEV_CONS:
            if pending_vowel:
                out.append("a")
            pending_after_matra = prev_was_matra
            out.append(_DEV_CONS[ch])
            pending_vowel = True
            prev_was_matra = False
        elif ch in _DEV_MATRAS:
            if pending_vowel:
                value = _DEV_MATRAS[ch]
                if ch == "\u093e":
                    # ा is long "aa" inside a word ("बात", "नाम") but short at
                    # the end of one ("क्या", "मेरा"), which is how Hinglish is
                    # normally written.
                    following = text[index + 1] if index + 1 < len(text) else ""
                    long_a = following and (
                        following in _DEV_CONS
                        or following in _DEV_MATRAS
                        or following in _DEV_MARKS
                        or following == "\u094d"
                    )
                    value = "aa" if long_a else "a"
                out.append(value)
            pending_vowel = False
            pending_after_matra = False
            prev_was_matra = True
        elif ch == "\u094d":  # virama: kill the inherent "a"
            pending_vowel = False
            prev_was_matra = False
        elif ch in _DEV_VOWELS:
            if pending_vowel:
                out.append("a")
            pending_vowel = False
            pending_after_matra = False
            prev_was_matra = False
            out.append(_DEV_VOWELS[ch])
        elif ch in _DEV_MARKS:
            if pending_vowel:
                out.append("a")
            pending_vowel = False
            pending_after_matra = False
            prev_was_matra = False
            out.append(_DEV_MARKS[ch])
        else:
            if pending_vowel and not pending_after_matra:
                out.append("a")
            pending_vowel = False
            pending_after_matra = False
            prev_was_matra = False
            if ch in _DEV_PUNCT:
                out.append(_DEV_PUNCT[ch])
            elif ch in _DEV_DIGITS:
                out.append(str(_DEV_DIGITS.index(ch)))
            elif ch in ("\u200c", "\u200d", "\u093c"):
                continue
            else:
                out.append(ch)
    if pending_vowel and not pending_after_matra:
        out.append("a")
    return "".join(out)


def _arabic_letters(text: str) -> str:
    out: list[str] = []
    for index, ch in enumerate(text):
        if ch == "ی":
            # ی is a consonant before another vowel letter ("کیا" -> kya),
            # otherwise the vowel i.
            following = text[index + 1] if index + 1 < len(text) else ""
            out.append("y" if following in "اآو" else "i")
        elif ch in _AR_MARKS:
            out.append(_AR_MARKS[ch])
        elif ch in _AR_LETTERS:
            out.append(_AR_LETTERS[ch])
        elif ch == "\u0640":  # tatweel
            continue
        else:
            out.append(ch)
    return "".join(out)


def _arabic_to_roman(text: str) -> str:
    def word(match: re.Match) -> str:
        raw = match.group(0)
        core = raw.strip(".,!?;:\"'()[]{}،؟")
        prefix = raw[: len(raw) - len(raw.lstrip(".,!?;:\"'()[]{}،؟"))]
        suffix = raw[len(raw.rstrip(".,!?;:\"'()[]{}،؟")) :]
        return prefix + _URDU_WORDS.get(core, _arabic_letters(core)) + suffix

    return re.sub(r"\S+", word, text)


def to_roman(text: str) -> str:
    """Romanise Devanagari or Urdu/Arabic text; anything else is unchanged."""
    text = str(text or "")
    if has_devanagari(text):
        return _devanagari_to_roman(text)
    if has_arabic(text):
        return _arabic_to_roman(text)
    return text


def apply_script(text: str, script: str) -> str:
    """"roman" converts non-Latin scripts; "original" keeps the transcript."""
    if str(script or "").strip().lower() == "original":
        return str(text or "")
    return to_roman(text)
