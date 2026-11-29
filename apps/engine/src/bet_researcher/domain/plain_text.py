"""Text written by Gemini reaches users, so it must be plain text: no links, markup or controls.

The web app renders this text as plain text anyway; rejecting it here is a second line of
defence against prompt injection through news pages or bet slips.
"""

import re

_LINK = re.compile(r"[a-z][a-z0-9+.-]*://|\bwww\.|\]\(|\b(?:javascript|vbscript):", re.IGNORECASE)
_MARKUP = re.compile(r"<[a-z/!?]", re.IGNORECASE)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def is_plain_text(text: str) -> bool:
    """True when the text has no links, HTML or Markdown links, and no control characters."""
    return not any(pattern.search(text) for pattern in (_LINK, _MARKUP, _CONTROL))
