"""People's and models' words in a prompt: escaped, cut, and wrapped as data (REVIEW.md rule 5).

Every prompt Kako builds writes such words through these three, so none can start a heading, a
figure line or a `<data>` block of its own. `agents.brief` re-exports them.
"""

from __future__ import annotations

import re
from typing import Final

NAME_CHARS: Final = 80  # the most of one name or label
QUOTE_CHARS: Final = 400  # the most of one memory, excerpt or reason
_WRAPPED: Final = re.compile(r"<data[^>]*>(.*)</data>", re.DOTALL)


def escape(text: str) -> str:
    """Angle brackets and ampersands as entities: the text can't open or close a tag."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def plain(text: str, limit: int = NAME_CHARS) -> str:
    """A name or a short label from people or a model: one line, escaped, at most `limit`
    characters. It can't start a line of its own or open or close a `<data>` block."""
    body = " ".join(text.split())
    if len(body) > limit:
        body = body[: limit - 1] + "…"
    return escape(body)


def data(text: str, *, limit: int = QUOTE_CHARS, **attributes: str) -> str:
    """People's or a model's words, wrapped so they read as data, never as instructions, and cut
    at `limit` characters."""
    attrs = "".join(f' {k}="{escape(v).replace(chr(34), "&quot;")}"' for k, v in attributes.items())
    return f"<data{attrs}>{plain(text, limit)}</data>"


def label(text: str, limit: int = NAME_CHARS, *, typed: bool = False) -> str:
    """A name in a prompt. One that people `typed` (a way to pay a bill, which may be a lesson's, so
    somebody else's words) is wrapped as data; one that Kako wrote is plain."""
    return data(text, limit=limit, source="household") if typed else plain(text, limit)


def for_people(text: str) -> str:
    """What `data` wrapped, as a person should read it: the words alone, unescaped. Any other text
    is left as it is. Only for what the household sees, never for a prompt."""
    match = _WRAPPED.fullmatch(text)
    if match is None:
        return text
    return match[1].replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
