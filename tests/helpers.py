import re


def management_fields(html: str) -> dict:
    """The hidden formset counters a browser would send back with an admin form."""
    found = re.findall(
        r'name="([\w-]+-(?:TOTAL|INITIAL|MIN_NUM|MAX_NUM)_FORMS)"[^>]*value="(\d*)"', html
    )
    return dict(found)
