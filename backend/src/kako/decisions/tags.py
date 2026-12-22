"""The fixed list of decision option tags (V-15, docs/data-model.md `decision_option.tags`).

Code tags a plan's options when one is accepted (`sides.py`); a tag that isn't here is refused, and
a database check holds the same list (`kako.db.enums` reads it from here). Dreaming counts the
options the household chose by tag. A new tag is added here, to the check (a migration) and to the
data model in one change.
"""

from __future__ import annotations

from typing import Final

# The two sides of `preference.debt_vs_flexibility`.
DECISION_TAGS: Final = ("favours_flexibility", "favours_speed")

# What each tag says about an option, in the household's words.
TAG_WORDS: Final[dict[str, str]] = {
    "favours_flexibility": "keeps cash on hand",
    "favours_speed": "pays debt off faster",
}
