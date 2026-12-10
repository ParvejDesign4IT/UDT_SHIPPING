import logging

import requests
from django.conf import settings

from .models import ShipmentEvent

logger = logging.getLogger(__name__)


def post_customer_dump(shipment, emails):
    """
    POST {"email": "..."} to CUSTOMER_DUMP_POST_URL for each email and read the response.
    Returns (results, failed):
        results = [(email, [ {awb_number, carrier, shipping_reference, client_name}, ... ]), ...]
        failed  = [email, ...]
    Never raises, so registering a shipment can't break.
    """
    url = getattr(settings, "CUSTOMER_DUMP_POST_URL", "")
    if not url:
        return [], []

    results, failed = [], []

    for email in sorted({e.strip().lower() for e in emails if e}):
        try:
            response = requests.post(url, json={"email": email}, timeout=10)
            response.raise_for_status()
            body = response.json()
        except (requests.RequestException, ValueError) as exc:
            logger.warning("customerDump POST failed for %s: %s", email, exc)
            failed.append(email)
            continue

        if body.get("status") != "success":
            failed.append(email)
            continue

        results.append((email, body.get("data") or []))

    # Save what came back in the shipment's Activity tab
    if results:
        lines = []
        for email, records in results:
            items = "; ".join(
                f"{r.get('carrier')} {r.get('awb_number')} ({r.get('shipping_reference')})" for r in records
            ) or "no shipments"
            lines.append(f"{email} → {len(records)} shipment(s): {items}")

        ShipmentEvent.objects.create(
            shipment=shipment,
            kind=ShipmentEvent.Kind.NOTE,
            title="customerDump posted",
            description="\n".join(lines),
        )

    return results, failed