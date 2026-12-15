from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion

class Migration(migrations.Migration):
    dependencies = [("core", "0025_paymentaccesspin"), migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [migrations.CreateModel(name="PaymentAccessPINLog", fields=[
        ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
        ("action", models.CharField(choices=[("GENERATED", "Generated"), ("REVEALED", "Revealed"), ("RESET", "Reset"), ("PRINTED", "Printed")], max_length=20)),
        ("performed_at", models.DateTimeField(auto_now_add=True)),
        ("performed_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to=settings.AUTH_USER_MODEL)),
        ("student", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="payment_pin_logs", to="core.student")),
    ], options={"ordering": ["-performed_at"]})]
