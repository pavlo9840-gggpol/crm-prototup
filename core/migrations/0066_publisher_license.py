import uuid

import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models

import core.models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0065_company_theme_config"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="PublisherLicense",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("license_id", models.UUIDField(default=uuid.uuid4, editable=False, unique=True, verbose_name="ID ліцензії")),
                ("customer_name", models.CharField(max_length=200, verbose_name="Назва клієнта")),
                ("installation_id", models.UUIDField(verbose_name="Код інсталяції")),
                ("plan", models.CharField(choices=[("start", "START"), ("pro", "PRO"), ("business", "BUSINESS")], default="start", max_length=20, verbose_name="Тариф")),
                ("issued_at", models.DateTimeField(default=django.utils.timezone.now, editable=False, verbose_name="Видано")),
                ("expires_at", models.DateTimeField(default=core.models.default_publisher_license_expiry, verbose_name="Діє до")),
                ("max_users", models.PositiveIntegerField(default=2, verbose_name="Максимум користувачів")),
                ("max_workstations", models.PositiveIntegerField(default=1, verbose_name="Максимум робочих місць")),
                ("features", models.JSONField(blank=True, default=list, verbose_name="Додаткові модулі")),
                ("token", models.TextField(blank=True, editable=False, verbose_name="Підписаний ключ")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="Створено")),
                ("notes", models.TextField(blank=True, verbose_name="Внутрішні примітки")),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="issued_kramo_licenses", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "verbose_name": "Видана ліцензія Kramo",
                "verbose_name_plural": "Видані ліцензії Kramo",
                "ordering": ["-created_at"],
            },
        ),
    ]
