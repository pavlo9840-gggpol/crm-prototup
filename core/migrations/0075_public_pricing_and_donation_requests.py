import uuid

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import django.utils.timezone


def update_public_plans(apps, schema_editor):
    PublicPlan = apps.get_model("core", "PublicPlan")
    PublicPage = apps.get_model("core", "PublicPage")
    PublicPlan.objects.filter(code="start").update(
        name="Базовий",
        billing_type="donation",
        donation_minimum=700,
        license_duration_days=90,
        price_monthly=None,
        price_yearly=None,
        max_users=4,
        max_workstations=4,
        is_available=True,
        release_approved=True,
    )
    PublicPlan.objects.filter(code="pro").update(
        name="Pro",
        billing_type="monthly",
        donation_minimum=700,
        license_duration_days=90,
        price_monthly=None,
        price_yearly=None,
        is_available=False,
        release_approved=False,
    )
    PublicPlan.objects.exclude(code__in=("start", "pro")).update(
        is_available=False,
        release_approved=False,
    )
    PublicPage.objects.filter(slug__in=("privacy", "terms"), content="").update(is_published=False)


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0074_warranty_claim_sale_snapshot"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="publicplan",
            name="billing_type",
            field=models.CharField(
                choices=[
                    ("donation", "Одноразовий донат"),
                    ("monthly", "Щомісячна підписка"),
                    ("contact", "За запитом"),
                ],
                default="monthly",
                max_length=20,
                verbose_name="Модель оплати",
            ),
        ),
        migrations.AddField(
            model_name="publicplan",
            name="donation_minimum",
            field=models.DecimalField(
                decimal_places=2,
                default=700,
                max_digits=10,
                verbose_name="Мінімальний одноразовий донат, грн",
            ),
        ),
        migrations.AddField(
            model_name="publicplan",
            name="license_duration_days",
            field=models.PositiveSmallIntegerField(default=90, verbose_name="Строк базової ліцензії, днів"),
        ),
        migrations.AddField(
            model_name="publicplan",
            name="payment_instructions",
            field=models.TextField(blank=True, verbose_name="Інструкція ручної оплати"),
        ),
        migrations.AddField(
            model_name="publicplan",
            name="download_url",
            field=models.URLField(blank=True, verbose_name="Посилання на інсталятор"),
        ),
        migrations.AddField(
            model_name="publicplan",
            name="release_approved",
            field=models.BooleanField(default=False, verbose_name="Перевірено та дозволено для продажу"),
        ),
        migrations.AddField(
            model_name="paymentrecord",
            name="request_token",
            field=models.UUIDField(default=uuid.uuid4, editable=False, unique=True, verbose_name="Секретний код заявки"),
        ),
        migrations.AddField(
            model_name="paymentrecord",
            name="customer_email",
            field=models.EmailField(blank=True, max_length=254, verbose_name="Email клієнта"),
        ),
        migrations.AddField(
            model_name="paymentrecord",
            name="plan_code",
            field=models.CharField(blank=True, max_length=20, verbose_name="Код тарифу"),
        ),
        migrations.AddField(
            model_name="paymentrecord",
            name="payment_instructions",
            field=models.TextField(blank=True, verbose_name="Інструкція оплати на момент заявки"),
        ),
        migrations.AddField(
            model_name="paymentrecord",
            name="consent_version",
            field=models.CharField(blank=True, max_length=40, verbose_name="Версія згоди"),
        ),
        migrations.AddField(
            model_name="paymentrecord",
            name="consent_at",
            field=models.DateTimeField(blank=True, null=True, verbose_name="Згоду надано"),
        ),
        migrations.AddField(
            model_name="paymentrecord",
            name="installation_id",
            field=models.UUIDField(blank=True, null=True, verbose_name="Код інсталяції"),
        ),
        migrations.AddField(
            model_name="paymentrecord",
            name="license_token",
            field=models.TextField(blank=True, verbose_name="Підписаний ключ клієнта"),
        ),
        migrations.AddField(
            model_name="paymentrecord",
            name="admin_notes",
            field=models.TextField(blank=True, verbose_name="Внутрішні примітки"),
        ),
        migrations.AddField(
            model_name="paymentrecord",
            name="reviewed_at",
            field=models.DateTimeField(blank=True, null=True, verbose_name="Остання дія адміністратора"),
        ),
        migrations.AddField(
            model_name="paymentrecord",
            name="reviewed_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="reviewed_kramo_payments",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.CreateModel(
            name="PublisherInquiry",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("request_token", models.UUIDField(default=uuid.uuid4, editable=False, unique=True, verbose_name="Секретний код звернення")),
                ("customer_name", models.CharField(max_length=200, verbose_name="Ім'я")),
                ("customer_email", models.EmailField(max_length=254, verbose_name="Email")),
                ("category", models.CharField(choices=[("sales", "Тарифи та придбання"), ("support", "Технічна підтримка"), ("bug", "Повідомити про помилку"), ("other", "Інше")], max_length=20, verbose_name="Тема")),
                ("subject", models.CharField(max_length=200, verbose_name="Коротко")),
                ("message", models.TextField(max_length=5000, verbose_name="Повідомлення")),
                ("consent_version", models.CharField(default="contact-v1", max_length=40, verbose_name="Версія згоди")),
                ("consent_at", models.DateTimeField(default=django.utils.timezone.now, verbose_name="Згоду надано")),
                ("status", models.CharField(choices=[("new", "Нова"), ("in_progress", "В роботі"), ("resolved", "Закрита")], default="new", max_length=20, verbose_name="Статус")),
                ("admin_notes", models.TextField(blank=True, verbose_name="Внутрішні примітки")),
                ("handled_at", models.DateTimeField(blank=True, null=True, verbose_name="Остання дія адміністратора")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="Створено")),
                ("updated_at", models.DateTimeField(auto_now=True, verbose_name="Оновлено")),
                ("handled_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="handled_kramo_inquiries", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "verbose_name": "Звернення Kramo",
                "verbose_name_plural": "Звернення Kramo",
                "ordering": ("-created_at",),
            },
        ),
        migrations.AlterField(
            model_name="publisherlicense",
            name="max_users",
            field=models.PositiveIntegerField(default=4, verbose_name="Максимум користувачів"),
        ),
        migrations.AlterField(
            model_name="publisherlicense",
            name="max_workstations",
            field=models.PositiveIntegerField(default=4, verbose_name="Максимум робочих місць"),
        ),
        migrations.RunPython(update_public_plans, migrations.RunPython.noop),
    ]
