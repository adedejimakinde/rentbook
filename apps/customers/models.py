"""Customer sign-in for My bookings: one-time links sent by email or text. No passwords."""

from django.db import models

from apps.core.models import TimeStampedModel


class SignInLink(TimeStampedModel):
    """A one-time sign-in link for the bookings of one email address or phone number.

    Only a hash of the token is kept: the token itself exists only in the link
    that was sent. A link works once, and only until expires_at.
    """

    class Channel(models.TextChoices):
        EMAIL = "email", "Email"
        PHONE = "phone", "Phone"

    token_hash = models.CharField(max_length=64, unique=True)
    channel = models.CharField(max_length=10, choices=Channel.choices)
    identifier = models.CharField(
        max_length=254, help_text="The email address (lower case) or phone number (E.164)."
    )
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    requested_ip = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["identifier", "created_at"])]

    def __str__(self):
        return f"Sign-in link for {self.get_channel_display().lower()} ({self.created_at:%Y-%m-%d})"
