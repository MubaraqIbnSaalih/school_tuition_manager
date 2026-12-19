from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0029_term_attendance_summary"),
    ]

    operations = [
        migrations.AddField(
            model_name="termattendancesummary",
            name="report_period",
            field=models.CharField(
                choices=[("MIDTERM", "Mid-Term"), ("TERMINAL", "Terminal")],
                default="TERMINAL",
                max_length=10,
            ),
        ),
        migrations.RemoveConstraint(
            model_name="termattendancesummary",
            name="uniq_student_term_attendance_summary",
        ),
        migrations.AddConstraint(
            model_name="termattendancesummary",
            constraint=models.UniqueConstraint(
                fields=("student", "term", "report_period"),
                name="uniq_student_term_period_attendance_summary",
            ),
        ),
        migrations.AddField(
            model_name="term",
            name="midterm_attendance_cutoff",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="school",
            name="principal_signature",
            field=models.ImageField(blank=True, null=True, upload_to="school_documents/signatures/"),
        ),
        migrations.AddField(
            model_name="school",
            name="official_stamp",
            field=models.ImageField(blank=True, null=True, upload_to="school_documents/stamps/"),
        ),
    ]
