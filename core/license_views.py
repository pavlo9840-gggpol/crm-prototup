from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.utils import timezone

from .licensing import LicenseError, get_installation_id, verify_license_token
from .models import StaffMembership, LicenseActivation


@login_required
def activate_license(request):
    membership = getattr(request, "staff_membership", None)
    if request.company is None:
        raise PermissionDenied
    if not request.user.is_superuser and not (
        membership and membership.role in ("owner", "admin")
    ):
        raise PermissionDenied

    current = LicenseActivation.objects.filter(pk=1).first()
    beta_token = getattr(settings, "KRAMO_BETA_LICENSE_TOKEN", "")
    auto_beta = request.method == "GET" and current is None and bool(beta_token)
    token = beta_token if auto_beta else (
        request.POST.get("license_key", "") if request.method == "POST" else ""
    )

    if token:
        try:
            installation_id = get_installation_id()
            claims = verify_license_token(token, expected_installation_id=installation_id)
            active_users = StaffMembership.objects.filter(
                company=request.company, is_active=True
            ).values("user_id").distinct().count()
            if active_users > claims["max_users"]:
                raise LicenseError(
                    f"У ліцензії дозволено {claims['max_users']} користувач(ів), "
                    f"а в магазині активних облікових записів: {active_users}."
                )
        except LicenseError as exc:
            messages.error(request, str(exc))
        else:
            # The model's auto_now_add timestamp is the durable first-use marker.
            # Re-submitting the same beta token cannot extend that timestamp.
            trial_days = claims.get("trial_days")
            # Persist a first-activation timestamp for every license. Beta
            # expiry is calculated from this exact stored value, not a second
            # clock read performed by the model during INSERT.
            activated_at = current.activated_at if current else timezone.now()
            expires_at = (
                activated_at + timedelta(days=trial_days)
                if trial_days else claims["expires_at"]
            )
            LicenseActivation.objects.update_or_create(
                pk=1,
                defaults={
                    "token": token.strip(),
                    "license_id": claims["license_id"],
                    "plan": claims["plan"],
                    "issued_at": claims["issued_at"],
                    "expires_at": expires_at,
                    "activated_at": activated_at,
                    "license_type": "beta_trial" if trial_days else "standard",
                    "trial_days": trial_days or 0,
                    "max_users": claims["max_users"],
                    "max_workstations": claims["max_workstations"],
                    "features": claims["features"],
                },
            )
            messages.success(
                request,
                "Бета-ліцензію Kramo активовано на 20 днів від першого запуску."
                if trial_days else "Ліцензію Kramo успішно активовано.",
            )
            return redirect("dashboard")

    return render(request, "core/license_activation.html", {
        "activation": current,
        "today": timezone.localdate(),
        "installation_id": get_installation_id(),
        "beta_trial": auto_beta,
    })
