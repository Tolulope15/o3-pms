from django import forms
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError

from apps.accounts.models import User
from apps.maintenance.models import Kind

from . import data


class LoginForm(forms.Form):
    email = forms.EmailField(widget=forms.EmailInput(attrs={"autocomplete": "username"}))
    password = forms.CharField(
        strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "current-password"})
    )


class ForgotForm(forms.Form):
    email = forms.EmailField(widget=forms.EmailInput(attrs={"autocomplete": "username"}))


class ChoosePasswordForm(forms.Form):
    password1 = forms.CharField(
        label="New password",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    password2 = forms.CharField(
        label="Type it again",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    def __init__(self, *args, account, **kwargs):
        super().__init__(*args, **kwargs)
        self.account = account

    def clean(self):
        cleaned = super().clean()
        first, second = cleaned.get("password1"), cleaned.get("password2")
        if first and second and first != second:
            self.add_error("password2", "The two passwords are not the same.")
        elif first:
            name = self.account.tenant.full_name.split()
            # The validators compare the password with these, so it cannot be their own name/email.
            # (An unsaved User, used only for that comparison.)
            who = User(
                username=self.account.email,
                email=self.account.email,
                first_name=name[0] if name else "",
                last_name=name[-1] if name else "",
            )
            try:
                validate_password(first, user=who)
            except ValidationError as exc:
                self.add_error("password1", exc)
        return cleaned


class FaultForm(forms.Form):
    lease = forms.ModelChoiceField(queryset=None, label="Which flat?", empty_label=None)
    kind = forms.ChoiceField(label="What kind of problem?", choices=Kind.choices, initial="other")
    title = forms.CharField(
        label="In a few words", max_length=200, help_text="For example: Kitchen tap is leaking."
    )
    description = forms.CharField(
        label="Tell us more",
        required=False,
        max_length=2000,
        widget=forms.Textarea(attrs={"rows": 5}),
        help_text="Where it is, since when, anything that helps us fix it quickly.",
    )

    def __init__(self, *args, tenant, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        # Only the tenant's own flats can be chosen, whatever the browser sends.
        self.fields["lease"].queryset = data.leases(tenant).filter(status="active")
        self.fields["lease"].label_from_instance = lambda lease: str(lease.unit)

    def clean(self):
        cleaned = super().clean()
        if data.faults_reported_today(self.tenant) >= data.DAILY_FAULT_LIMIT:
            raise ValidationError(
                "You have reported several problems today already. We have them and will be in "
                "touch. For something urgent, please call us."
            )
        return cleaned
