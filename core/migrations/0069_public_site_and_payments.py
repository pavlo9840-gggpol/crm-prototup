from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0068_publisher_beta_fields"),
    ]

    operations = [
        migrations.CreateModel(
            name="PublicPage",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("slug", models.SlugField(unique=True, verbose_name="Адреса")),
                ("title", models.CharField(max_length=200, verbose_name="Заголовок")),
                ("summary", models.TextField(blank=True, verbose_name="Короткий опис")),
                ("content", models.TextField(blank=True, verbose_name="Контент")),
                ("is_published", models.BooleanField(default=True, verbose_name="Опубліковано")),
                ("sort_order", models.PositiveSmallIntegerField(default=0, verbose_name="Порядок")),
                ("updated_at", models.DateTimeField(auto_now=True, verbose_name="Оновлено")),
            ],
            options={"ordering": ("sort_order", "slug"), "verbose_name": "Публічна сторінка", "verbose_name_plural": "Публічні сторінки"},
        ),
        migrations.CreateModel(
            name="PublicPlan",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=50, verbose_name="Назва тарифу")),
                ("code", models.CharField(max_length=20, unique=True, verbose_name="Код")),
                ("price_monthly", models.PositiveIntegerField(blank=True, null=True, verbose_name="Ціна за місяць, грн")),
                ("price_yearly", models.PositiveIntegerField(blank=True, null=True, verbose_name="Ціна за рік, грн")),
                ("features", models.JSONField(blank=True, default=list, verbose_name="Функції")),
                ("max_users", models.PositiveIntegerField(default=1, verbose_name="Максимум користувачів")),
                ("max_workstations", models.PositiveIntegerField(default=1, verbose_name="Максимум робочих місць")),
                ("is_available", models.BooleanField(default=True, verbose_name="Доступний для продажу")),
                ("sort_order", models.PositiveSmallIntegerField(default=0, verbose_name="Порядок")),
            ],
            options={"ordering": ("sort_order", "name"), "verbose_name": "Публічний тариф", "verbose_name_plural": "Публічні тарифи"},
        ),
        migrations.CreateModel(
            name="PaymentRecord",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("provider", models.CharField(max_length=50, verbose_name="Платіжний провайдер")),
                ("external_id", models.CharField(max_length=150, verbose_name="ID транзакції провайдера")),
                ("license_id", models.CharField(blank=True, max_length=80, verbose_name="ID ліцензії")),
                ("customer_name", models.CharField(blank=True, max_length=200, verbose_name="Клієнт")),
                ("amount", models.DecimalField(decimal_places=2, max_digits=12, verbose_name="Сума")),
                ("currency", models.CharField(default="UAH", max_length=10, verbose_name="Валюта")),
                ("status", models.CharField(choices=[("pending", "Очікує"), ("paid", "Оплачено"), ("failed", "Неуспішно"), ("refunded", "Повернено")], default="pending", max_length=20, verbose_name="Статус")),
                ("payload_hash", models.CharField(max_length=64, verbose_name="SHA-256 повідомлення")),
                ("processed_at", models.DateTimeField(blank=True, null=True, verbose_name="Оброблено")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="Створено")),
            ],
            options={"ordering": ("-created_at",), "verbose_name": "Платіж", "verbose_name_plural": "Платежі"},
        ),
        migrations.AddConstraint(
            model_name="paymentrecord",
            constraint=models.UniqueConstraint(fields=("provider", "external_id"), name="uniq_kramo_payment_provider_external_id"),
        ),
    ]
