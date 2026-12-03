from decimal import Decimal

from django import forms
from django.contrib import admin, messages
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html, format_html_join
from django.utils.safestring import mark_safe

from apps.accounts.admin_mixins import RoleScopedMixin
from apps.accounts.permissions import CHANGE, DELETE, has_role_perm
from apps.common.format import naira
from apps.company.models import Company

from .models import IncreaseNotice, NoticeStatus, apply_percent


class IncreaseNoticeForm(forms.ModelForm):
    """Either the new rent or a percentage: the other one is worked out."""

    percent = forms.DecimalField(
        label="Or increase by (%)",
        required=False,
        min_value=Decimal("0.01"),
        max_digits=7,
        decimal_places=2,
        help_text="Enter the new rent above, or a percentage here, not both.",
    )

    class Meta:
        model = IncreaseNotice
        fields = (
            "lease",
            "issued_on",
            "new_rent",
            "effective_date",
            "pay_by_date",
            "body",
            "status",
            "delivered_on",
            "notes",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "new_rent" in self.fields:  # absent when an issued letter is frozen
            self.fields["new_rent"].required = False

    def clean(self):
        cleaned = super().clean()
        new_rent, percent = cleaned.get("new_rent"), cleaned.get("percent")
        if self.instance.pk and "new_rent" not in self.fields:
            return cleaned  # frozen: nothing to work out
        if new_rent and percent:
            raise forms.ValidationError("Enter either the new rent or a percentage, not both.")
        if not new_rent and not percent:
            raise forms.ValidationError("Enter the new rent, or the percentage to increase by.")
        if percent and not new_rent:
            lease = cleaned.get("lease") or self.instance.lease
            current = self.instance.current_rent if self.instance.pk else lease.rent_amount
            cleaned["new_rent"] = apply_percent(current, percent)
            self.instance.new_rent = cleaned["new_rent"]
        return cleaned


@admin.register(IncreaseNotice)
class IncreaseNoticeAdmin(RoleScopedMixin, admin.ModelAdmin):
    form = IncreaseNoticeForm
    list_display = (
        "tenant",
        "unit",
        "rents",
        "percent_display",
        "effective_date",
        "notice",
        "status",
        "downloads",
    )
    list_filter = (
        "status",
        ("effective_date", admin.DateFieldListFilter),
        ("lease__unit__property", admin.RelatedOnlyFieldListFilter),
    )
    search_fields = (
        "lease__tenant__full_name",
        "lease__unit__unit_label",
        "lease__unit__property__name",
    )
    autocomplete_fields = ("lease",)
    list_select_related = ("lease__tenant", "lease__unit__property")
    date_hierarchy = "effective_date"
    actions = ["mark_issued", "send_by_email", "send_by_whatsapp"]
    readonly_fields = ("present_rent", "notice_check", "downloads", "sent_history", "created_by")

    FROZEN = ("issued_on", "new_rent", "percent", "effective_date", "pay_by_date", "body")

    def _field_order(self, obj):
        fields = [
            "lease",
            "present_rent",
            "issued_on",
            "new_rent",
            "percent",
            "effective_date",
            "pay_by_date",
            "notice_check",
            "body",
            "status",
            "delivered_on",
            "notes",
        ]
        if obj is not None:
            fields += ["downloads", "sent_history", "created_by"]
        else:
            fields.remove("present_rent")
            fields.remove("notice_check")
        return fields

    def _admin_level(self, request) -> bool:
        return has_role_perm(request.user, DELETE, "letters.increasenotice")

    def _frozen(self, request, obj) -> bool:
        """An issued letter is what the tenant was sent, so only an Admin may still change it."""
        return (
            obj is not None and obj.status != NoticeStatus.DRAFT and not self._admin_level(request)
        )

    def get_fields(self, request, obj=None):
        fields = self._field_order(obj)
        if self._frozen(request, obj):
            fields.remove("percent")  # a form-only box: there is nothing to show read-only
        return fields

    def get_readonly_fields(self, request, obj=None):
        fields = list(super().get_readonly_fields(request, obj))
        if obj is not None:
            fields.append("lease")
            if self._frozen(request, obj):
                fields += [name for name in self.FROZEN if name != "percent"]
        return fields

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        elif "body" in form.changed_data:
            obj.body_is_custom = bool(obj.body.strip())
        super().save_model(request, obj, form, change)

    @admin.action(description="Mark selected drafts as issued to the tenant")
    def mark_issued(self, request, queryset):
        if not has_role_perm(request.user, CHANGE, "letters.increasenotice"):
            self.message_user(request, "You may not change letters.", messages.ERROR)
            return
        count = 0
        for notice in queryset.filter(status=NoticeStatus.DRAFT):
            notice.status = NoticeStatus.ISSUED
            notice.save()
            count += 1
        self.message_user(
            request, f"{count} letter(s) marked as issued; their wording is now fixed."
        )

    def _send(self, request, queryset, channel):
        from apps.notifications.letters import send_notice
        from apps.notifications.models import Status

        if not has_role_perm(request.user, CHANGE, "letters.increasenotice"):
            self.message_user(request, "You may not send letters.", messages.ERROR)
            return
        sent = 0
        for notice in queryset.select_related("lease__tenant", "lease__unit__property"):
            row = send_notice(notice, channel)
            if row.status == Status.SENT:
                sent += 1
            else:
                self.message_user(
                    request,
                    f"{notice.lease.tenant} ({notice.lease.unit}): {row.detail or 'not sent'}",
                    messages.WARNING,
                )
        if sent:
            self.message_user(
                request,
                f"{sent} letter(s) sent. Drafts are now marked as issued and their wording is "
                "fixed.",
                messages.SUCCESS,
            )

    @admin.action(description="Send selected letters to the tenant by email (PDF attached)")
    def send_by_email(self, request, queryset):
        from apps.notifications.models import Channel

        self._send(request, queryset, Channel.EMAIL)

    @admin.action(description="Send selected letters to the tenant by WhatsApp (short notice)")
    def send_by_whatsapp(self, request, queryset):
        from apps.notifications.models import Channel

        self._send(request, queryset, Channel.WHATSAPP)

    # --- Columns ------------------------------------------------------------------------------

    @admin.display(description="Tenant", ordering="lease__tenant__full_name")
    def tenant(self, obj):
        return obj.lease.tenant

    @admin.display(description="Unit")
    def unit(self, obj):
        return obj.lease.unit

    @admin.display(description="Rent now → new")
    def rents(self, obj):
        return f"{naira(obj.current_rent)} → {naira(obj.new_rent)}"

    @admin.display(description="Increase", ordering="increase_percent")
    def percent_display(self, obj):
        return f"{obj.increase_percent:.2f}%"

    @admin.display(description="Present rent")
    def present_rent(self, obj):
        return naira(obj.current_rent) if obj and obj.pk else "–"

    @admin.display(description="Notice given")
    def notice(self, obj):
        return self.notice_check(obj)

    @admin.display(description="Notice given")
    def notice_check(self, obj):
        if not obj or not obj.pk:
            return "–"
        company = Company.get()
        months = obj.notice_months
        text = f"{months} month(s)"
        state = obj.notice_state
        if state == "too_short":
            return f"{text}: below the {company.increase_notice_months_minimum}-month minimum"
        if state == "short":
            return f"{text}: short of the recommended {company.increase_notice_months_recommended}"
        return f"{text}: OK"

    @admin.display(description="Sent so far")
    def sent_history(self, obj):
        if not obj or not obj.pk:
            return "–"
        rows = obj.notifications.all()[:10]
        if not rows:
            return "Not sent through the system yet."
        return format_html_join(
            mark_safe("<br>"),
            "{} · {} to {} · {}",
            (
                (
                    timezone.localtime(r.created_at).strftime("%d %b %Y %H:%M"),
                    r.get_channel_display(),
                    r.recipient or "no address",
                    r.get_status_display(),
                )
                for r in rows
            ),
        )

    @admin.display(description="Download")
    def downloads(self, obj):
        if not obj or not obj.pk:
            return "–"
        return format_html(
            '<a href="{}" target="_blank" rel="noopener">PDF</a> · <a href="{}">Word</a>',
            reverse("increase-notice-pdf", args=[obj.pk]),
            reverse("increase-notice-docx", args=[obj.pk]),
        )
