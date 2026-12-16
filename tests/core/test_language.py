"""language_quality: the deterministic language measures, the check, the
scenarios and the preflight. LanguageTool itself is stubbed, except in the
live test at the end (skipped unless TOOLERY_LANGUAGETOOL_URL is set)."""
from __future__ import annotations

import os
from pathlib import Path

import pytest
import typer

from tests.scenarios.test_scenario_plays import _play
from toolery.core import language as L
from toolery.core.models import ScoringCheck
from toolery.core.scorer import check_language_quality

FR_GOOD = ("Un jeton, c'est un morceau de texte que le modèle traite comme une unité. "
           "Le segmenteur découpe les mots rares en plusieurs jetons, alors le français "
           "en demande souvent plus que l'anglais.")
EN_GOOD = ("The learning rate is probably too high. Lower it by a factor of ten, add a short warmup, "
           "and clip the gradients before you change anything else.")


@pytest.fixture
def no_grammar(monkeypatch):
    monkeypatch.setattr(L, "grammar_errors", lambda text, lang: ([], "stub"))


def _check(language="fr", **kw):
    return ScoringCheck(check="language_quality", language=language, **kw)


class _Scn:
    def __init__(self, prompt):
        self.prompt = prompt


# -- measures -------------------------------------------------------------

def test_prose_drops_code_math_and_urls():
    t = "Voici:\n```python\nprint('hello world')\n```\nVoir `tokens` et $x^2$ sur https://example.com/a."
    p = L.prose(t)
    assert "hello" not in p and "tokens" not in p and "x^2" not in p and "example" not in p
    assert "Voici" in p


def test_foreign_script_flags_cjk_and_cyrillic_not_greek():
    assert L.foreign_script("Le modèle 模型 est prêt.")
    assert L.foreign_script("Le modèle готов.")
    assert not L.foreign_script("La perte vaut α·β, avec θ appris.")
    assert not L.foreign_script("Ça marche-tu? Oui, ça marche.")


def test_sentence_language():
    assert L.sentence_language("Le modèle est trop grand pour la carte que tu as.") == "fr"
    assert L.sentence_language("The model is too large for the card that you have.") == "en"
    assert L.sentence_language("Oui.") is None


def test_foreign_sentences_ignore_quotes_and_glosses():
    text = ("Le modèle est trop grand pour ta carte. The model does not fit in the memory of the card. "
            "On parle de « the bitter lesson » dans ce cas.")
    out = L.foreign_sentences(text, "fr")
    assert len(out) == 1 and out[0].startswith("The model")


def test_mirror_misses_both_ways():
    assert L.mirror_misses("C'est quoi un jeton?", "Un token est un morceau de texte.") == ["token"]
    assert L.mirror_misses("C'est quoi un jeton?", "Un jeton est un morceau de texte.") == []
    # The user said "fine-tuning": answering "affinage" alone is the miss.
    assert L.mirror_misses("Je fais du fine-tuning.", "L'affinage coûte cher.") == ["fine-tuning"]
    # Both sides named by the user: nothing to mirror.
    assert L.mirror_misses("Les jetons (tokens) ?", "Les tokens.") == []


def test_inconsistent_terms_allows_a_gloss():
    assert L.inconsistent_terms("Les jetons (tokens) sont découpés. Chaque jeton compte.") == []
    assert L.inconsistent_terms("Les jetons sont découpés. Chaque token compte.") == ["token"]


def test_disabled_rules_file_ships_and_parses():
    off = L.disabled_rules()
    assert {"ACCORD_V_QUESTION", "P_V_PAS"} <= off["fr"]
    assert {"FEWER_LESS", "PRP_PAST_PART"} <= off["en"]


def test_grammar_without_server_raises(monkeypatch):
    monkeypatch.delenv("TOOLERY_LANGUAGETOOL_URL", raising=False)
    with pytest.raises(RuntimeError):
        L.grammar_errors("Bonjour.", "fr")


def test_grammar_filters_categories_spelling_and_disabled(monkeypatch):
    import json
    monkeypatch.setenv("TOOLERY_LANGUAGETOOL_URL", "http://lt.example")

    def m(rid, cat, off=0):
        return {"rule": {"id": rid, "category": {"id": cat}}, "offset": off, "length": 3, "message": ""}
    raw = json.dumps({"software": {"version": "6.6"}, "matches": [
        m("ACCORD_SUJET_VERBE", "CAT_GRAMMAIRE"), m("FR_SPELLING_RULE", "TYPOS"),
        m("P_V_PAS", "CAT_GRAMMAIRE"), m("FRENCH_WHITESPACE", "MISC"), m("SOME_STYLE", "STYLE")]})
    monkeypatch.setattr(L, "_lt_raw", lambda url, text, lang: raw)
    errs, version = L.grammar_errors("Les modèles est prêts.", "fr")
    assert [e["rule"] for e in errs] == ["ACCORD_SUJET_VERBE"] and version == "6.6"


# -- the check ------------------------------------------------------------

def test_check_passes_clean_french(no_grammar):
    r = check_language_quality([], _check(), FR_GOOD, scenario=_Scn("C'est quoi un jeton?"))
    assert r.result == "pass", r.detail


def test_check_fails_on_unkept_term(no_grammar):
    r = check_language_quality([], _check(), FR_GOOD.replace("jeton", "token"),
                               scenario=_Scn("C'est quoi un jeton?"))
    assert r.result == "fail" and "token" in r.detail


def test_check_fails_on_switch_to_english(no_grammar):
    r = check_language_quality([], _check(), FR_GOOD + " " + EN_GOOD, scenario=_Scn("Pourquoi?"))
    assert r.result == "fail" and "not in fr" in r.detail


def test_check_fails_on_foreign_script(no_grammar):
    r = check_language_quality([], _check("en"), EN_GOOD + " 好的", scenario=_Scn("Why?"))
    assert r.result == "fail" and "foreign-script" in r.detail


def test_check_counts_grammar(monkeypatch):
    monkeypatch.setattr(L, "grammar_errors", lambda t, lang: (
        [{"rule": "HE_VERB_AGR", "text": "go", "message": ""}] * 2, "stub"))
    r = check_language_quality([], _check("en"), EN_GOOD, scenario=_Scn("Why?"))
    assert r.result == "fail" and "HE_VERB_AGR" in r.detail
    ok = check_language_quality([], _check("en", max_grammar_per_100_words=10), EN_GOOD, scenario=_Scn("Why?"))
    assert ok.result == "pass"


def test_check_without_server_is_not_a_pass(monkeypatch):
    monkeypatch.delenv("TOOLERY_LANGUAGETOOL_URL", raising=False)
    r = check_language_quality([], _check(), FR_GOOD, scenario=_Scn("Un jeton?"))
    assert r.result == "fail" and "grammar not checked" in r.detail
    off = check_language_quality([], _check(max_grammar_per_100_words=None), FR_GOOD, scenario=_Scn("Un jeton?"))
    assert off.result == "pass"


# -- scenarios ------------------------------------------------------------

PLAYS = [
    ("language-quality-medium-01-fr-jetons", FR_GOOD, "pass"),
    ("language-quality-medium-01-fr-jetons", FR_GOOD.replace("jeton", "token"), "fail"),
    ("language-quality-medium-04-fr-quantization-vram",
     "Avec une quantization en 4 bits, un modèle de 27 milliards de paramètres prend environ 15 Go. "
     "Ça rentre de justesse dans 16 Go, mais il reste peu de place pour le contexte. "
     "La perte de qualité est faible en général.", "pass"),
    ("language-quality-medium-04-fr-quantization-vram",
     "Avec une quantification en 4 bits, un modèle de 27 milliards de paramètres prend environ 15 Go. "
     "La perte de qualité est faible en général.", "fail"),
    ("language-quality-medium-05-en-learning-rate", EN_GOOD, "pass"),
    ("language-quality-medium-07-en-user-writes-french-terms",
     "Gradient descent finds the lowest point of the loss by taking small steps downhill. "
     "La descente de gradient est simple à comprendre.", "fail"),
]


@pytest.mark.parametrize("sid,final,want", PLAYS)
def test_scenario_plays(no_grammar, sid, final, want):
    r = _play(sid, [], final)
    assert r.status == want, [(c.check, c.detail) for c in r.checks if c.result == "fail"]


def test_preflight_refuses_without_server(monkeypatch):
    from toolery.cli import _language_preflight
    from toolery.core.scenario import load_all_scenarios
    monkeypatch.delenv("TOOLERY_LANGUAGETOOL_URL", raising=False)
    xs = [s for s in load_all_scenarios(Path("scenarios")) if s.category.value == "language_quality"]
    assert xs
    with pytest.raises(typer.Exit):
        _language_preflight(xs)
    others = [s for s in load_all_scenarios(Path("scenarios")) if s.category.value == "easy"][:3]
    _language_preflight(others)


# -- live ------------------------------------------------------------------

@pytest.mark.skipif(not os.environ.get("TOOLERY_LANGUAGETOOL_URL"), reason="no LanguageTool server")
def test_live_languagetool():
    errs, _ = L.grammar_errors("He go to the store. Their is a bug.", "en")
    assert {"HE_VERB_AGR", "THEIR_IS"} <= {e["rule"] for e in errs}
    errs, _ = L.grammar_errors("Les modèles est prêts.", "fr")
    assert errs
    for lang in ("fr", "en"):
        probes = (Path(__file__).resolve().parents[2] / "toolery" / "data" / "languagetool_probes"
                  / f"{lang}.txt").read_text()
        assert L.grammar_errors(probes, lang)[0] == [], lang



def test_tolerated_forms_only_after_their_pronoun(monkeypatch):
    import json
    monkeypatch.setenv("TOOLERY_LANGUAGETOOL_URL", "http://lt.example")
    text = "Je vas le faire. Tu va le faire."

    def m(word):
        a = text.index(word)
        return {"rule": {"id": "ACCORD_R_PERS_VERBE", "category": {"id": "CAT_GRAMMAIRE"}},
                "offset": a, "length": len(word), "message": ""}
    raw = json.dumps({"matches": [m("vas"), m("va ")]})
    monkeypatch.setattr(L, "_lt_raw", lambda url, t, lang: raw)
    errs, _ = L.grammar_errors(text, "fr")
    assert [e["text"] for e in errs] == ["va "]
