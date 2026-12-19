from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0028_student_guardian_optional"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="TermAttendanceSummary",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("times_school_opened", models.PositiveSmallIntegerField(default=0)),
                ("times_present", models.PositiveSmallIntegerField(default=0)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("class_level", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="term_attendance_summaries", to="core.classlevel")),
                ("recorded_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="recorded_term_attendance_summaries", to=settings.AUTH_USER_MODEL)),
                ("student", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="term_attendance_summaries", to="core.student")),
                ("term", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="attendance_summaries", to="core.term")),
            ],
            options={"ordering": ["student__first_name", "student__last_name"]},
        ),
        migrations.AddConstraint(
            model_name="termattendancesummary",
            constraint=models.UniqueConstraint(fields=("student", "term"), name="uniq_student_term_attendance_summary"),
        ),
        migrations.AddConstraint(
            model_name="termattendancesummary",
            constraint=models.CheckConstraint(condition=models.Q(times_present__lte=models.F("times_school_opened")), name="term_att_present_lte_opened"),
        ),
    ]
