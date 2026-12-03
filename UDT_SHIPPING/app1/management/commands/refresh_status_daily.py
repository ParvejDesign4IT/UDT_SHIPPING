import time
from zoneinfo import ZoneInfo

from django.core.management.base import BaseCommand
from django.utils import timezone

from app1.models import Shipment
from app1.notifications import notify_recipients
from app1.tracking import TrackingError, sync_shipment

REFRESH_TIMEZONE = ZoneInfo("America/New_York")   # handles EST/EDT automatically
REFRESH_HOUR = 7                                    # 7 AM Eastern


class Command(BaseCommand):
    help = "Every day at 7 AM ET: refresh the live status of all undelivered shipments."

    def add_arguments(self, parser):
        parser.add_argument(
            "--force",
            action="store_true",
            help="Run now, ignoring the 7 AM ET window (for testing).",
        )

    def handle(self, *args, force=False, **options):
        now_et = timezone.now().astimezone(REFRESH_TIMEZONE)

        if not force and now_et.hour != REFRESH_HOUR:
            self.stdout.write(f"{now_et:%Y-%m-%d %H:%M %Z} – outside the 7 AM window, nothing to do.")
            return

        shipments = (
            Shipment.objects
            .exclude(status=Shipment.Status.DELIVERED)
            .exclude(carrier__in=Shipment.LINK_ONLY_CARRIERS)    # UPS is link-only
            .order_by("created_at")
        )

        total = shipments.count()
        self.stdout.write(f"{now_et:%Y-%m-%d %H:%M %Z} – refreshing {total} undelivered shipment(s).")

        refreshed = failed = 0

        for shipment in shipments:
            try:
                sync_shipment(shipment)
                refreshed += 1
                self.stdout.write(self.style.SUCCESS(
                    f"{shipment.shipment_id}: {shipment.get_status_display()} – {shipment.carrier_status}"
                ))

                # If this refresh released customs, send the queued first emails
                sent, email_failed = notify_recipients(shipment)
                if sent:
                    self.stdout.write(f"   emailed: {', '.join(sent)}")
                if email_failed:
                    self.stdout.write(self.style.ERROR(f"   email failed: {', '.join(email_failed)}"))

            except TrackingError as exc:
                failed += 1
                self.stdout.write(self.style.WARNING(f"{shipment.shipment_id}: {exc}"))

            time.sleep(2)   # gentle on carrier rate limits

        self.stdout.write(f"Done – {refreshed} refreshed, {failed} failed.")