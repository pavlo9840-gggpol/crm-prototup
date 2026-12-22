from django import forms
from django.conf import settings
from django.contrib import admin, messages
from django.contrib.admin import AdminSite
from datetime import timedelta
from types import SimpleNamespace

from django.utils import timezone

from .license_entitlements import FEATURE_LABELS, TEMPORARILY_DISABLED_FEATURES
from .license_issuer import LicenseIssuanceError, issue_license_token, signing_configuration_ready
from .models import PublisherLicense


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


class KramoPublisherAdminSite(AdminSite):
    site_header = "Kramo — адмін-панель видавця"
    site_title = "Kramo Publisher"
    index_title = "Керування тестовими та комерційними ліцензіями"

    def has_permission(self, request):
        return bool(
            settings.KRAMO_LICENSE_PUBLISHER_ENABLED
            and request.user.is_active
            and request.user.is_superuser
            and getattr(request.user, "is_verified", lambda: False)()
        )


publisher_admin_site = KramoPublisherAdminSite(name="kramo_publisher")
publisher_admin_site.register(PublisherLicense, PublisherLicenseAdmin)
