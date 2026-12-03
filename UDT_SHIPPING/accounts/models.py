from django.conf import settings
from django.db import models


class ShipmentAssignment(models.Model):
    """Gives a user access to a shipment. One shipment can have many users."""

    shipment = models.ForeignKey("app1.Shipment", on_delete=models.CASCADE, related_name="assignments")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="shipment_assignments"
    )
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    assigned_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-assigned_at"]
        constraints = [
            models.UniqueConstraint(fields=["shipment", "user"], name="unique_shipment_assignment"),
        ]

    def __str__(self):
        return f"{self.shipment.shipment_id} → {self.user}"