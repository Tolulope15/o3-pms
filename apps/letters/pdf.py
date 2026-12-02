from pathlib import Path

from django.conf import settings
from django.template.loader import render_to_string

from apps.company.models import Company

from .text import addressee_lines, letter_date, paragraphs


def _file_uri(relative: str) -> str:
    return (settings.BASE_DIR / relative).as_uri()


def signature_uri(company) -> str | None:
    if not company.signature_image:
        return None
    try:
        path = Path(company.signature_image.path)
    except (ValueError, NotImplementedError):
        return None
    return path.as_uri() if path.exists() else None


def notice_html(notice) -> str:
    company = Company.get()
    return render_to_string(
        "pdf/increase_notice.html",
        {
            "company": company,
            "logo_uri": _file_uri("static/img/o3-logo.png"),
            "background_uri": _file_uri("static/img/letterhead-bg.svg"),
            "signature_uri": signature_uri(company),
            "notice": notice,
            "date_text": letter_date(notice.issued_on),
            "addressee": addressee_lines(notice),
            "paragraphs": paragraphs(notice.body),
        },
    )


def render_notice_pdf(notice) -> bytes:
    from weasyprint import HTML

    return HTML(string=notice_html(notice), base_url=str(settings.BASE_DIR)).write_pdf()
