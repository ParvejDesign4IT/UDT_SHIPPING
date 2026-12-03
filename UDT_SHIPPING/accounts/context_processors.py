from .roles import get_role, is_superadmin


def roles(request):
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return {"is_superadmin": False, "user_role": ""}
    return {"is_superadmin": is_superadmin(user), "user_role": get_role(user)}