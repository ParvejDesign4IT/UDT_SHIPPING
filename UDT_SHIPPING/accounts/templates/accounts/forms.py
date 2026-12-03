from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import UserCreationForm

from .roles import ROLE_CHOICES, SUPERADMIN, USER, get_role, set_role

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
    role = forms.ChoiceField(choices=ROLE_CHOICES)

    class Meta:
        model = User
        fields = ("username", "first_name", "last_name", "email", "is_active")
        labels = {"is_active": "Active (can log in)"}
        help_texts = {"username": "Used to log in. Letters, digits and @/./+/-/_ only."}

    def __init__(self, *args, current_user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.current_user = current_user
        self.fields["role"].initial = get_role(self.instance)
        self.order_fields(["username", "first_name", "last_name", "email", "role", "is_active"])

    def clean_username(self):
        username = self.cleaned_data["username"].strip()
        taken = User.objects.filter(username__iexact=username).exclude(pk=self.instance.pk)
        if taken.exists():
            raise forms.ValidationError("This username is already taken.")
        return username

    def clean_email(self):
        email = (self.cleaned_data.get("email") or "").strip().lower()
        if email and User.objects.filter(email__iexact=email).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("A user with this email already exists.")
        return email

    def clean(self):
        cleaned = super().clean()
        if self.current_user and self.instance.pk == self.current_user.pk:
            if cleaned.get("role") != SUPERADMIN:
                self.add_error("role", "You can't remove your own Superadmin role.")
            if not cleaned.get("is_active"):
                self.add_error("is_active", "You can't deactivate your own account.")
        return cleaned

    def save(self, commit=True):
        user = super().save(commit=False)
        role = self.cleaned_data["role"]
        user.is_staff = role == SUPERADMIN
        if role == USER:
            user.is_superuser = False
        if commit:
            user.save()
            set_role(user, role)
        return user