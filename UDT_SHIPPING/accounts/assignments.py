from django.contrib.auth import get_user_model

from app1.models import Shipment

from .models import ShipmentAssignment
from .roles import is_superadmin

User = get_user_model()


def visible_shipments(user, queryset=None):
    """Superadmins see every shipment; Users only the ones assigned to them."""
    qs = Shipment.objects.all() if queryset is None else queryset
    if is_superadmin(user):
        return qs
    return qs.filter(pk__in=ShipmentAssignment.objects.filter(user=user).values("shipment_id"))


def assignable_users(exclude=None):
    """Active users, each marked with is_superadmin_role for templates."""
    qs = User.objects.filter(is_active=True).prefetch_related("groups").order_by(
        "first_name", "last_name", "username"
    )
    if exclude is not None:
        qs = qs.exclude(pk=exclude.pk)

    users = list(qs)
    for user in users:
        user.is_superadmin_role = is_superadmin(user)
    return users


def _ids(values):
    result = set()
    for value in values or []:
        try:
            result.add(int(value))
        except (TypeError, ValueError):
            continue
    return result


def add_users_to_shipment(shipment, user_ids, assigned_by=None):
    for user in User.objects.filter(pk__in=_ids(user_ids), is_active=True):
        ShipmentAssignment.objects.get_or_create(
            shipment=shipment, user=user, defaults={"assigned_by": assigned_by}
        )


def set_shipment_users(shipment, user_ids, assigned_by=None):
    """Make the shipment's active users exactly the ones given."""
    ids = _ids(user_ids)
    ShipmentAssignment.objects.filter(shipment=shipment, user__is_active=True).exclude(user_id__in=ids).delete()
    add_users_to_shipment(shipment, ids, assigned_by)


def set_user_shipments(user, shipment_ids, assigned_by=None):
    """Make the user's shipments exactly the ones given."""
    ids = _ids(shipment_ids)
    ShipmentAssignment.objects.filter(user=user).exclude(shipment_id__in=ids).delete()
    for shipment in Shipment.objects.filter(pk__in=ids):
        ShipmentAssignment.objects.get_or_create(
            shipment=shipment, user=user, defaults={"assigned_by": assigned_by}
        )