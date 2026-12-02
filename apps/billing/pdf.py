from django.conf import settings
from django.core.files.base import ContentFile
from django.template.loader import render_to_string

from apps.company.models import Company


def logo_uri() -> str:
    return (settings.BASE_DIR / "static" / "img" / "o3-logo.png").as_uri()


def receipt_html(payment) -> str:
    # Always read the rent period afresh: the balance printed must be what is in the database
    # now, not what some earlier in-memory copy held.
    schedule = (
        type(payment.schedule)
        .objects.select_related("lease__tenant", "lease__unit__property")
        .get(pk=payment.schedule_id)
    )
    lease = schedule.lease
    return render_to_string(
        "pdf/receipt.html",
        {
            "company": Company.get(),
            "logo_uri": logo_uri(),
            "payment": payment,
            "schedule": schedule,
            "lease": lease,
            "tenant": lease.tenant,
            "unit": lease.unit,
            "property": lease.unit.property,
            "balance": schedule.balance,
        },
    )


def render_receipt_pdf(payment) -> bytes:
    from weasyprint import HTML

    return HTML(string=receipt_html(payment), base_url=str(settings.BASE_DIR)).write_pdf()


def ensure_receipt_pdf(payment):
    """Make sure the payment's receipt PDF exists on disk, creating it if needed."""
    if payment.receipt_file:
        try:
            if payment.receipt_file.storage.exists(payment.receipt_file.name):
                return payment.receipt_file
        except OSError:
            pass
    pdf = render_receipt_pdf(payment)
    payment.receipt_file.save(f"{payment.receipt_number}.pdf", ContentFile(pdf), save=False)
    # update() so this does not count as an edit of the payment (or write an audit entry)
    type(payment).objects.filter(pk=payment.pk).update(receipt_file=payment.receipt_file.name)
    return payment.receipt_file


def invoice_html(invoice) -> str:
    # Read the rent period afresh so "paid so far" and "balance" are what the database says now.
    schedule = (
        type(invoice.schedule)
        .objects.select_related("lease__tenant", "lease__unit__property")
        .get(pk=invoice.schedule_id)
    )
    lease = schedule.lease
    return render_to_string(
        "pdf/invoice.html",
        {
            "company": Company.get(),
            "logo_uri": logo_uri(),
            "invoice": invoice,
            "schedule": schedule,
            "lease": lease,
            "tenant": lease.tenant,
            "unit": lease.unit,
            "property": lease.unit.property,
            "balance": schedule.balance,
        },
    )


def render_invoice_pdf(invoice) -> bytes:
    """Made fresh each time (not stored), so it never shows an out-of-date balance."""
    from weasyprint import HTML

    return HTML(string=invoice_html(invoice), base_url=str(settings.BASE_DIR)).write_pdf()
