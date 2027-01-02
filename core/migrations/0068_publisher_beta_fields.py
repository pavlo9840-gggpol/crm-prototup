import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0067_license_activation_timestamp"),
    ]

    operations = [
        migrations.AddField(
            model_name="publisherlicense",
            name="license_type",
            field=models.CharField(choices=[("standard", "Платна / комерційна"), ("beta_trial", "Бета-тест на 20 днів")], default="standard", max_length=20, verbose_name="Тип ліцензії"),
        ),
        migrations.AddField(
            model_name="publisherlicense",
            name="trial_days",
            field=models.PositiveSmallIntegerField(default=0, verbose_name="Тривалість тесту"),
        ),
        migrations.AddField(
            model_name="publisherlicense",
            name="status",
            field=models.CharField(choices=[("issued", "Видана"), ("active", "Активована"), ("expired", "Завершена"), ("suspended", "Призупинена"), ("revoked", "Відкликана")], default="issued", max_length=20, verbose_name="Статус"),
        ),
        migrations.AddField(
            model_name="publisherlicense",
            name="first_activated_at",
            field=models.DateTimeField(blank=True, null=True, verbose_name="Перша активація"),
        ),
        migrations.AddField(
            model_name="licenseactivation",
            name="license_type",
            field=models.CharField(default="standard", max_length=20, verbose_name="Тип ліцензії"),
        ),
        migrations.AddField(
            model_name="licenseactivation",
            name="trial_days",
            field=models.PositiveSmallIntegerField(default=0, verbose_name="Тривалість тесту"),
        ),
    ]
