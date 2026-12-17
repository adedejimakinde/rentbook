"""Background job that looks up a sign-in request and sends the link if it matches."""

from celery import shared_task

from apps.customers.services import signin


@shared_task(name="customers.send_sign_in_link", ignore_result=True)
def send_sign_in_link(channel, identifier, ip=""):
    """Send a one-time sign-in link when the email or phone has bookings. Never retried."""
    return signin.send_link(channel, identifier, ip)
