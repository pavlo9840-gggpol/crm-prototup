from django.db import migrations


def seed_public_content(apps, schema_editor):
    PublicPlan = apps.get_model("core", "PublicPlan")
    PublicPage = apps.get_model("core", "PublicPage")
    plans = [
        ("start", "START", 399, None, 2, 1, ["Склад і залишки", "Каса", "Клієнти", "Продажі", "Базові звіти"]),
        ("business", "BUSINESS", 799, None, 5, 3, ["Все зі START", "PostgreSQL", "Закупівлі", "Фінансові звіти"]),
        ("pro", "PRO", 1499, None, 15, 10, ["Усі модулі BUSINESS", "Розширена аналітика", "Prom.ua", "Пріоритетна підтримка"]),
        ("enterprise", "ENTERPRISE", None, None, 100, 100, ["Індивідуальна кількість місць", "Інтеграції", "Розгортання", "SLA"]),
    ]
    for index, (code, name, monthly, yearly, users, workstations, features) in enumerate(plans):
        PublicPlan.objects.get_or_create(
            code=code,
            defaults={
                "name": name,
                "price_monthly": monthly,
                "price_yearly": yearly,
                "max_users": users,
                "max_workstations": workstations,
                "features": features,
                "is_available": True,
                "sort_order": index,
            },
        )
    pages = [
        ("demo", "Демо-версія", "Обмежена демонстрація без доступу до реальних клієнтських даних."),
        ("download", "Завантаження", "Завантаження стабільного інсталятора та інструкції першого запуску."),
        ("support", "Підтримка", "Контакти технічної підтримки та інструкції користувача."),
        ("terms", "Умови використання", "Умови ліцензійного використання та оновлення програмного забезпечення."),
        ("privacy", "Політика конфіденційності", "Правила обробки, зберігання та захисту даних."),
    ]
    for index, (slug, title, summary) in enumerate(pages):
        PublicPage.objects.get_or_create(
            slug=slug,
            defaults={
                "title": title,
                "summary": summary,
                "content": "",
                "is_published": True,
                "sort_order": index,
            },
        )


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0069_public_site_and_payments"),
    ]

    operations = [
        migrations.RunPython(seed_public_content, migrations.RunPython.noop),
    ]
