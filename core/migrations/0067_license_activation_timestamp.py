import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0066_publisher_license"),
    ]

    operations = [
        migrations.AlterField(
            model_name="licenseactivation",
            name="activated_at",
            field=models.DateTimeField(default=django.utils.timezone.now, editable=False, verbose_name="Активовано"),
        ),
    ]
