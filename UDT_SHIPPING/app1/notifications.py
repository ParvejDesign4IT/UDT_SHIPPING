import logging
from datetime import timedelta

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.utils import timezone

from .models import Shipment, ShipmentEvent

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------- Recipients: To vs CC

def _assigned_emails(shipment):
    """Emails of the active users assigned to the shipment (the owner is never emailed)."""
    return {
        e.strip().lower()
        for e in shipment.assignments.exclude(user_id=shipment.owner_id)
        .filter(user__is_active=True)
        .exclude(user__email="")
        .values_list("user__email", flat=True)
    }


def _split_recipients(shipment):
    """
    To  = assigned users' emails (and older recipients that are not notification emails)
    CC  = notification emails kept on the register form (unless that address is also an assigned user)
    """
    assigned = _assigned_emails(shipment)
    to, cc = [], []
    for recipient in shipment.recipients.all():
        if recipient.is_notification and recipient.email.lower() not in assigned:
            cc.append(recipient)
        else:
            to.append(recipient)
    return to, cc


# ---------------------------------------------------------------- Sending

def _send(shipment, recipients, subject, template, event_title, cc=None):
    """
    One email per To recipient (plain text + HTML), each with the same CC list.
    No To recipients -> nothing is sent (CC never receives an email on its own).
    Returns (sent_to_emails, failed_to_emails).
    """
    if not recipients:
        return [], []

    cc_emails = sorted({r.email for r in (cc or [])})

    body = render_to_string(template, {"shipment": shipment})

    # HTML version: the main part of the text email + the styled footer
    main_text = body.split("DESIGN 4 IT")[0].rstrip()
    html_body = render_to_string("emails/email_base.html", {"shipment": shipment, "main_text": main_text})

    sent, failed = [], []

    for recipient in recipients:
        try:
            message = EmailMultiAlternatives(
                subject=subject,
                body=body,
                from_email=settings.DEFAULT_FROM_EMAIL,
                to=[recipient.email],
                bcc=cc_emails,
            )
            message.attach_alternative(html_body, "text/html")
            message.send()
        except Exception as exc:
            logger.warning("Email to %s failed for %s: %s", recipient.email, shipment.shipment_id, exc)
            failed.append(recipient.email)
            continue
        sent.append(recipient.email)

    if sent:
        description = ", ".join(sent)
        if cc_emails:
            description += f" (cc: {', '.join(cc_emails)})"
        ShipmentEvent.objects.create(
            shipment=shipment,
            kind=ShipmentEvent.Kind.EMAIL_SENT,
            title=event_title,
            description=description,
        )

    return sent, failed


def _subject(shipment, label):
    return f"{label}: {shipment.shipment_id} ({shipment.get_carrier_display()} {shipment.awb})"


# ---------------------------------------------------------------- Email types

def notify_recipients(shipment):
    """
    Tracking email, once per assigned user (also for delivered shipments,
    so a newly assigned user always gets the shipment details).
    CC: notification emails that have not received the tracking email yet
        (so users added later are emailed without CC).
    Skipped only for exports held for customs.
    """
    if shipment.communication == Shipment.Communication.HELD:
        return [], []

    to, cc = _split_recipients(shipment)
    pending_to = [r for r in to if r.notified_at is None]
    pending_cc = [r for r in cc if r.notified_at is None]

    sent, failed = _send(
        shipment, pending_to,
        _subject(shipment, "Shipment update"),
        "emails/shipment_notification.txt",
        "Tracking email sent",
        cc=pending_cc,
    )

    if sent:
        now = timezone.now()
        shipment.recipients.filter(email__in=sent).update(notified_at=now)
        if pending_cc:
            shipment.recipients.filter(pk__in=[r.pk for r in pending_cc]).update(notified_at=now)

    return sent, failed


def send_status_update(shipment):
    """Scheduled 2-day update to assigned users, CC the notification emails."""
    if shipment.status == Shipment.Status.DELIVERED:
        return [], []
    if shipment.communication == Shipment.Communication.HELD:
        return [], []

    to, cc = _split_recipients(shipment)

    # Skip anyone who got their first email in the last hour (no back-to-back emails)
    cutoff = timezone.now() - timedelta(hours=1)
    recipients = [r for r in to if r.notified_at and r.notified_at < cutoff]

    sent, failed = _send(
        shipment, recipients,
        _subject(shipment, "Status update"),
        "emails/status_update.txt",
        "Status update email sent",
        cc=cc,
    )

    if sent:
        shipment.last_update_email_at = timezone.now()
        shipment.save(update_fields=["last_update_email_at"])
    return sent, failed


def send_delivered_email(shipment):
    """Final email once the shipment is delivered, CC the notification emails. Sent only once."""
    if shipment.delivered_email_sent_at:
        return [], []

    to, cc = _split_recipients(shipment)

    sent, failed = _send(
        shipment, to,
        _subject(shipment, "Delivered"),
        "emails/delivered.txt",
        "Delivered email sent",
        cc=cc,
    )

    if sent:
        now = timezone.now()
        shipment.delivered_email_sent_at = now
        shipment.last_update_email_at = now
        shipment.save(update_fields=["delivered_email_sent_at", "last_update_email_at"])
        shipment.recipients.filter(notified_at__isnull=True).update(notified_at=now)
    return sent, failed