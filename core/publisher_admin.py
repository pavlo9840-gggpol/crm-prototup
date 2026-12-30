from django import forms
from django.conf import settings
from django.contrib import admin, messages
from django.contrib.admin import AdminSite
from datetime import timedelta
from types import SimpleNamespace

from django.utils import timezone

from .license_entitlements import FEATURE_LABELS, TEMPORARILY_DISABLED_FEATURES
from .license_issuer import LicenseIssuanceError, issue_license_token, signing_configuration_ready
from .models import PaymentRecord, PublicPage, PublicPlan, PublisherInquiry, PublisherLicense


class PublisherLicenseForm(forms.ModelForm):
    features = forms.MultipleChoiceField(
        label="Додаткові модулі",
        choices=sorted((key, label) for key, label in FEATURE_LABELS.items() if key not in TEMPORARILY_DISABLED_FEATURES),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text="Модулі додаються до можливостей вибраного тарифу.",
    )

    class Meta:
        model = PublisherLicense
        fields = (
            "customer_name", "installation_id", "plan", "license_type", "trial_days", "expires_at",
            "max_users", "max_workstations", "features", "notes",
        )

    def clean_features(self):
        return sorted(set(self.cleaned_data.get("features") or []))

    def clean(self):
        cleaned = super().clean()
        plan = cleaned.get("plan")
        if plan:
            from .license_entitlements import PLAN_LIMITS
            limits = PLAN_LIMITS[plan]
            for field in ("max_users", "max_workstations"):
                value = cleaned.get(field)
                if value is not None and value > limits[field]:
                    self.add_error(field, f"Ліміт тарифу {plan.upper()} — {limits[field]}.")
            if plan == "pro" and not PublicPlan.objects.filter(
                code="pro", is_available=True, release_approved=True,
                billing_type="monthly", price_monthly__gt=0
            ).exists():
                self.add_error("plan", "Тариф PRO не можна видавати, доки його не відкрито для продажу.")
        license_type = cleaned.get("license_type")
        trial_days = cleaned.get("trial_days")
        if license_type == "beta_trial":
            if trial_days != 20:
                self.add_error("trial_days", "Бета-тест Kramo триває рівно 20 днів.")
        expires_at = cleaned.get("expires_at")
        if license_type != "beta_trial" and expires_at:
            if expires_at <= timezone.now():
                self.add_error("expires_at", "Дата завершення має бути в майбутньому.")
            elif expires_at > timezone.now() + timedelta(days=3650):
                self.add_error("expires_at", "Строк ліцензії не може перевищувати 10 років.")
        if not self.instance.pk and not self.errors:
            candidate = SimpleNamespace(
                license_id=self.instance.license_id,
                customer_name=cleaned.get("customer_name"),
                installation_id=cleaned.get("installation_id"),
                plan=cleaned.get("plan"),
                expires_at=expires_at,
                max_users=cleaned.get("max_users"),
                max_workstations=cleaned.get("max_workstations"),
                features=cleaned.get("features") or [],
                license_type=license_type,
                trial_days=trial_days,
            )
            try:
                self._issued_token = issue_license_token(candidate)
            except (LicenseIssuanceError, OSError, ValueError) as exc:
                self.add_error(None, str(exc))
        return cleaned


class PublisherLicenseAdmin(admin.ModelAdmin):
    form = PublisherLicenseForm
    list_display = (
        "customer_name", "license_id", "plan", "license_type", "status",
        "expires_at", "max_users", "max_workstations", "created_at",
    )
    list_filter = ("plan", "license_type", "status", "expires_at")
    search_fields = ("customer_name", "license_id", "installation_id")
    ordering = ("-created_at",)
    date_hierarchy = "created_at"
    fields = (
        "customer_name", "installation_id", "plan", "license_type", "trial_days",
        "status", "first_activated_at", "expires_at",
        "max_users", "max_workstations", "features", "notes",
        "license_id", "issued_at", "created_by", "created_at", "token",
    )
    readonly_fields = ("license_id", "issued_at", "created_by", "created_at", "token")
    save_on_top = True

    def has_module_permission(self, request):
        return bool(settings.KRAMO_LICENSE_PUBLISHER_ENABLED and request.user.is_superuser)

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_add_permission(self, request):
        return self.has_module_permission(request) and signing_configuration_ready()

    def has_change_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_delete_permission(self, request, obj=None):
        return False

    def get_changeform_initial_data(self, request):
        initial = super().get_changeform_initial_data(request)
        if not initial.get("expires_at"):
            plan = PublicPlan.objects.filter(code=initial.get("plan", "start")).first()
            if plan:
                initial["expires_at"] = timezone.now() + timedelta(days=plan.license_duration_days)
        return initial

    def get_readonly_fields(self, request, obj=None):
        if obj:
            return tuple(field.name for field in self.model._meta.fields if field.name != "notes")
        return self.readonly_fields

    def save_model(self, request, obj, form, change):
        if change:
            # Issued claims and token are immutable. Only internal notes can change.
            return super().save_model(request, obj, form, change)
        if not getattr(form, "_issued_token", ""):
            raise LicenseIssuanceError("Ключ не був підписаний. Перевірте конфігурацію видавця.")
        obj.issued_at = timezone.now()
        obj.created_by = request.user
        obj.token = form._issued_token
        super().save_model(request, obj, form, change)

    def response_add(self, request, obj, post_url_continue=None):
        self.message_user(
            request,
            "Підписаний ключ створено. Скопіюйте його з поля «Підписаний ключ» і передайте клієнту.",
            level=messages.SUCCESS,
        )
        return super().response_add(request, obj, post_url_continue)


class PublicPlanForm(forms.ModelForm):
    class Meta:
        model = PublicPlan
        fields = "__all__"

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("code") == "pro" and cleaned.get("is_available"):
            if not cleaned.get("release_approved"):
                self.add_error(
                    "release_approved",
                    "PRO можна відкрити лише після перевірки маркетплейсів та повного функціоналу.",
                )
            if cleaned.get("billing_type") != "monthly" or not cleaned.get("price_monthly"):
                self.add_error("price_monthly", "Для продажу PRO задайте місячну ціну.")
        return cleaned

    def clean_download_url(self):
        url = self.cleaned_data.get("download_url", "").strip()
        if url and not url.startswith("https://"):
            raise forms.ValidationError("Посилання на інсталятор має використовувати HTTPS.")
        return url


class PublicPlanAdmin(admin.ModelAdmin):
    form = PublicPlanForm
    list_display = (
        "name", "code", "billing_type", "donation_minimum", "price_monthly",
        "license_duration_days", "max_users", "max_workstations", "release_approved", "is_available",
    )
    list_filter = ("billing_type", "is_available")
    search_fields = ("name", "code")
    ordering = ("sort_order", "name")
    fields = (
        "name", "code", "billing_type", "donation_minimum", "license_duration_days",
        "price_monthly", "price_yearly", "features", "max_users", "max_workstations",
        "payment_instructions", "download_url", "release_approved", "is_available", "sort_order",
    )

    def has_module_permission(self, request):
        return bool(settings.KRAMO_LICENSE_PUBLISHER_ENABLED and request.user.is_superuser)

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_add_permission(self, request):
        return self.has_module_permission(request)

    def has_change_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_delete_permission(self, request, obj=None):
        return False


class PublicPageAdmin(admin.ModelAdmin):
    list_display = ("title", "slug", "is_published", "sort_order", "updated_at")
    list_editable = ("is_published", "sort_order")
    search_fields = ("title", "slug", "summary")
    ordering = ("sort_order", "slug")
    fields = ("title", "slug", "summary", "content", "is_published", "sort_order", "updated_at")
    readonly_fields = ("updated_at",)

    def has_module_permission(self, request):
        return bool(settings.KRAMO_LICENSE_PUBLISHER_ENABLED and request.user.is_superuser)

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_add_permission(self, request):
        return self.has_module_permission(request)

    def has_change_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_delete_permission(self, request, obj=None):
        return False


class PaymentRecordAdminForm(forms.ModelForm):
    class Meta:
        model = PaymentRecord
        fields = "__all__"

    def clean(self):
        cleaned = super().clean()
        if not self.instance.pk:
            return cleaned
        previous = PaymentRecord.objects.get(pk=self.instance.pk)
        status = cleaned.get("status")
        if status != previous.status:
            if previous.provider != "manual":
                self.add_error("status", "Статус платежу провайдера змінюється лише підписаним webhook.")
            else:
                allowed = {
                    "pending": {"paid", "failed"},
                    "paid": {"refunded"},
                    "failed": set(),
                    "refunded": set(),
                }
                if status not in allowed.get(previous.status, set()):
                    self.add_error("status", "Недозволений перехід статусу ручного платежу.")
                if status == "paid":
                    plan = PublicPlan.objects.filter(code=previous.plan_code).first()
                    if plan is None or previous.amount < plan.donation_minimum:
                        self.add_error("status", "Сума ручного платежу нижча за актуальний мінімальний донат.")
        if cleaned.get("license_token") and not cleaned.get("installation_id"):
            self.add_error("installation_id", "Для видачі ключа спершу вкажіть код інсталяції.")
        token = cleaned.get("license_token")
        if token:
            license_record = PublisherLicense.objects.filter(token=token).first()
            if (
                license_record is None
                or str(license_record.installation_id) != str(cleaned.get("installation_id"))
                or license_record.plan != "start"
                or license_record.status not in {"issued", "active"}
                or license_record.expires_at <= timezone.now()
            ):
                self.add_error("license_token", "Ключ не відповідає цій інсталяції або не є активною базовою ліцензією.")
            else:
                cleaned["license_id"] = str(license_record.license_id)
        return cleaned


class PaymentRecordAdmin(admin.ModelAdmin):
    form = PaymentRecordAdminForm
    list_display = (
        "created_at", "customer_name", "customer_email", "plan_code",
        "amount", "currency", "provider", "status", "reviewed_at",
    )
    list_filter = ("provider", "status", "currency", "plan_code")
    search_fields = ("customer_name", "customer_email", "external_id", "license_id")
    ordering = ("-created_at",)
    date_hierarchy = "created_at"
    fields = (
        "provider", "external_id", "request_token", "customer_name", "customer_email",
        "plan_code", "amount", "currency", "status", "payment_instructions",
        "consent_version", "consent_at",
        "installation_id", "license_id", "license_token", "admin_notes",
        "reviewed_by", "reviewed_at", "payload_hash", "processed_at", "created_at",
    )
    readonly_fields = (
        "provider", "external_id", "request_token", "customer_name", "customer_email",
        "plan_code", "amount", "currency", "payment_instructions", "reviewed_by",
        "consent_version", "consent_at", "reviewed_at", "payload_hash", "processed_at", "created_at",
    )

    def has_module_permission(self, request):
        return bool(settings.KRAMO_LICENSE_PUBLISHER_ENABLED and request.user.is_superuser)

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_delete_permission(self, request, obj=None):
        return False

    def get_readonly_fields(self, request, obj=None):
        readonly = list(self.readonly_fields)
        if obj is None or obj.provider != "manual":
            readonly.extend(("status", "installation_id", "license_id", "license_token"))
        else:
            if obj.status not in {"pending", "paid"}:
                readonly.extend(("status", "installation_id", "license_id", "license_token"))
            elif obj.status == "pending":
                readonly.extend(("installation_id", "license_id", "license_token"))
            elif obj.license_token:
                readonly.append("installation_id")
        return tuple(readonly)

    def save_model(self, request, obj, form, change):
        if change:
            previous = PaymentRecord.objects.get(pk=obj.pk)
            now = timezone.now()
            if previous.provider == "manual" and obj.status != previous.status:
                obj.processed_at = now
            obj.reviewed_by = request.user
            obj.reviewed_at = now
        super().save_model(request, obj, form, change)


class PublisherInquiryAdmin(admin.ModelAdmin):
    list_display = (
        "created_at", "customer_name", "customer_email", "category", "subject",
        "status", "handled_by", "handled_at",
    )
    list_filter = ("category", "status", "created_at")
    search_fields = ("customer_name", "customer_email", "subject", "message")
    ordering = ("-created_at",)
    date_hierarchy = "created_at"
    fields = (
        "request_token", "customer_name", "customer_email", "category", "subject",
        "message", "consent_version", "consent_at", "status", "admin_notes",
        "handled_by", "handled_at", "created_at", "updated_at",
    )
    readonly_fields = (
        "request_token", "customer_name", "customer_email", "category", "subject",
        "message", "consent_version", "consent_at", "handled_by", "handled_at",
        "created_at", "updated_at",
    )

    def has_module_permission(self, request):
        return bool(settings.KRAMO_LICENSE_PUBLISHER_ENABLED and request.user.is_superuser)

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        if change:
            obj.handled_by = request.user
            obj.handled_at = timezone.now()
        super().save_model(request, obj, form, change)


class KramoPublisherAdminSite(AdminSite):
    site_header = "Kramo — адмін-панель видавця"
    site_title = "Kramo Publisher"
    index_title = "Тарифи, платежі, сайт, підтримка та ліцензії"

    def has_permission(self, request):
        return bool(
            settings.KRAMO_LICENSE_PUBLISHER_ENABLED
            and request.user.is_active
            and request.user.is_superuser
            and getattr(request.user, "is_verified", lambda: False)()
        )


publisher_admin_site = KramoPublisherAdminSite(name="kramo_publisher")
publisher_admin_site.register(PublisherLicense, PublisherLicenseAdmin)
publisher_admin_site.register(PublicPlan, PublicPlanAdmin)
publisher_admin_site.register(PublicPage, PublicPageAdmin)
publisher_admin_site.register(PaymentRecord, PaymentRecordAdmin)
publisher_admin_site.register(PublisherInquiry, PublisherInquiryAdmin)
