from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.management.base import BaseCommand

from accounts.models import ShipmentAssignment
from accounts.roles import SUPERADMIN, USER, set_role
from app1.models import Shipment

User = get_user_model()


class Command(BaseCommand):
    help = "Create the Superadmin/User roles, give existing users a role, assign existing shipments to their owners."

    def handle(self, *args, **options):
        superadmin_group, _ = Group.objects.get_or_create(name=SUPERADMIN)
        Group.objects.get_or_create(name=USER)

        # Superadmins can manage shipments, assignments and users in /admin/
        permissions = (
            Permission.objects.filter(content_type__app_label__in=["app1", "accounts"])
            | Permission.objects.filter(content_type__app_label="auth", content_type__model="user")
        )
        superadmin_group.permissions.set(permissions)
        self.stdout.write(self.style.SUCCESS("Roles ready: Superadmin, User"))

        # Existing users without a role: staff/superusers → Superadmin, others → User
        for user in User.objects.all():
            if user.groups.filter(name__in=[SUPERADMIN, USER]).exists():
                continue
            role = SUPERADMIN if (user.is_superuser or user.is_staff) else USER
            set_role(user, role)
            self.stdout.write(f"  {user.username} → {role}")

        # Existing shipments → assigned to the person who registered them
        created = 0
        for shipment in Shipment.objects.all():
            _, new = ShipmentAssignment.objects.get_or_create(shipment=shipment, user_id=shipment.owner_id)
            created += new
        self.stdout.write(self.style.SUCCESS(f"Assigned {created} existing shipment(s) to their owners."))