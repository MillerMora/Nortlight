# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Translations. The plug-in follows the language GIMP is using.

Each text is looked up in three places, for each language the user prefers:
  1. locale/<language>.po, the plug-in's own translation (plain gettext files, no build step)
  2. GIMP's and GEGL's own catalogs, so shared words read the same as in GIMP
  3. the English text in the source code
"""
import ast
import functools
import gettext
import os
import re

LOCALE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "locale")
GIMP_DOMAINS = ("gimp30", "gimp30-std-plug-ins", "gimp30-libgimp", "gegl-0.4")
# Chinese written with traditional characters must not fall back to simplified ones.
FALLBACK_LANGUAGE = {"pt": "pt_BR", "pt_PT": "pt_BR", "zh": "zh_CN", "zh_SG": "zh_CN"}


def languages(environ=os.environ):
    """Preferred languages, best first. GIMP exports the one set in its preferences as LANGUAGE."""
    for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        if environ.get(name):
            wanted = environ[name].split(":")
            break
    else:
        wanted = system_languages() if environ is os.environ else []
    result = []
    for item in wanted:
        code = re.sub(r"\.[^@]*", "", item).replace("-", "_")     # es_CO.UTF-8 -> es_CO
        if code.split("_")[0].lower() in ("", "c", "posix", "en"):
            break                                                  # English is the source language
        base = code.split("@")[0].split("_")[0]
        chinese_traditional = code.startswith(("zh_TW", "zh_HK", "zh_MO", "zh_Hant"))
        for option in (code, FALLBACK_LANGUAGE.get(code), None if chinese_traditional else base,
                       None if chinese_traditional else FALLBACK_LANGUAGE.get(base)):
            if option and option not in result:
                result.append(option)
    return result


def system_languages():
    """Windows and macOS keep the language in their own settings."""
    try:
        from gi.repository import GLib
        return GLib.get_language_names()
    except Exception:
        return []


def read_po(path):
    """Read a .po file into a dictionary, skipping empty and fuzzy entries."""
    entries, current, field, fuzzy = {}, {}, None, False

    def store():
        if current.get("msgid") and current.get("msgstr") and not fuzzy:
            entries[current["msgid"]] = current["msgstr"]

    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line.startswith("#"):
                if field == "msgstr":
                    store()
                    current, field, fuzzy = {}, None, False
                fuzzy = fuzzy or (line.startswith("#,") and "fuzzy" in line)
                continue
            match = re.match(r'(msgid|msgstr)\s+(".*")$', line)
            if match:
                if match[1] == "msgid" and field == "msgstr":
                    store()
                    current, fuzzy = {}, False
                field = match[1]
                current[field] = ast.literal_eval(match[2])
            elif line.startswith('"') and field:
                current[field] += ast.literal_eval(line)
    store()
    return entries


def _plain(text):
    """Compare texts without mnemonics, ellipsis or message context."""
    return re.sub(r"(\.\.\.|…|:)$", "", text.split("\x04")[-1].replace("_", "")).strip().lower()


@functools.lru_cache(None)
def _own(language):
    path = os.path.join(LOCALE_DIR, language + ".po")
    return read_po(path) if os.path.exists(path) else {}


@functools.lru_cache(None)
def _gimp(language):
    try:
        from gi.repository import Gimp
        folder = Gimp.locale_directory()
        folder = folder if isinstance(folder, str) else folder.get_path()
    except Exception:
        return {}
    words = {}
    for domain in GIMP_DOMAINS:
        try:
            with open(os.path.join(folder, language, "LC_MESSAGES", domain + ".mo"), "rb") as f:
                catalog = gettext.GNUTranslations(f)._catalog
        except (OSError, UnicodeError):
            continue
        for source, text in catalog.items():
            if isinstance(source, str) and text and len(source) < 60:
                words.setdefault(_plain(source), text)
    return words


def _from_gimp(text, language):
    if "_" in text or "%" in text:
        return None                     # their keyboard shortcut or format may not match ours
    found = _gimp(language).get(_plain(text))
    if not found:
        return None
    found = re.sub(r"\s?\(_\w\)", "", found).replace("_", "")       # also "保存(_S)"
    found = re.sub(r"(\.\.\.|…|:|：)$", "", found).strip()
    return found + "..." if text.endswith("...") else found


@functools.lru_cache(None)
def _(text):
    for language in languages():
        found = _own(language).get(text) or _from_gimp(text, language)
        if found:
            return found
    return text
