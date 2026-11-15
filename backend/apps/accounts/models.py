"""Custom user model.

Login identity is a normalized unique email. Course roles live in course
membership (added in later phases), never on this model.
"""

from typing import Any, ClassVar

from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.accounts.managers import UserManager


def normalize_email_address(email: str) -> str:
    """Return the canonical form used for storage and uniqueness."""
    return email.strip().lower()


class User(AbstractUser):
    username = models.CharField(
        _("username"),
        max_length=150,
        blank=True,
        help_text=_("Optional; email is the login identifier."),
    )
    email = models.EmailField(_("email address"), unique=True)

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS: ClassVar[list[str]] = []

    objects: ClassVar[UserManager] = UserManager()  # type: ignore[assignment]

    class Meta(AbstractUser.Meta):
        ordering = ("email",)
        verbose_name = "user"
        verbose_name_plural = "users"

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.email = normalize_email_address(self.email)
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return self.email
