from typing import NamedTuple


class Outcome(NamedTuple):
    """What happened when we tried to send one message."""

    ok: bool
    detail: str = ""
    message_id: str = ""
