"""WhatsApp through Meta's Cloud API. Rent messages are pre-approved *template* messages."""

import re

import requests
from django.conf import settings

from .outcome import Outcome

TIMEOUT_SECONDS = 15


def is_enabled() -> bool:
    return bool(
        settings.WHATSAPP_ENABLED
        and settings.WHATSAPP_ACCESS_TOKEN
        and settings.WHATSAPP_PHONE_NUMBER_ID
    )


def normalise_number(raw: str) -> str | None:
    """Turn what a person typed into the digits WhatsApp wants (no +), or None if unusable.

    0803 123 4567 -> 2348031234567; +234 803 123 4567 -> 2348031234567. Numbers that already
    carry another country code are kept as they are.
    """
    raw = (raw or "").strip()
    digits = re.sub(r"\D", "", raw)
    if not digits:
        return None
    if raw.startswith("00"):  # 00 is the international dialling prefix, like +
        digits = digits[2:]
    elif raw.startswith("+"):
        pass
    elif digits.startswith("0") and len(digits) == 11:  # Nigerian national format
        digits = "234" + digits[1:]
    elif len(digits) == 10 and digits[0] in "789":  # Nigerian number typed without the 0
        digits = "234" + digits
    if not 10 <= len(digits) <= 15:
        return None
    if digits.startswith("234") and len(digits) != 13:
        return None
    return digits


def send_template(to: str, template: str, parameters: list[str]) -> Outcome:
    """Send an approved template whose body has {{1}}, {{2}}... filled from `parameters`."""
    url = (
        f"https://graph.facebook.com/{settings.WHATSAPP_API_VERSION}/"
        f"{settings.WHATSAPP_PHONE_NUMBER_ID}/messages"
    )
    payload = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": to,
        "type": "template",
        "template": {
            "name": template,
            "language": {"code": settings.WHATSAPP_TEMPLATE_LANGUAGE},
            "components": [
                {
                    "type": "body",
                    "parameters": [{"type": "text", "text": str(p)} for p in parameters],
                }
            ],
        },
    }
    headers = {
        "Authorization": f"Bearer {settings.WHATSAPP_ACCESS_TOKEN}",
        "Content-Type": "application/json",
    }
    try:
        response = requests.post(url, headers=headers, json=payload, timeout=TIMEOUT_SECONDS)
    except requests.RequestException as exc:
        return Outcome(False, f"Could not reach WhatsApp: {type(exc).__name__}")
    try:
        data = response.json()
    except ValueError:
        data = {}
    if response.ok:
        messages = data.get("messages") or [{}]
        return Outcome(True, "", str(messages[0].get("id", "")))
    error = data.get("error") if isinstance(data, dict) else None
    reason = (error or {}).get("message") or response.text[:200]
    return Outcome(False, f"WhatsApp refused it ({response.status_code}): {reason}"[:500])
