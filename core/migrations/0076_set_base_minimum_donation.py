from decimal import Decimal

from django.db import migrations, models


def set_base_donation_minimum(apps, schema_editor):
    PublicPlan = apps.get_model("core", "PublicPlan")
    PublicPlan.objects.using(schema_editor.connection.alias).filter(code="start").update(
        donation_minimum=Decimal("1.00"),
    )


def restore_base_donation_minimum(apps, schema_editor):
    PublicPlan = apps.get_model("core", "PublicPlan")
    PublicPlan.objects.using(schema_editor.connection.alias).filter(code="start").update(
        donation_minimum=Decimal("700.00"),
    )


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0075_public_pricing_and_donation_requests"),
    ]

    operations = [
        migrations.AlterField(
            model_name="publicplan",
            name="donation_minimum",
            field=models.DecimalField(
                decimal_places=2,
                default=1,
                max_digits=10,
                verbose_name="Мінімальний одноразовий донат, грн",
            ),
        ),
        migrations.RunPython(set_base_donation_minimum, restore_base_donation_minimum),
    ]
