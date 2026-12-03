from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied

from .roles import is_superadmin


class SuperadminRequiredMixin(LoginRequiredMixin):
    """Logged-out users go to login; logged-in Users get 403 Forbidden."""

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not is_superadmin(request.user):
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)