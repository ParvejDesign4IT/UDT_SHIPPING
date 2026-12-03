from rest_framework.permissions import SAFE_METHODS, BasePermission

from .roles import is_superadmin


class IsSuperadmin(BasePermission):
    message = "Only Superadmins can do this."

    def has_permission(self, request, view):
        return is_superadmin(request.user)


class IsSuperadminOrReadOnly(BasePermission):
    """Any logged-in user can read; only Superadmins can create, edit or delete."""

    message = "Only Superadmins can change shipments."

    def has_permission(self, request, view):
        if not (request.user and request.user.is_authenticated):
            return False
        return request.method in SAFE_METHODS or is_superadmin(request.user)