import logging
import threading
from datetime import timedelta

from django.core.cache import cache
from django.db import close_old_connections, connection
from django.db.models import Q
from django.utils import timezone

from .models import Shipment
from .notifications import notify_recipients
from .tracking import TrackingError, sync_shipment

logger = logging.getLogger(__name__)

LOCK_KEY = "refresh_on_login_running"
LOCK_TIMEOUT = 15 * 60                    # seconds; safety net if a run crashes
MIN_INTERVAL = timedelta(minutes=30)      # don't re-check shipments refreshed recently


def shipments_to_refresh():
    """Undelivered, API-tracked shipments not refreshed in the last 30 minutes."""
    cutoff = timezone.now() - MIN_INTERVAL
    return list(
        Shipment.objects
        .exclude(status=Shipment.Status.DELIVERED)
        .exclude(carrier__in=Shipment.LINK_ONLY_CARRIERS)
        .filter(Q(last_synced_at__isnull=True) | Q(last_synced_at__lt=cutoff))
        .values_list("pk", flat=True)
    )


def _refresh(shipment_ids):
    close_old_connections()
    try:
        for shipment in Shipment.objects.filter(pk__in=shipment_ids):
            try:
                sync_shipment(shipment)
                notify_recipients(shipment)    # sends queued emails if customs was just released
            except TrackingError as exc:
                logger.warning("Refresh failed for %s: %s", shipment.shipment_id, exc)
            except Exception:
                logger.exception("Unexpected error refreshing %s", shipment.shipment_id)
    finally:
        cache.delete(LOCK_KEY)
        connection.close()


def refresh_undelivered_in_background():
    """
    Start a background refresh. Returns how many shipments were queued
    (0 if there is nothing to refresh or a refresh is already running).
    """
    if not cache.add(LOCK_KEY, True, LOCK_TIMEOUT):    # another refresh is running
        return 0

    shipment_ids = shipments_to_refresh()
    if not shipment_ids:
        cache.delete(LOCK_KEY)
        return 0

    threading.Thread(target=_refresh, args=(shipment_ids,), daemon=True).start()
    return len(shipment_ids)