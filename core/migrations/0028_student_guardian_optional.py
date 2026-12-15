from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("core", "0027_payment_student")]

    operations = [
        migrations.AlterField(
            model_name="student",
            name="guardian",
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                related_name="students", to="core.guardian",
            ),
        ),
    ]
