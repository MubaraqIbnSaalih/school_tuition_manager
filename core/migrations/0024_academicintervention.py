from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0023_school_email_school_motto_school_next_term_begins_and_more"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="AcademicIntervention",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("concern", models.TextField()),
                ("action_plan", models.TextField()),
                ("review_date", models.DateField(blank=True, null=True)),
                ("status", models.CharField(choices=[("OPEN", "Open"), ("IN_PROGRESS", "In Progress"), ("COMPLETED", "Completed")], default="OPEN", max_length=20)),
                ("outcome", models.TextField(blank=True, default="")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("assigned_to", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="assigned_academic_interventions", to=settings.AUTH_USER_MODEL)),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="created_academic_interventions", to=settings.AUTH_USER_MODEL)),
                ("school", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="academic_interventions", to="core.school")),
                ("student", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="academic_interventions", to="core.student")),
                ("subject", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="academic_interventions", to="core.subject")),
                ("term", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="academic_interventions", to="core.term")),
            ],
            options={"ordering": ["status", "review_date", "-updated_at"]},
        ),
        migrations.AddIndex(
            model_name="academicintervention",
            index=models.Index(fields=["school", "term", "status"], name="acad_int_school_term_status"),
        ),
    ]
