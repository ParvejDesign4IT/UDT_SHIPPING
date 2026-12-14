from datetime import timedelta

from django.contrib import messages
from django.contrib.auth import get_user_model                      # [EDIT]
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.views import LoginView, LogoutView
from django.db import transaction                                    # [EDIT]
from django.db.models import Case, Count, IntegerField, Q, Value, When
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy
from django.utils import timezone
from django.views import View
from django.views.generic import DetailView, ListView, TemplateView
from rest_framework import generics, permissions

from .forms import LoginForm
from .models import Shipment
from .serializers import ShipmentSerializer
from .tracking import TrackingError, sync_shipment, track
from django.utils.http import url_has_allowed_host_and_scheme 

from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from .models import Shipment, ShipmentRecipient
from .notifications import notify_recipients

from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Shipment, ShipmentEvent, ShipmentRecipient
from .notifications import notify_recipients, send_delivered_email, send_status_update
from .tracking import TrackingError, has_live_tracking, sync_shipment, track


from accounts.assignments import (                                   # [EDIT] + set_shipment_users
    add_users_to_shipment, assignable_users, set_shipment_users, visible_shipments,
)
from accounts.mixins import SuperadminRequiredMixin
from accounts.permissions import IsSuperadmin, IsSuperadminOrReadOnly
from accounts.roles import is_superadmin

from rest_framework.decorators import api_view, authentication_classes, permission_classes
from .customer_dump_post import post_customer_dump
from django.conf import settings


User = get_user_model()                                              # [EDIT]

ATTENTION_STATUSES = [
    Shipment.Status.ACTION_REQUIRED,
    Shipment.Status.CUSTOMS_PENDING,
    Shipment.Status.VENDOR_HANDOFF,
]

TRANSIT_STATUSES = [
    Shipment.Status.IN_TRANSIT,
    Shipment.Status.OUT_FOR_DELIVERY,
]

class ShipmentDeleteView(LoginRequiredMixin, View):
    """Deletes a shipment and its timeline. POST only, after the confirmation dialog."""

    def post(self, request, shipment_id):
        shipment = get_object_or_404(Shipment, shipment_id=shipment_id)

        # Only the shipment's owner or a staff user may delete it
        if not (request.user.is_staff or shipment.owner_id == request.user.id):
            messages.error(request, "You don't have permission to delete this shipment.")
        else:
            deleted_id = shipment.shipment_id
            shipment.delete()          # timeline events are removed with it
            messages.success(request, f"{deleted_id} deleted.")

        # Return to the page the user came from (dashboard or shipments list)
        next_url = request.POST.get("next", "")
        if next_url and "/shipments/UDT-" not in next_url and url_has_allowed_host_and_scheme(
            next_url, allowed_hosts={request.get_host()}
        ):
            return redirect(next_url)
        return redirect("shipments")
    
# ================================================================ Auth

class UserLoginView(LoginView):
    template_name = "login.html"
    authentication_form = LoginForm
    redirect_authenticated_user = True

    def get_success_url(self):
        return self.get_redirect_url() or reverse_lazy("dashboard")


class UserLogoutView(LogoutView):
    next_page = reverse_lazy("login")


# ================================================================ Dashboard

class DashboardView(LoginRequiredMixin, TemplateView):
    template_name = "dashboard.html"
    row_limit = 10

    # Shown as tabs above the table
    TAB_KEYS = ["active", "attention", "delivered", "drafts"]

    # Shown as clickable summary cards: key -> (icon, colour)
    CARD_STYLES = {
        "attention": ("i-alert", "red"),
        "customs": ("i-shield", "amber"),
        "transit": ("i-plane", "blue"),
        "delivered_30": ("i-package", "green"),
    }

    def get_filters(self):
        """One definition per filter, shared by the cards and the table."""
        delivered = Q(status=Shipment.Status.DELIVERED)
        last_30_days = Q(updated_at__gte=timezone.now() - timedelta(days=30))

        return {
            "active": ("Active", ~delivered),
            "attention": ("Needs attention", Q(status__in=ATTENTION_STATUSES)),
            "customs": ("Customs pending", Q(status=Shipment.Status.CUSTOMS_PENDING)),
            "transit": ("In transit", Q(status__in=TRANSIT_STATUSES)),
            "delivered_30": ("Delivered · 30 days", delivered & last_30_days),
            "delivered": ("Delivered", delivered),
            "drafts": ("Drafts", None),     # no draft records yet
        }

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        filters = self.get_filters()

        current_tab = self.request.GET.get("tab", "active")
        if current_tab not in filters:
            current_tab = "active"

        current_label, current_filter = filters[current_tab]
        query = self.request.GET.get("q", "").strip()

        # ---------- Table rows ----------
        visible = visible_shipments(self.request.user)
        shipments = visible.select_related("owner")
        shipments = shipments.none() if current_filter is None else shipments.filter(current_filter)

        if query:
            shipments = shipments.filter(
                Q(shipment_id__icontains=query)
                | Q(awb__icontains=query.replace(" ", ""))
                | Q(client_reference__icontains=query)
            )

        # Exceptions first, then customs-held, then everything else (newest first)
        shipments = shipments.annotate(
            priority=Case(
                When(status=Shipment.Status.ACTION_REQUIRED, then=Value(0)),
                When(status=Shipment.Status.CUSTOMS_PENDING, then=Value(1)),
                When(status=Shipment.Status.VENDOR_HANDOFF, then=Value(2)),
                default=Value(9),
                output_field=IntegerField(),
            )
        ).order_by("priority", "-created_at")

        total = shipments.count()

        # ---------- Summary cards (one query, same filters as the table) ----------
        counts = visible.aggregate(**{
            key: Count("id", filter=filters[key][1]) for key in self.CARD_STYLES
        })

        cards = [
            {
                "key": key,
                "label": filters[key][0],
                "value": counts[key],
                "icon": icon,
                "color": color,
            }
            for key, (icon, color) in self.CARD_STYLES.items()
        ]

        context.update({
            "shipments": shipments[:self.row_limit],
            "total": total,
            "row_limit": self.row_limit,
            "cards": cards,
            "tabs": [(key, filters[key][0]) for key in self.TAB_KEYS],
            "current_tab": current_tab,
            "current_label": current_label,
            "is_card_filter": current_tab not in self.TAB_KEYS,
            "query": query,
        })
        return context


# ================================================================ Shipments

class ShipmentsView(LoginRequiredMixin, ListView):
    model = Shipment
    template_name = "shipments.html"
    context_object_name = "shipments"
    paginate_by = 10

    def get_queryset(self):
         return visible_shipments(self.request.user).select_related("owner")


class ShipmentDetailView(LoginRequiredMixin, DetailView):
    model = Shipment
    template_name = "shipment_detail.html"
    context_object_name = "shipment"
    slug_field = "shipment_id"
    slug_url_kwarg = "shipment_id"

    def get_queryset(self):
        return (
            visible_shipments(self.request.user)
            .select_related("owner")
            .prefetch_related("events", "recipients")
        )


MAX_EXTRA_EMAILS = 10

class RegisterTrackingView(SuperadminRequiredMixin, View):
    template_name = "register_tracking.html"

    def get_context(self, form_data=None, errors=None, selected_user_ids=None, notification_emails=None):
        defaults = list(settings.DEFAULT_NOTIFICATION_EMAILS)
        return {
            "carrier_choices": Shipment.Carrier.choices,
            "purpose_choices": Shipment.Purpose.choices,
            "form_data": form_data or {},
            "errors": errors or {},
            "assignable_users": assignable_users(exclude=self.request.user),
            "selected_user_ids": selected_user_ids or [],
            # Notification emails: pre-filled with the defaults; after a validation error, what was kept
            "default_notification_emails": defaults,
            "selected_notification_emails": defaults if notification_emails is None else notification_emails,
        }

    def clean_notification_emails(self, request):
        """Only addresses from the default list are accepted (no new emails can be added)."""
        allowed = {e.lower() for e in settings.DEFAULT_NOTIFICATION_EMAILS}
        kept = (e.strip().lower() for e in request.POST.getlist("notification_emails"))
        return list(dict.fromkeys(e for e in kept if e in allowed))

    def get(self, request):
        return render(request, self.template_name, self.get_context())

    def post(self, request):
        serializer = ShipmentSerializer(data=request.POST)
        selected_ids = request.POST.getlist("assigned_users")
        notification_emails = self.clean_notification_emails(request)

        if not serializer.is_valid():
            return render(
                request,
                self.template_name,
                self.get_context(request.POST, serializer.errors, selected_ids, notification_emails),
                status=400,
            )

        shipment = serializer.save(owner=request.user)

        # The registering Superadmin + the selected users can see the shipment
        add_users_to_shipment(shipment, [request.user.pk, *selected_ids], assigned_by=request.user)

        # Selected users' email addresses receive the tracking emails
        emails = (
            shipment.assignments
            .exclude(user=request.user)
            .filter(user__is_active=True)
            .exclude(user__email="")
            .values_list("user__email", flat=True)
        )
        for email in dict.fromkeys(e.strip().lower() for e in emails):
            ShipmentRecipient.objects.get_or_create(shipment=shipment, email=email)

        # Notification emails kept on the form: emails only, no app access
        for email in notification_emails:
            recipient, _ = ShipmentRecipient.objects.get_or_create(shipment=shipment, email=email)
            if not recipient.is_notification:
                recipient.is_notification = True
                recipient.save(update_fields=["is_notification"])

        if notification_emails:
            ShipmentEvent.objects.create(
                shipment=shipment,
                kind=ShipmentEvent.Kind.RECIPIENTS_SAVED,
                title="Notification emails saved",
                description=", ".join(notification_emails),
            )

        # Live carrier status (skipped for link-only carriers such as UPS)
        if has_live_tracking(shipment.carrier):
            try:
                sync_shipment(shipment)
                messages.success(
                    request,
                    f"{shipment.shipment_id} registered. Carrier status: {shipment.carrier_status}",
                )
            except TrackingError as exc:
                messages.warning(
                    request,
                    f"{shipment.shipment_id} registered, but live status could not be fetched: {exc}",
                )
        else:
            messages.success(
                request,
                f"{shipment.shipment_id} registered. Use “Track on {shipment.get_carrier_display()} ↗” to see its live status.",
            )

        # Tracking emails to assigned users + notification emails
        sent, failed = notify_recipients(shipment)
        if sent:
            messages.info(request, f"Tracking email sent to {', '.join(sent)}.")
        if failed:
            messages.error(request, f"Could not send email to: {', '.join(failed)}. Check the email settings.")

        # POST each recipient's email to customerDump and show the response
        results, post_failed = post_customer_dump(
            shipment, shipment.recipients.values_list("email", flat=True)
        )
        for email, records in results:
            awbs = ", ".join(f"{r.get('carrier')} {r.get('awb_number')}" for r in records) or "none"
            messages.info(request, f"customerDump for {email}: {len(records)} shipment(s) – {awbs}")
        if post_failed:
            messages.warning(request, f"customerDump POST failed for: {', '.join(post_failed)}. The shipment is saved.")

        return redirect("shipments")

    
class ShipmentEditView(SuperadminRequiredMixin, View):
    """
    Edit a registered shipment (Superadmins only). Uses the register page.
    - Carrier/AWB changed -> tracking restarts, all assigned users get a new tracking email
    - Users added         -> only the new users get the tracking email
    - Users removed       -> they lose access and stop receiving emails
    """

    template_name = "register_tracking.html"
    DIGITS_ONLY_CARRIERS = {Shipment.Carrier.DHL, Shipment.Carrier.FEDEX}

    def get_shipment(self, shipment_id):
        return get_object_or_404(Shipment.objects.select_related("owner"), shipment_id=shipment_id)

    def assigned_user_ids(self, shipment):
        """Assigned users except the owner (the owner is always kept)."""
        return [
            str(pk) for pk in
            shipment.assignments.exclude(user=shipment.owner).values_list("user_id", flat=True)
        ]

    def get_context(self, shipment, form_data, errors=None, selected_user_ids=None):
        return {
            "is_edit": True,
            "shipment": shipment,
            "carrier_choices": Shipment.Carrier.choices,
            "purpose_choices": Shipment.Purpose.choices,
            "form_data": form_data,
            "errors": errors or {},
            "assignable_users": assignable_users(exclude=shipment.owner),
            "selected_user_ids": [str(pk) for pk in (selected_user_ids or [])],
            "owner_display": shipment.owner.get_full_name() or shipment.owner.username,
            "cancel_url": shipment.get_absolute_url(),
        }

    def clean(self, shipment, data):
        """Same rules as registration; the duplicate check ignores this shipment."""
        errors = {}
        carrier = data.get("carrier", "")
        purpose = data.get("purpose", "")
        awb = data.get("awb", "").replace(" ", "").strip().upper()
        client_reference = data.get("client_reference", "").strip()

        if carrier not in Shipment.Carrier.values:
            errors["carrier"] = ["Choose a valid carrier."]
        if purpose not in Shipment.Purpose.values:
            errors["purpose"] = ["Choose a valid purpose."]

        if not awb:
            errors["awb"] = ["Enter the tracking number."]
        elif not awb.isalnum() or not 9 <= len(awb) <= 35:
            errors["awb"] = ["Tracking number must be 9–35 letters or digits."]
        elif carrier in self.DIGITS_ONLY_CARRIERS and not awb.isdigit():
            errors["awb"] = [f"{Shipment.Carrier(carrier).label} tracking numbers contain digits only."]
        elif Shipment.objects.filter(carrier=carrier, awb=awb).exclude(pk=shipment.pk).exists():
            errors["awb"] = ["This tracking number is already registered for this carrier."]

        if len(client_reference) > 150:
            errors["client_reference"] = ["Client reference must be 150 characters or fewer."]

        cleaned = {
            "carrier": carrier,
            "awb": awb,
            "purpose": purpose,
            "client_reference": client_reference,
        }
        return cleaned, errors

    def user_emails(self, user_ids, active_only=False):
        users = User.objects.filter(pk__in=user_ids).exclude(email="")
        if active_only:
            users = users.filter(is_active=True)
        return {e.strip().lower() for e in users.values_list("email", flat=True)}

    def user_names(self, user_ids):
        return ", ".join(
            u.get_full_name() or u.username for u in User.objects.filter(pk__in=user_ids)
        )

    def get(self, request, shipment_id):
        shipment = self.get_shipment(shipment_id)
        form_data = {
            "carrier": shipment.carrier,
            "awb": shipment.awb,
            "purpose": shipment.purpose,
            "client_reference": shipment.client_reference,
        }
        return render(
            request, self.template_name,
            self.get_context(shipment, form_data, selected_user_ids=self.assigned_user_ids(shipment)),
        )

    def post(self, request, shipment_id):
        shipment = self.get_shipment(shipment_id)
        selected_ids = [pk for pk in request.POST.getlist("assigned_users") if pk.isdigit()]
        cleaned, errors = self.clean(shipment, request.POST)

        if errors:
            return render(
                request, self.template_name,
                self.get_context(shipment, request.POST, errors, selected_ids),
                status=400,
            )

        old = {
            "carrier": shipment.carrier,
            "awb": shipment.awb,
            "purpose": shipment.purpose,
            "client_reference": shipment.client_reference,
        }
        old_ids = set(self.assigned_user_ids(shipment))
        new_ids = set(selected_ids)
        added_ids, removed_ids = new_ids - old_ids, old_ids - new_ids
        tracking_changed = cleaned["carrier"] != old["carrier"] or cleaned["awb"] != old["awb"]

        # ---------- What changed (for the Activity tab) ----------
        changes = []
        if cleaned["carrier"] != old["carrier"]:
            changes.append(
                f"Carrier {Shipment.Carrier(old['carrier']).label} → {Shipment.Carrier(cleaned['carrier']).label}"
            )
        if cleaned["awb"] != old["awb"]:
            changes.append(f"AWB {old['awb']} → {cleaned['awb']}")
        if cleaned["purpose"] != old["purpose"]:
            changes.append(
                f"Purpose {Shipment.Purpose(old['purpose']).label} → {Shipment.Purpose(cleaned['purpose']).label}"
            )
        if cleaned["client_reference"] != old["client_reference"]:
            changes.append(
                f"Client reference “{old['client_reference'] or '—'}” → “{cleaned['client_reference'] or '—'}”"
            )
        if added_ids:
            changes.append(f"Users added: {self.user_names(added_ids)}")
        if removed_ids:
            changes.append(f"Users removed: {self.user_names(removed_ids)}")

        if not changes:
            messages.info(request, "No changes to save.")
            return redirect(shipment)

        with transaction.atomic():
            # ---------- Shipment fields ----------
            for field, value in cleaned.items():
                setattr(shipment, field, value)

            if tracking_changed:
                # New AWB: start fresh, the same as a new registration
                shipment.events.filter(kind=ShipmentEvent.Kind.CARRIER_SCAN).delete()
                shipment.apply_initial_state()
                shipment.eta = None
                shipment.carrier_status = ""
                shipment.last_synced_at = None
                shipment.destination = ""
                shipment.last_update_email_at = None
                shipment.delivered_email_sent_at = None
            elif cleaned["purpose"] != old["purpose"] and shipment.communication != Shipment.Communication.HELD:
                shipment.communication = (
                    Shipment.Communication.NOT_REQUIRED
                    if shipment.purpose == Shipment.Purpose.QC_RETURN
                    else Shipment.Communication.RELEASED
                )

            shipment.save()

            # ---------- Assigned users (the owner always stays) ----------
            set_shipment_users(shipment, [str(shipment.owner_id), *selected_ids], assigned_by=request.user)

            # ---------- Email recipients follow the assigned users ----------
            keep_emails = self.user_emails(new_ids, active_only=True)
            drop_emails = self.user_emails(removed_ids) - keep_emails
            if drop_emails:
                shipment.recipients.filter(email__in=drop_emails, is_notification=False).delete()

            for email in keep_emails:
                ShipmentRecipient.objects.get_or_create(shipment=shipment, email=email)

            if tracking_changed:
                # Everyone gets the tracking email again for the new AWB
                shipment.recipients.update(notified_at=None)

            editor = request.user.get_full_name() or request.user.username
            ShipmentEvent.objects.create(
                shipment=shipment,
                kind=ShipmentEvent.Kind.NOTE,
                title="Shipment edited",
                description=f"{editor} changed " + "; ".join(changes) + ".",
            )

        # ---------- Live status for the new AWB ----------
        if tracking_changed:
            if has_live_tracking(shipment.carrier):
                try:
                    sync_shipment(shipment)
                    messages.success(
                        request, f"{shipment.shipment_id} updated. Carrier status: {shipment.carrier_status}"
                    )
                except TrackingError as exc:
                    messages.warning(
                        request, f"{shipment.shipment_id} updated, but live status could not be fetched: {exc}"
                    )
            else:
                messages.success(
                    request,
                    f"{shipment.shipment_id} updated. Use “Track on {shipment.get_carrier_display()} ↗” to see its live status.",
                )
        else:
            messages.success(request, f"{shipment.shipment_id} updated.")

        # ---------- Tracking email: new users, or everyone if the AWB changed ----------
        sent, failed = notify_recipients(shipment)
        if sent:
            messages.info(request, f"Tracking email sent to {', '.join(sent)}.")
        if failed:
            messages.error(request, f"Could not send email to: {', '.join(failed)}. Check the email settings.")

        return redirect(shipment)

# [EDIT] end ---------------------------------------------------------


class TrackingPreviewView(LoginRequiredMixin, View):
    """JSON lookup used by the register form while the user types."""

    def get(self, request):
        carrier = request.GET.get("carrier", "")
        awb = request.GET.get("awb", "").replace(" ", "")

        if not has_live_tracking(carrier):
            return JsonResponse({
                "ok": False,
                "error": "Live preview isn't available for this carrier. The tracking link is saved with the shipment.",
            })

        try:
            result = track(carrier, awb)
        except TrackingError as exc:
            return JsonResponse({"ok": False, "error": str(exc)}, status=502)

        latest = result.events[0] if result.events else None

        return JsonResponse({
            "ok": True,
            "status_label": Shipment.Status(result.status).label if result.status else "Label created",
            "status_text": result.status_text,
            # Carrier's local date (the destination's day), not India time
            "eta": result.eta.strftime("%d %b %Y") if result.eta else None,
            "last_event": latest.description if latest else None,
            "last_location": latest.location if latest else None,
        })


class ShipmentSyncView(LoginRequiredMixin, View):
    """Refresh button on the detail page."""

    def post(self, request, shipment_id):
        shipment = get_object_or_404(visible_shipments(request.user), shipment_id=shipment_id)
        if not has_live_tracking(shipment.carrier):
            messages.info(request, f"Live status for {shipment.get_carrier_display()} is on the carrier's website.")
            return redirect(shipment.tracking_url or shipment)
        
        try:
            sync_shipment(shipment)
            messages.success(request, f"Status refreshed: {shipment.carrier_status}")
        except TrackingError as exc:
            messages.error(request, f"Could not refresh status: {exc}")
            return redirect(shipment)

        # If this refresh released customs, queued emails go out now
        sent, failed = notify_recipients(shipment)
        if sent:
            messages.info(request, f"Tracking email sent to {', '.join(sent)}.")
        if failed:
            messages.error(request, f"Could not send email to: {', '.join(failed)}. Check the email settings.")

        return redirect(shipment)

# ================================================================ Other pages

class AddressesView(LoginRequiredMixin, TemplateView):
    template_name = "addresses.html"


class NotificationsView(LoginRequiredMixin, TemplateView):
    template_name = "notifications.html"


class SettingsView(LoginRequiredMixin, TemplateView):
    template_name = "settings.html"


# ================================================================ REST API

class ShipmentListCreateAPIView(generics.ListCreateAPIView):
    queryset = Shipment.objects.select_related("owner").prefetch_related("recipients")
    serializer_class = ShipmentSerializer
    permission_classes = [permissions.IsAuthenticated]

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        shipment = serializer.save(owner=request.user)

        # 1. Live carrier status
        sync_error = None
        try:
            sync_shipment(shipment)
        except TrackingError as exc:
            sync_error = str(exc)

        # 2. First tracking email
        sent, failed = notify_recipients(shipment)
        has_recipients = shipment.recipients.exists()

        if sent and not failed:
            email_status, message = "sent", f"Tracking email sent to {len(sent)} recipient(s)."
        elif sent and failed:
            email_status, message = "partial", "Some emails could not be sent. Check the email settings."
        elif failed:
            email_status, message = "failed", "No emails could be sent. Check the email settings."
        elif has_recipients and shipment.communication == Shipment.Communication.HELD:
            email_status, message = "queued", "Export is held for customs. Emails will be sent automatically after clearance."
        else:
            email_status, message = "no_recipients", "No email recipients were provided."

        data = self.get_serializer(shipment).data
        data["email"] = {
            "status": email_status,
            "sent": sent,
            "failed": failed,
            "message": message,
        }
        data["sync_error"] = sync_error

        return Response(data, status=201)


class ShipmentDetailAPIView(generics.RetrieveUpdateDestroyAPIView):
    queryset = Shipment.objects.select_related("owner")
    serializer_class = ShipmentSerializer
    permission_classes = [permissions.IsAuthenticated]


EMAIL_ACTIONS = {
    "first": notify_recipients,             # first tracking email (skipped while customs hold is on)
    "status_update": send_status_update,    # the 2-day update
    "delivered": send_delivered_email,      # final delivered email (sent once)
}


class ShipmentEmailsAPIView(APIView):
    """
    GET  → recipients, schedule dates and email log for one shipment.
    POST → send one email type now (staff only), body: {"type": "first" | "status_update" | "delivered"}
    """

    def get_permissions(self):
        if self.request.method == "POST":
            return [permissions.IsAdminUser()]
        return [permissions.IsAuthenticated()]

    def summary(self, shipment):
        return {
            "id": shipment.id,
            "shipment_id": shipment.shipment_id,
            "status": shipment.status,
            "communication": shipment.communication,
            "last_update_email_at": shipment.last_update_email_at,
            "delivered_email_sent_at": shipment.delivered_email_sent_at,
            "recipients": [
                {"email": r.email, "notified_at": r.notified_at}
                for r in shipment.recipients.all()
            ],
            "email_log": [
                {"title": e.title, "to": e.description, "at": e.occurred_at}
                for e in shipment.events.filter(kind=ShipmentEvent.Kind.EMAIL_SENT)
            ],
        }

    def get(self, request, pk):
        shipment = get_object_or_404(Shipment, pk=pk)
        return Response(self.summary(shipment))

    def post(self, request, pk):
        shipment = get_object_or_404(Shipment, pk=pk)
        email_type = request.data.get("type")
        action = EMAIL_ACTIONS.get(email_type)

        if not action:
            return Response(
                {"error": "type must be one of: first, status_update, delivered"},
                status=400,
            )

        sent, failed = action(shipment)
        shipment.refresh_from_db()

        data = self.summary(shipment)
        data.update({"type": email_type, "sent": sent, "failed": failed})

        if not sent and not failed:
            data["note"] = (
                "Nothing was sent. The shipment may be on customs hold, recipients may already "
                "have this email, or (for status_update) the first email was sent less than 1 hour ago."
            )

        return Response(data, status=207 if failed else 200)


# ================================================================ Customer API
@api_view(["POST"])
@authentication_classes([])                       # no login / CSRF needed
@permission_classes([permissions.AllowAny])
def customer_dump(request):
    """
    POST /customerDump
    Body:     {"email": "customer@example.com"}
    Response: {"status": "success", "data": [{awb_number, carrier, shipping_reference, client_name}]}

    Superadmin email -> all shipments
    User email       -> only the shipments assigned to that user
    Unknown/inactive -> empty list
    """
    email = str(request.data.get("email", "")).strip().lower()

    if not email:
        return Response({"status": "error", "message": "email is required"}, status=400)

    user = User.objects.filter(email__iexact=email, is_active=True).first()

    if user is None:
        shipments = Shipment.objects.none()
    elif is_superadmin(user):
        shipments = Shipment.objects.all()
    else:
        shipments = Shipment.objects.filter(assignments__user=user).distinct()

    shipments = shipments.select_related("owner").order_by("-created_at")

    data = []
    for shipment in shipments:
        data.append({
            "awb_number": shipment.awb,
            "carrier": shipment.get_carrier_display(),
            "shipping_reference": shipment.shipment_id,
            "client_name": shipment.client_reference,
        })

    return Response({"status": "success", "data": data})