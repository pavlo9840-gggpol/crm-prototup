from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies = [("core", "0064_company_scoped_part_catalog")]
    operations = [migrations.AddField(model_name="companysettings", name="theme_config", field=models.JSONField(blank=True, default=dict, verbose_name="Налаштування дизайну"))]
