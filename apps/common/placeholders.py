"""Fill {name} placeholders in wording that staff can edit (letter templates).

Only plain {name} tokens are replaced. Nothing else in the text is interpreted, so an editor
cannot reach into objects or break the page with stray braces.
"""

import re

_TOKEN = re.compile(r"\{(\w+)\}")


def placeholders_in(text: str) -> set[str]:
    return set(_TOKEN.findall(text or ""))


def unknown_placeholders(text: str, allowed) -> list[str]:
    return sorted(placeholders_in(text) - set(allowed))


def fill(text: str, values: dict) -> str:
    return _TOKEN.sub(lambda m: str(values.get(m.group(1), m.group(0))), text or "")
