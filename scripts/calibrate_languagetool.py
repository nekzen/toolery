"""List the LanguageTool rules that `language_quality` would count on text
known to be correct, one sentence per line (for instance human-written Quebec
French, or a variety of English). Every rule it prints flags a correct
sentence: add it to toolery/data/languagetool_disabled.yaml.

    TOOLERY_LANGUAGETOOL_URL=http://localhost:8081 \
        uv run python scripts/calibrate_languagetool.py fr toolery/data/languagetool_probes/fr.txt [more.txt ...]
"""
from __future__ import annotations

import collections
import sys

from toolery.core.language import grammar_errors


def main() -> None:
    lang, paths = sys.argv[1], sys.argv[2:]
    hits = collections.defaultdict(list)
    for p in paths:
        for line in open(p, encoding="utf-8"):
            if line.strip():
                errs, version = grammar_errors(line.strip(), lang)
                for e in errs:
                    hits[e["rule"]].append(f"{e['text']!r} in {line.strip()[:60]!r}")
    if not hits:
        print("No counted rule fires on these sentences.")
    for rule, where in sorted(hits.items()):
        print(f"{rule}  ({len(where)})")
        for w in where[:3]:
            print(f"    {w}")


if __name__ == "__main__":
    main()
