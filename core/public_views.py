import hashlib
import hmac
import json
import uuid
from decimal import Decimal, InvalidOperation

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.validators import MinValueValidator
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .models import LicenseActivation, PaymentRecord, PublicPage, PublicPlan, PublisherInquiry


class DonationRequestForm(forms.Form):
    customer_name = forms.CharField(label="Ім'я або назва магазину", max_length=200)
    customer_email = forms.EmailField(label="Email для зв'язку", max_length=254)
    amount = forms.DecimalField(
        label="Сума одноразового донату, грн",
        max_digits=12,
        decimal_places=2,
        initial=Decimal("1.00"),
    )
    consent = forms.BooleanField(
        label="Погоджуюся на обробку контактних даних для заявки відповідно до Політики конфіденційності.",
        required=True,
    )

    def __init__(self, *args, minimum=Decimal("1.00"), **kwargs):
        super().__init__(*args, **kwargs)
        amount_field = self.fields["amount"]
        amount_field.min_value = minimum
        amount_field.validators.append(MinValueValidator(minimum))
        amount_field.initial = minimum
        amount_field.widget.attrs["min"] = str(minimum)
        amount_field.help_text = f"Мінімум: {minimum:.2f} грн. Більшу суму можна вказати самостійно."


class InstallationIdForm(forms.Form):
    installation_id = forms.UUIDField(label="Код інсталяції")


class PublisherInquiryForm(forms.Form):
    CATEGORIES = PublisherInquiry.CATEGORIES
    customer_name = forms.CharField(label="Ваше ім'я", max_length=200)
    customer_email = forms.EmailField(label="Email", max_length=254)
    category = forms.ChoiceField(label="Тема", choices=CATEGORIES)
    subject = forms.CharField(label="Коротко", max_length=200)
    message = forms.CharField(label="Повідомлення", max_length=5000, widget=forms.Textarea(attrs={"rows": 6}))
    consent = forms.BooleanField(
        label="Погоджуюся на обробку контактних даних для відповіді на це звернення.",
        required=True,
    )
    website = forms.CharField(required=False, widget=forms.HiddenInput, max_length=100)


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


def _publisher_commerce_enabled():
    return bool(getattr(settings, "KRAMO_LICENSE_PUBLISHER_ENABLED", False))


@require_GET
def public_page(request, slug):
    if not _publisher_commerce_enabled():
        raise Http404
    page = get_object_or_404(PublicPage, slug=slug, is_published=True)
    return render(request, "core/public_page.html", {"page": page})


@require_http_methods(["GET", "POST"])
def publisher_inquiry(request):
    if not _publisher_commerce_enabled():
        raise Http404
    privacy_page = PublicPage.objects.filter(slug="privacy", is_published=True).first()
    if privacy_page is None or not privacy_page.content.strip():
        return render(request, "core/public_contact.html", {
            "unavailable": "Форма звернень буде доступна після публікації політики конфіденційності.",
        }, status=503)
    form = PublisherInquiryForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        if data["website"]:
            return HttpResponse("Некоректна заявка.", status=400)
        inquiry = PublisherInquiry.objects.create(
            customer_name=data["customer_name"].strip(),
            customer_email=data["customer_email"].strip().lower(),
            category=data["category"],
            subject=data["subject"].strip(),
            message=data["message"].strip(),
            consent_version="contact-v1",
            consent_at=timezone.now(),
        )
        return render(request, "core/public_contact.html", {"submitted": True, "reference": inquiry.request_token})
    return render(request, "core/public_contact.html", {"form": form})


@require_http_methods(["GET", "POST"])
def donation_request(request):
    if not _publisher_commerce_enabled():
        raise Http404
    plan = PublicPlan.objects.filter(
        code="start", billing_type="donation", is_available=True
    ).first()
    if plan is None:
        return render(request, "core/public_purchase.html", {
            "unavailable": "Прийом заявок на базову версію тимчасово недоступний.",
        }, status=503)
    if not plan.payment_instructions.strip() or not plan.download_url.startswith("https://"):
        return render(request, "core/public_purchase.html", {
            "unavailable": "Заявки будуть доступні після налаштування реквізитів і HTTPS-посилання на актуальний інсталятор.",
        }, status=503)
    privacy_page = PublicPage.objects.filter(slug="privacy", is_published=True).first()
    if privacy_page is None or not privacy_page.content.strip():
        return render(request, "core/public_purchase.html", {
            "unavailable": "Заявки будуть доступні після публікації політики конфіденційності.",
        }, status=503)

    form = DonationRequestForm(request.POST or None, minimum=plan.donation_minimum)
    if request.method == "POST" and form.is_valid():
        token = uuid.uuid4()
        customer_name = form.cleaned_data["customer_name"].strip()
        customer_email = form.cleaned_data["customer_email"].strip().lower()
        amount = form.cleaned_data["amount"]
        payload = json.dumps(
            {
                "provider": "manual",
                "request_token": str(token),
                "customer_email": customer_email,
                "amount": str(amount),
                "currency": "UAH",
                "plan_code": plan.code,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        PaymentRecord.objects.create(
            provider="manual",
            external_id=f"manual-{token.hex}",
            request_token=token,
            customer_name=customer_name,
            customer_email=customer_email,
            plan_code=plan.code,
            payment_instructions=plan.payment_instructions,
            consent_version="purchase-v1",
            consent_at=timezone.now(),
            amount=amount,
            currency="UAH",
            status="pending",
            payload_hash=hashlib.sha256(payload).hexdigest(),
        )
        return redirect("donation_status", token=token)
    return render(request, "core/public_purchase.html", {
        "form": form,
        "plan": plan,
        "minimum": plan.donation_minimum,
    })


@require_http_methods(["GET", "POST"])
def donation_status(request, token):
    if not _publisher_commerce_enabled():
        raise Http404
    payment = get_object_or_404(
        PaymentRecord.objects.filter(provider="manual"),
        request_token=token,
    )
    plan = PublicPlan.objects.filter(code=payment.plan_code).first()
    form = None
    if request.method == "POST":
        if payment.status != "paid":
            return HttpResponse("Оплату ще не підтверджено.", status=409)
        form = InstallationIdForm(request.POST)
        if form.is_valid():
            installation_id = form.cleaned_data["installation_id"]
            if payment.installation_id and payment.installation_id != installation_id:
                form.add_error("installation_id", "Код інсталяції вже зафіксовано. Зверніться до підтримки для виправлення.")
            elif payment.license_token:
                form.add_error("installation_id", "Ключ для цієї заявки вже видано.")
            else:
                payment.installation_id = installation_id
                payment.save(update_fields=["installation_id"])
                messages.success(request, "Код інсталяції збережено. Адміністратор зможе підготувати ліцензійний ключ.")
                return redirect("donation_status", token=payment.request_token)
    response = render(request, "core/public_purchase.html", {
        "payment": payment,
        "plan": plan,
        "installation_form": form or (InstallationIdForm() if payment.status == "paid" and not payment.license_token else None),
        "download_url": plan.download_url if payment.status == "paid" and plan and plan.download_url.startswith("https://") else "",
    })
    response["Cache-Control"] = "private, no-store"
    response["Referrer-Policy"] = "no-referrer"
    return response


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
