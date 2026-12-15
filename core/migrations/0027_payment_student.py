from django.db import migrations, models
import django.db.models.deletion


def backfill_student_from_allocations(apps, schema_editor):
    Payment = apps.get_model("core", "Payment")
    PaymentAllocation = apps.get_model("core", "PaymentAllocation")
    for payment in Payment.objects.filter(student__isnull=True).iterator():
        student_ids = set(PaymentAllocation.objects.filter(payment_id=payment.pk).values_list("student_fee__student_id", flat=True).distinct())
        if len(student_ids) == 1:
            payment.student_id = next(iter(student_ids))
            payment.save(update_fields=["student"])


class Migration(migrations.Migration):
    dependencies = [("core", "0026_paymentaccesspinlog")]
    operations = [
        migrations.AddField(
            model_name="payment", name="student",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="payments", to="core.student"),
        ),
        migrations.RunPython(backfill_student_from_allocations, migrations.RunPython.noop),
    ]
