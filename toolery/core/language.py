"""Deterministic language checks on a response: is it in the asked language,
in the user's own words, and free of plain grammar errors?

Nothing here is a style guide. Each measure compares the response with the
prompt it answers or with itself, never with a norm:

- foreign script: letters of a script the language does not use (Chinese
  characters in a French answer). Greek letters are allowed (math).
- foreign sentences: sentences in another language than the one asked.
- mirroring: the user wrote "jeton", the response only says "token" (or the
  user wrote "embeddings" and the response only says "plongements"). The
  user's word wins, whichever language it comes from.
- consistency: the response alternates two terms for one concept outside a
  gloss in parentheses ("le jeton ... le token ...").
- grammar: LanguageTool's agreement, conjugation, syntax and sound-alike
  rules only (no spelling, style, register, typography or punctuation),
  minus the rules that fire on correct Quebec or other varieties
  (`toolery/data/languagetool_disabled.yaml`, see `scripts/calibrate_languagetool.py`).
"""
from __future__ import annotations

import json
import os
import re
import unicodedata
import urllib.parse
import urllib.request
from functools import cache, lru_cache
from pathlib import Path

# -- text preparation --------------------------------------------------------

_FENCE = re.compile(r"```.*?(?:```|\Z)", re.S)
_INLINE = re.compile(r"`[^`\n]*`")
_URL = re.compile(r"https?://\S+")
_MATH = re.compile(r"\$\$.*?\$\$|\$[^$\n]+\$|\\\(.*?\\\)|\\\[.*?\\\]", re.S)


def prose(text: str) -> str:
    """The response without code, inline code, URLs and math."""
    for rx in (_FENCE, _INLINE, _MATH, _URL):
        text = rx.sub(" ", text)
    return text


def plain(text: str) -> str:
    """Prose with markdown markup taken off (headings, bullets, emphasis,
    table bars), so a grammar checker reads sentences."""
    text = prose(text)
    text = re.sub(r"(?m)^\s{0,3}#{1,6}\s*", "", text)
    text = re.sub(r"(?m)^\s*(?:[-*+]|\d+[.)])\s+", "", text)
    text = re.sub(r"(?m)^\s*\|.*\|\s*$", " ", text)           # tables
    text = re.sub(r"(?m)^\s*>\s?", "", text)
    text = text.replace("**", "").replace("__", "")
    text = re.sub(r"(?<!\w)[*_](\S[^*_\n]*\S|\S)[*_](?!\w)", r"\1", text)
    return text


def _unglossed(text: str) -> str:
    """Prose without parentheses and quotes: a gloss there is not a switch."""
    text = re.sub(r"\([^()]*\)", " ", prose(text))
    return re.sub(r"«[^»]*»|\"[^\"\n]*\"|“[^”]*”", " ", text)


def words(text: str) -> list[str]:
    return re.findall(r"[^\W\d_]+(?:['’-][^\W\d_]+)*", text.lower())


# -- script ----------------------------------------------------------------

_FOREIGN_SCRIPTS = ("CJK", "HIRAGANA", "KATAKANA", "HANGUL", "CYRILLIC", "ARABIC", "HEBREW",
                    "THAI", "DEVANAGARI", "BENGALI", "TAMIL", "ARMENIAN", "GEORGIAN", "ETHIOPIC")


def foreign_script(text: str) -> list[str]:
    """Letters from scripts English and French do not use."""
    out = []
    for c in prose(text):
        if c.isalpha() and ord(c) > 0x24F:
            name = unicodedata.name(c, "")
            if name.startswith(_FOREIGN_SCRIPTS) or "IDEOGRAPH" in name:
                out.append(c)
    return out


# -- sentence language -------------------------------------------------------

_STOP = {
    "en": set("""the a an and or but of to in on at for with from by is are was were be been being
        it its this that these those there their they them he she we you your our i not no do does
        did have has had will would can could should which who what when where how than then as
        if so also into about because while""".split()),
    "fr": set("""le la les l un une des du de d et ou mais est sont était étaient être été ce cet
        cette ces il elle ils elles on nous vous je tu ne pas plus que qui quoi dont où quand comme
        si dans sur pour par avec sans aux au leur leurs son sa ses mon ma mes ton ta tes notre
        votre y en se s c qu n j m t aussi donc car parce lorsque alors très peut fait""".split()),
}


def sentence_language(sentence: str) -> str | None:
    """'en' or 'fr' when the function words leave no doubt, else None.
    Content words are ignored: a French sentence full of English terms is
    still French."""
    ws = [w.replace("’", "'") for w in words(sentence)]
    toks = []
    for w in ws:
        toks.extend(p for p in re.split(r"'", w) if p)
    if len(ws) < 6:
        return None
    score = {lang: sum(1 for t in toks if t in stop) for lang, stop in _STOP.items()}
    best = max(score, key=score.get)
    other = min(score, key=score.get)
    if score[best] >= 3 and score[best] >= 2 * score[other] + 1:
        return best
    return None


def sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?…])\s+|\n+", plain(text))
    return [p.strip() for p in parts if p.strip()]


def foreign_sentences(text: str, language: str) -> list[str]:
    return [s for s in sentences(text) if (lang := sentence_language(s)) and lang != language]


# -- terms -------------------------------------------------------------------

# One concept per row: (name, English forms, French forms). Not a list of
# right and wrong words: the user's own choice decides which side is right.
# Only terms with one meaning in a technical answer: "lot", "clé", "poids",
# "perte", "consigne" or "raisonnement" have everyday senses too, so batch,
# key, weights, loss, prompt and reasoning are left out.
TERMS: list[tuple[str, list[str], list[str]]] = [
    ("token", ["token", "tokens"], ["jeton", "jetons"]),
    ("tokenizer", ["tokenizer", "tokenizers"], ["segmenteur", "segmenteurs", "tokeniseur", "tokeniseurs",
                                                "tokéniseur", "tokéniseurs"]),
    ("embedding", ["embedding", "embeddings"], ["plongement", "plongements", "plongement lexical",
                                                "plongements lexicaux", "représentation vectorielle",
                                                "représentations vectorielles"]),
    ("fine-tuning", ["fine-tuning", "fine-tune", "fine-tuned", "finetuning", "fine tuning"],
     ["ajustement fin", "réglage fin", "affinage", "affiner", "affiné", "affinée", "affinés"]),
    ("dataset", ["dataset", "datasets", "data set", "data sets"],
     ["jeu de données", "jeux de données", "ensemble de données", "ensembles de données"]),
    ("training", ["training", "pretraining", "pre-training"],
     ["entraînement", "entrainement", "préentraînement", "pré-entraînement", "préentrainement"]),
    ("layer", ["layer", "layers"], ["couche", "couches"]),
    ("learning rate", ["learning rate", "learning rates"], ["taux d'apprentissage", "pas d'apprentissage"]),
    ("overfitting", ["overfitting", "overfit", "overfits"], ["surapprentissage", "surajustement"]),
    ("benchmark", ["benchmark", "benchmarks"], ["banc d'essai", "bancs d'essai", "banc de test",
                                                "bancs de test"]),
    ("checkpoint", ["checkpoint", "checkpoints"], ["point de contrôle", "points de contrôle",
                                                   "point de sauvegarde", "points de sauvegarde"]),
    ("mixture of experts", ["mixture of experts", "mixture-of-experts"], ["mélange d'experts"]),
    ("quantization", ["quantization", "quantized", "quantize"], ["quantification", "quantifié", "quantifiée",
                                                                 "quantifiés", "quantifiées", "quantifier"]),
    ("context window", ["context window", "context windows"], ["fenêtre de contexte", "fenêtres de contexte"]),
    ("gradient descent", ["gradient descent"], ["descente de gradient"]),
    ("backpropagation", ["backpropagation", "backprop", "back-propagation"],
     ["rétropropagation", "rétro-propagation"]),
    ("sampling", ["sampling"], ["échantillonnage"]),
    ("chain of thought", ["chain of thought", "chain-of-thought"], ["chaîne de pensée", "chaîne de raisonnement",
                                                                    "chaînes de pensée"]),
    ("router", ["router", "routers"], ["routeur", "routeurs"]),
]


@cache
def _term_rx(forms: tuple[str, ...]) -> re.Pattern:
    alts = sorted((re.escape(f).replace("'", "['’]").replace(r"\ ", r"\s+") for f in forms), key=len, reverse=True)
    return re.compile(r"(?<![\w-])(?:" + "|".join(alts) + r")(?![\w-])", re.I)


def _sides(text: str, en: list[str], fr: list[str]) -> set[str]:
    return {side for side, forms in (("en", en), ("fr", fr)) if _term_rx(tuple(forms)).search(text)}


def mirror_misses(prompt: str, response: str) -> list[str]:
    """Concepts the user named on one side only, that the response names
    only on the other ("jetons" asked, "tokens" answered)."""
    asked, said = prose(prompt), prose(response)
    out = []
    for name, en, fr in TERMS:
        mine = _sides(asked, en, fr)
        if len(mine) != 1:
            continue
        theirs = _sides(said, en, fr)
        if theirs and not (mine & theirs):
            out.append(name)
    return out


def inconsistent_terms(response: str) -> list[str]:
    """Concepts the response names on both sides outside a gloss."""
    text = _unglossed(response)
    return [name for name, en, fr in TERMS if len(_sides(text, en, fr)) == 2]


# -- grammar (LanguageTool) --------------------------------------------------

LT_CATEGORIES = {
    "fr": {"CAT_GRAMMAIRE", "CAT_HOMONYMES_PARONYMES", "TYPOS"},
    "en": {"GRAMMAR", "CONFUSED_WORDS", "TYPOS"},
}
_SPELLING = re.compile(r"SPELLING|MORFOLOGIK|HUNSPELL", re.I)
LT_LANGUAGE = {"fr": "fr-CA", "en": "en-US"}
_DISABLED_FILE = Path(__file__).resolve().parents[1] / "data" / "languagetool_disabled.yaml"


def _disabled_entries() -> dict[str, list]:
    import yaml
    if not _DISABLED_FILE.exists():
        return {}
    data = yaml.safe_load(_DISABLED_FILE.read_text()) or {}
    return {lang: [r if isinstance(r, dict) else {"id": r} for r in rules or []] for lang, rules in data.items()}


def disabled_rules() -> dict[str, set[str]]:
    """Rules switched off whole: entries without a `text` pattern."""
    return {lang: {r["id"] for r in rules if "text" not in r} for lang, rules in _disabled_entries().items()}


def tolerated_forms() -> dict[str, list[tuple[str, re.Pattern, re.Pattern | None]]]:
    """Forms a rule flags that are correct in a variety: (rule, `text`
    regex on the flagged words, optional `before` regex on the text just
    before them). The rule still counts everywhere else ("tu va")."""
    return {lang: [(r["id"], re.compile(r["text"]), re.compile(r["before"]) if r.get("before") else None)
                   for r in rules if "text" in r]
            for lang, rules in _disabled_entries().items()}


def languagetool_url() -> str:
    return os.environ.get("TOOLERY_LANGUAGETOOL_URL", "").rstrip("/")


@lru_cache(maxsize=4096)
def _lt_raw(url: str, text: str, lang: str) -> str:
    data = urllib.parse.urlencode({"text": text, "language": lang}).encode()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(urllib.request.Request(url + "/v2/check", data=data), timeout=60) as r:
        return r.read().decode()


def grammar_errors(text: str, language: str) -> tuple[list[dict], str]:
    """The grammar matches that count, and the LanguageTool version. Raises
    RuntimeError when no server is configured or it does not answer."""
    url = languagetool_url()
    if not url:
        raise RuntimeError("TOOLERY_LANGUAGETOOL_URL is not set")
    body = plain(text)
    try:
        r = json.loads(_lt_raw(url, body, LT_LANGUAGE[language]))
    except Exception as e:   # noqa: BLE001 - any failure means "not checked"
        raise RuntimeError(f"LanguageTool at {url} did not answer: {e}") from e
    keep, off = LT_CATEGORIES[language], disabled_rules().get(language, set())
    tolerated = tolerated_forms().get(language, [])
    matches = r.get("matches", [])
    out = []
    for m in matches:
        rule = m.get("rule", {})
        rid, cat = rule.get("id", ""), rule.get("category", {}).get("id", "")
        if cat not in keep or _SPELLING.search(rid) or rid in off:
            continue
        a, b = m["offset"], m["offset"] + m["length"]
        flagged, before = body[a:b], body[max(0, a - 40):a]
        if any(t_id == rid and t_rx.search(flagged) and (b_rx is None or b_rx.search(before))
               for t_id, t_rx, b_rx in tolerated):
            continue
        out.append({"rule": rid, "text": flagged, "message": m.get("message", "")})
    return out, str(r.get("software", {}).get("version", "?"))
