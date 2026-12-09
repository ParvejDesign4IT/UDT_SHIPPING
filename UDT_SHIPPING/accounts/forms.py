from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import UserCreationForm

from .roles import ROLE_CHOICES, SUPERADMIN, USER, set_role

User = get_user_model()


class RegisterUserForm(UserCreationForm):
    role = forms.ChoiceField(choices=ROLE_CHOICES, initial=USER)

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "first_name", "last_name", "email")

    field_order = ["username", "first_name", "last_name", "email", "role", "password1", "password2"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["email"].required = True

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("A user with this email already exists.")
        return email

    def save(self, commit=True):
        user = super().save(commit=False)
        role = self.cleaned_data["role"]
        user.is_staff = role == SUPERADMIN          # Superadmins can open /admin/
        if commit:
            user.save()
            set_role(user, role)
        return user


class EditUserForm(forms.ModelForm):
    """Edit details only. The role is set at registration and is not changed here."""

    class Meta:
        model = User
        fields = ("username", "first_name", "last_name", "email", "is_active")
        labels = {"is_active": "Active (can log in)"}

    def __init__(self, *args, current_user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.current_user = current_user
        self.fields["email"].required = True
        self.order_fields(["username", "first_name", "last_name", "email", "is_active"])

    def clean(self):
        cleaned = super().clean()
        others = User.objects.exclude(pk=self.instance.pk)

        username = (cleaned.get("username") or "").strip()
        if username and others.filter(username__iexact=username).exists():
            self.add_error("username", "A user with this username already exists.")

        email = (cleaned.get("email") or "").strip().lower()
        if email:
            cleaned["email"] = email
            if others.filter(email__iexact=email).exists():
                self.add_error("email", "A user with this email already exists.")

        if self.current_user and self.instance.pk == self.current_user.pk:
            if not cleaned.get("is_active"):
                self.add_error("is_active", "You can't deactivate your own account.")
        return cleaned

    def save(self, commit=True):
        user = super().save(commit=False)          # role, is_staff, is_superuser stay unchanged
        if commit:
            user.save()
        return user