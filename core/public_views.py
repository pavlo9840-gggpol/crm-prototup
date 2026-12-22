import hashlib
import hmac
import json
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST
from django.contrib import messages
from django.shortcuts import redirect

from .models import LicenseActivation, PaymentRecord, PublicPage, PublicPlan


@require_GET
def public_home(request):
    pages = PublicPage.objects.filter(is_published=True).order_by("sort_order", "slug")
    plans = PublicPlan.objects.filter(is_available=True).order_by("sort_order", "name")
    return render(request, "core/public_home.html", {"pages": pages, "plans": plans})


@require_GET
def public_page(request, slug):
    page = PublicPage.objects.filter(slug=slug, is_published=True).first()
    if page is None:
        return render(request, "404.html", {"request_path": request.path}, status=404)
    plans = PublicPlan.objects.filter(is_available=True).order_by("sort_order", "name")
    return render(request, "core/public_page.html", {"page": page, "plans": plans})


@login_required
def publisher_totp_setup(request):
    if not request.user.is_superuser:
        return HttpResponse("Forbidden", status=403)
    from django_otp.plugins.otp_totp.models import TOTPDevice

    device = TOTPDevice.objects.filter(user=request.user, name="Kramo publisher").first()
    if request.method == "POST":
        code = request.POST.get("code", "").strip()
        if device is None:
            device = TOTPDevice.objects.create(user=request.user, name="Kramo publisher", confirmed=False)
        if device.verify_token(code):
            device.confirmed = True
            device.save(update_fields=["confirmed"])
            messages.success(request, "Двофакторну перевірку видавця увімкнено.")
            return redirect("/publisher/")
        messages.error(request, "Код TOTP неправильний або прострочений.")
    if device is None:
        device = TOTPDevice.objects.create(user=request.user, name="Kramo publisher", confirmed=False)
    return render(request, "core/publisher_totp_setup.html", {
        "device": device,
        "provisioning_uri": getattr(device, "config_url", ""),
    })


@login_required
@require_GET
def customer_account(request):
    activation = LicenseActivation.objects.filter(pk=1).first()
    payments = PaymentRecord.objects.filter(customer_name=request.user.get_full_name() or request.user.username)
    return render(request, "core/customer_account.html", {
        "activation": activation,
        "payments": payments,
    })


@csrf_exempt
@require_POST
def payment_webhook(request):
    secret = getattr(settings, "KRAMO_PAYMENT_WEBHOOK_SECRET", "")
    supplied = request.headers.get("X-Kramo-Signature", "")
    if not secret:
        return JsonResponse({"ok": False, "error": "payment_webhook_not_configured"}, status=503)
    expected = hmac.new(secret.encode("utf-8"), request.body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(supplied.lower(), expected):
        return JsonResponse({"ok": False, "error": "invalid_signature"}, status=401)
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return JsonResponse({"ok": False, "error": "invalid_json"}, status=400)
    provider = str(payload.get("provider", "")).strip()[:50]
    external_id = str(payload.get("transaction_id", payload.get("external_id", ""))).strip()[:150]
    status = str(payload.get("status", "")).strip().lower()
    if not provider or not external_id:
        return JsonResponse({"ok": False, "error": "missing_provider_or_transaction_id"}, status=400)
    if status not in {"pending", "paid", "failed", "refunded"}:
        return JsonResponse({"ok": False, "error": "invalid_status"}, status=400)
    try:
        amount = Decimal(str(payload.get("amount", "0")))
    except (InvalidOperation, TypeError, ValueError):
        return JsonResponse({"ok": False, "error": "invalid_amount"}, status=400)
    if amount < 0:
        return JsonResponse({"ok": False, "error": "invalid_amount"}, status=400)
    payload_hash = hashlib.sha256(request.body).hexdigest()
    record, created = PaymentRecord.objects.get_or_create(
        provider=provider,
        external_id=external_id,
        defaults={
            "license_id": str(payload.get("license_id", ""))[:80],
            "customer_name": str(payload.get("customer_name", ""))[:200],
            "amount": amount,
            "currency": str(payload.get("currency", "UAH"))[:10],
            "status": status,
            "payload_hash": payload_hash,
            "processed_at": timezone.now() if status != "pending" else None,
        },
    )
    if not created:
        record.status = status
        record.payload_hash = payload_hash
        record.processed_at = timezone.now() if status != "pending" else None
        record.save(update_fields=["status", "payload_hash", "processed_at"])
    return JsonResponse({"ok": True, "created": created, "transaction_id": external_id})
