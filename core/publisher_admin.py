from django import forms
from django.conf import settings
from django.contrib import admin, messages
from django.contrib.admin import AdminSite
from django.utils import timezone

from .license_entitlements import FEATURE_LABELS
from .license_issuer import LicenseIssuanceError, issue_license_token, signing_configuration_ready
from .models import PublisherLicense


class PublisherLicenseForm(forms.ModelForm):
    features = forms.MultipleChoiceField(
        label="Додаткові модулі",
        choices=sorted(FEATURE_LABELS.items()),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text="Модулі додаються до можливостей вибраного тарифу.",
    )

    class Meta:
        model = PublisherLicense
        fields = (
            "customer_name", "installation_id", "plan", "expires_at",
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
        return cleaned


class PublisherLicenseAdmin(admin.ModelAdmin):
    form = PublisherLicenseForm
    list_display = (
        "customer_name", "license_id", "plan", "expires_at",
        "max_users", "max_workstations", "created_at",
    )
    list_filter = ("plan", "expires_at")
    search_fields = ("customer_name", "license_id", "installation_id")
    ordering = ("-created_at",)
    date_hierarchy = "created_at"
    fields = (
        "customer_name", "installation_id", "plan", "expires_at",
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
        if not signing_configuration_ready():
            raise LicenseIssuanceError("Видачу ліцензій не налаштовано на сервері видавця.")
        obj.issued_at = timezone.now()
        obj.created_by = request.user
        obj.token = issue_license_token(obj)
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
        )


publisher_admin_site = KramoPublisherAdminSite(name="kramo_publisher")
publisher_admin_site.register(PublisherLicense, PublisherLicenseAdmin)
