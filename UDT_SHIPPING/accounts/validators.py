import re

from django.core.exceptions import ValidationError


class PasswordRuleValidator:
    """Min length + at least 1 digit + at least 1 special character."""

    def __init__(self, min_length=3):
        self.min_length = min_length

    def validate(self, password, user=None):
        errors = []

        if len(password) < self.min_length:
            errors.append(ValidationError(
                f"Password must be at least {self.min_length} characters.",
                code="password_too_short",
            ))

        if not re.search(r"\d", password):
            errors.append(ValidationError(
                "Password must contain at least 1 digit (0–9).",
                code="password_no_digit",
            ))

        if not re.search(r"[^A-Za-z0-9\s]", password):
            errors.append(ValidationError(
                "Password must contain at least 1 special character (e.g. @ # $ % ! & *).",
                code="password_no_special",
            ))

        if errors:
            raise ValidationError(errors)

    def get_help_text(self):
        return (
            f"At least {self.min_length} characters, including 1 digit (0–9) "
            f"and 1 special character (e.g. @ # $ % ! & *)."
        )