from django.contrib.auth.models import AbstractUser
from django.contrib.auth.models import UserManager as DjangoUserManager
from django.db import models


class Role(models.TextChoices):
    ADMIN = "admin", "Admin (Director)"
    ACCOUNTANT = "accountant", "Accountant"
    PROPERTY_MANAGER = "property_manager", "Property Manager"
    VIEWER = "viewer", "Viewer"


class UserManager(DjangoUserManager):
    def create_superuser(self, username, email=None, password=None, **extra_fields):
        # `manage.py createsuperuser` produces a full Admin (Director).
        extra_fields.setdefault("role", Role.ADMIN)
        return super().create_superuser(username, email, password, **extra_fields)


class User(AbstractUser):
    email = models.EmailField("email address", unique=True)
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.VIEWER)
    assigned_properties = models.ManyToManyField(
        "properties.Property",
        blank=True,
        related_name="assigned_users",
        help_text="Property Managers only see and manage these properties.",
    )

    objects = UserManager()

    class Meta:
        ordering = ["username"]

    def __str__(self) -> str:
        return self.get_full_name() or self.get_username()

    @property
    def has_global_scope(self) -> bool:
        """True if the user sees every property. Only Property Managers are limited."""
        return self.is_superuser or self.role != Role.PROPERTY_MANAGER

    def clean(self):
        super().clean()
        # Runs before the unique check, so "Foo@x.com" and "foo@x.com" cannot both exist.
        self.email = (self.email or "").strip().lower()

    def save(self, *args, **kwargs):
        self.email = (self.email or "").strip().lower()
        # Every user of this internal system signs in through the admin site;
        # what they can do is decided by their role, not by this flag.
        self.is_staff = True
        super().save(*args, **kwargs)


class TwoFactor(models.Model):
    """A person's authenticator-app login step (time-based one-time codes).

    Not registered in the admin on purpose: it holds the secret that makes the codes.
    """

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="two_factor")
    secret = models.CharField(max_length=64)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    last_step = models.BigIntegerField(default=0)  # a code can only be used once
    recovery_hashes = models.JSONField(default=list)
    failed = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"Two-factor for {self.user}"
