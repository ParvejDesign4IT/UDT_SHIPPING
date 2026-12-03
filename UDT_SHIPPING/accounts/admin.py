from django.contrib import admin

from .models import ShipmentAssignment


@admin.register(ShipmentAssignment)
class ShipmentAssignmentAdmin(admin.ModelAdmin):
    list_display = ("shipment", "user", "assigned_by", "assigned_at")
    list_filter = ("user",)
    search_fields = ("shipment__shipment_id", "shipment__awb", "user__username", "user__email")