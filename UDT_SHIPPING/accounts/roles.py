from django.contrib.auth.models import Group

SUPERADMIN = "Superadmin"
USER = "User"
ROLE_CHOICES = [(SUPERADMIN, "Superadmin"), (USER, "User")]

_CACHE_ATTR = "_udt_is_superadmin"


def is_superadmin(user):
    """Django superusers and members of the Superadmin group."""
    if not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True

    cached = getattr(user, _CACHE_ATTR, None)
    if cached is None:
        cached = any(group.name == SUPERADMIN for group in user.groups.all())
        setattr(user, _CACHE_ATTR, cached)
    return cached


def get_role(user):
    return SUPERADMIN if is_superadmin(user) else USER


def set_role(user, role):
    """Put the user in exactly one role group."""
    groups = {name: Group.objects.get_or_create(name=name)[0] for name in (SUPERADMIN, USER)}
    user.groups.remove(*groups.values())
    user.groups.add(groups[role])

    if hasattr(user, _CACHE_ATTR):
        delattr(user, _CACHE_ATTR)