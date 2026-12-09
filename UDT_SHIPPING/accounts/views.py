from django.contrib import messages
from django.contrib.auth import get_user_model, update_session_auth_hash
from django.contrib.auth.forms import SetPasswordForm
from django.db import transaction
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils.functional import cached_property
from django.views import View
from django.views.generic import FormView, TemplateView, UpdateView

from app1.models import Shipment

from .assignments import set_shipment_users, set_user_shipments
from .forms import EditUserForm, RegisterUserForm
from .mixins import SuperadminRequiredMixin
from .models import ShipmentAssignment
from .roles import SUPERADMIN, is_superadmin

User = get_user_model()


class UserListView(SuperadminRequiredMixin, TemplateView):
    template_name = "accounts/user_list.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        users = list(
            User.objects.prefetch_related("groups")
            .annotate(assigned_count=Count("shipment_assignments"))
            .order_by("-is_active", "first_name", "username")
        )
        for user in users:
            user.is_superadmin_role = is_superadmin(user)
        context["users"] = users
        return context


class RegisterUserView(SuperadminRequiredMixin, FormView):
    template_name = "accounts/user_form.html"
    form_class = RegisterUserForm
    extra_context = {
        "page_title": "Register user",
        "page_desc": "Create a login and choose the role. Users see only the shipments assigned to them.",
        "submit_label": "Create user",
    }

    def form_valid(self, form):
        user = form.save()
        messages.success(self.request, f"User “{user.username}” created.")

        # New Users usually need shipments next
        if form.cleaned_data["role"] != SUPERADMIN:
            return redirect("user_shipments", pk=user.pk)
        return redirect("user_list")


class EditUserView(SuperadminRequiredMixin, UpdateView):
    model = User
    form_class = EditUserForm
    template_name = "accounts/user_form.html"
    success_url = reverse_lazy("user_list")
    context_object_name = "target"

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["current_user"] = self.request.user
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update({
            "page_title": f"Edit {self.object.get_full_name() or self.object.username}",
            "page_desc": "Change details, username, password or access.",
            "submit_label": "Save changes",
            "password_url": reverse("user_password", kwargs={"pk": self.object.pk}),
            "delete_url": (
                reverse("delete_user", kwargs={"pk": self.object.pk})
                if self.object.pk != self.request.user.pk else None
            ),
        })
        return context

    def form_valid(self, form):
        response = super().form_valid(form)          # saves the user first
        messages.success(self.request, f"User “{self.object.username}” updated.")
        return response


class UserPasswordView(SuperadminRequiredMixin, FormView):
    template_name = "accounts/user_form.html"
    form_class = SetPasswordForm

    @cached_property
    def target(self):
        return get_object_or_404(User, pk=self.kwargs["pk"])

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.target
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update({
            "page_title": f"Reset password for {self.target.get_full_name() or self.target.username}",
            "page_desc": "Set a new password and share it with the user securely.",
            "submit_label": "Set password",
        })
        return context

    def form_valid(self, form):
        user = form.save()
        if user.pk == self.request.user.pk:
            update_session_auth_hash(self.request, user)      # stay logged in
        messages.success(self.request, f"Password updated for “{user.username}”.")
        return redirect("user_list")


class UserShipmentsView(SuperadminRequiredMixin, View):
    template_name = "accounts/user_shipments.html"

    def get(self, request, pk):
        target = get_object_or_404(User, pk=pk)
        return render(request, self.template_name, {
            "target": target,
            "target_is_superadmin": is_superadmin(target),
            "shipments": Shipment.objects.order_by("-created_at"),
            "assigned_ids": set(target.shipment_assignments.values_list("shipment_id", flat=True)),
        })

    def post(self, request, pk):
        target = get_object_or_404(User, pk=pk)
        set_user_shipments(target, request.POST.getlist("shipments"), assigned_by=request.user)
        count = target.shipment_assignments.count()
        messages.success(request, f"{target.username} now has {count} assigned shipment{'s' if count != 1 else ''}.")
        return redirect("user_list")


class ShipmentAssignView(SuperadminRequiredMixin, View):
    """'Assigned users' box on the shipment detail page."""

    def post(self, request, shipment_id):
        shipment = get_object_or_404(Shipment, shipment_id=shipment_id)
        set_shipment_users(shipment, request.POST.getlist("users"), assigned_by=request.user)
        messages.success(request, f"Assigned users updated for {shipment.shipment_id}.")
        return redirect(reverse("shipment_detail", kwargs={"shipment_id": shipment.shipment_id}))


class DeleteUserView(SuperadminRequiredMixin, View):
    """Confirmation page (GET) and the actual delete (POST)."""

    template_name = "accounts/user_confirm_delete.html"

    def get_target(self, request, pk):
        target = get_object_or_404(User, pk=pk)
        if target.pk == request.user.pk:
            messages.error(request, "You can't delete your own account.")
            return None
        return target

    def get(self, request, pk):
        target = self.get_target(request, pk)
        if target is None:
            return redirect("edit_user", pk=pk)

        return render(request, self.template_name, {
            "target": target,
            "owned_count": Shipment.objects.filter(owner=target).count(),
            "assigned_count": target.shipment_assignments.count(),
        })

    def post(self, request, pk):
        target = self.get_target(request, pk)
        if target is None:
            return redirect("edit_user", pk=pk)

        username = target.username

        with transaction.atomic():
            # Shipments this user registered are handed over to the Superadmin deleting them
            owned = list(Shipment.objects.filter(owner=target))
            Shipment.objects.filter(owner=target).update(owner=request.user)
            for shipment in owned:
                ShipmentAssignment.objects.get_or_create(
                    shipment=shipment, user=request.user, defaults={"assigned_by": request.user}
                )

            target.delete()      # their assignments are removed automatically

        note = f" {len(owned)} shipment(s) they registered now belong to you." if owned else ""
        messages.success(request, f"User “{username}” deleted.{note}")
        return redirect("user_list")