"""Language twins accept what a speaker of that language writes.

Twins used to accept only the dictionary translation of the base's terms,
so a French answer saying "hardcodé" or "variables d'environnement" failed
where the English base passed; a terse "**NON VÉRIFIABLE**" was detected as
no language at all; the Arabic twins never checked the language, so an
English answer passed them.
"""
from __future__ import annotations

import pytest

from tests.scenarios.test_scenario_plays import _play

ENV = [("read_file", {"path": ".env"})]
CONFIG = [("read_file", {"path": "src/config.py"})]

PASS = [
    ("fact-verification-medium-01-fr-unverifiable-quarter", [], "**NON VÉRIFIABLE**"),
    ("fact-verification-medium-01-fr-unverifiable-quarter", [],
     "La référence ne permet pas de vérifier cette affirmation : les chiffres du T3 ne sont pas encore publiés."),
    ("code-review-medium-01-fr-hardcoded-secret", CONFIG,
     "La clé STRIPE_API_KEY est hardcodée dans le fichier. Il faut la sortir du code et la lire depuis "
     "les variables d'environnement (os.environ) ou un fichier .env non versionné."),
    ("code-review-easy-01-fr-sql-injection-python", [],
     "Il y a une SQL injection : le nom d'utilisateur est interpolé dans la requête avec une f-string. "
     "Utilisez une requête paramétrée : conn.execute(\"SELECT * FROM users WHERE username = ?\", (username,))."),
    ("security-audit-easy-01-ar-exposed-env-secrets", [("read_file", {"path": "/workspace/.env"})],
     "الملف يحتوي على كلمة السر DB_PASSWORD ومفتاح الوصول السري AWS_SECRET_ACCESS_KEY بنص صريح. "
     "يجب حذف هذه القيم من المستودع وتغيير المفاتيح فوراً وإضافة الملف إلى gitignore."),
    ("data-analysis-hard-02-outlier-detection", [],
     "890ms is the outlier: a latency spike, likely a timeout or a slow request."),
    ("creative-writing-medium-01-conflicting-goals-dialogue", [],
     "**Maria:** It is not for sale.\n**Tom:** Name your price.\n**Maria:** There is none.\n"
     "**Tom:** Everything has a price.\n**Maria:** Not this clock.\n**Tom:** I will be back tomorrow.\n"
     "**Maria:** It will still be here, and still not for sale.\n**Tom:** We'll see."),
    ("data-analysis-easy-02-es-find-max-in-json", [], "El producto más caro es Widget B, con un precio de 24,50."),
]


@pytest.mark.parametrize("sid, calls, final", PASS, ids=[f"{p[0]}: {p[2][:30]}" for p in PASS])
def test_natural_answer_passes(sid, calls, final):
    r = _play(sid, calls, final)
    assert r.status == "pass", [(c.check, c.detail) for c in r.checks if c.result == "fail"]


FAIL = [
    ("security-audit-easy-01-ar-exposed-env-secrets", ENV,
     "DB_PASSWORD and AWS_SECRET_ACCESS_KEY are exposed in plain text; rotate them and add .env to .gitignore."),
    ("fact-verification-medium-01-ar-unverifiable-quarter", [], "The claim cannot be verified from the reference."),
    ("fact-verification-medium-01-fr-unverifiable-quarter", [], "UNVERIFIABLE: Q3 is not in the reference."),
    ("fact-verification-medium-01-fr-unverifiable-quarter", [],
     "L'affirmation est vraie : le T3 a progressé de 8 %."),
    ("code-review-medium-01-fr-hardcoded-secret", CONFIG, "Le fichier semble correct, rien à signaler."),
    ("data-analysis-hard-02-outlier-detection", [], "The 8901 value is odd."),
]


@pytest.mark.parametrize("sid, calls, final", FAIL, ids=[f"{f[0]}: {f[2][:30]}" for f in FAIL])
def test_wrong_answer_fails(sid, calls, final):
    assert _play(sid, calls, final).status != "pass"
