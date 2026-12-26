"""Переводы интерфейса: исходный язык русский, словари uz и en лежат в core/i18n_data/*.json.

Если перевода нет, показываем русский текст: так экран никогда не ломается.
"""
import json
from functools import lru_cache
from pathlib import Path

from django.utils.functional import lazy
from django.utils.translation import get_language

DIR = Path(__file__).parent / "i18n_data"
LANGS = [("uz", "O‘zbekcha"), ("ru", "Русский"), ("en", "English")]


@lru_cache(maxsize=None)
def _load(lang):
    f = DIR / f"{lang}.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def t(text):
    lang = (get_language() or "ru")[:2]
    if lang == "ru" or not text:
        return text
    return _load(lang).get(str(text), text)


t_lazy = lazy(t, str)
