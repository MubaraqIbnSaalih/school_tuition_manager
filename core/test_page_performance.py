"""Regression tests for batched finance, attendance and academic pages."""

from datetime import date
from io import BytesIO

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from openpyxl import load_workbook

from . import models as m
from .academic_batch import AcademicBatch
from .academic_services import (
    get_student_registered_subjects,
    get_assessment_scheme,
    build_student_term_report,
    build_weekly_attendance_register,
    get_term_attendance_summary,
)


class PagePerformanceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.school = m.School.objects.create(name="Performance fixture")
        cls.owner = get_user_model().objects.create_user(username="performance_owner")
        m.StaffProfile.objects.filter(user=cls.owner).update(school=cls.school, role="OWNER")
        cls.arm = m.ClassLevel.objects.create(name="JSS 3A", school=cls.school)
        cls.old = m.ClassLevel.objects.create(name="JSS 2A", school=cls.school)
        session = m.AcademicSession.objects.create(name="2026/2027", school=cls.school)
        cls.past = m.Term.objects.create(session=session, name="First Term")
        cls.term = m.Term.objects.create(session=session, name="Second Term", is_current=True)
        cls.math = m.Subject.objects.create(school=cls.school, name="Mathematics")
        cls.eng = m.Subject.objects.create(school=cls.school, name="English")
        cls.tuition = m.FeeCategory.objects.create(school=cls.school, name="Tuition")
        for sub in [cls.math, cls.eng]:
            m.ClassSubject.objects.create(school=cls.school, class_level=cls.arm, subject=sub)
        cls.students = []
        for n in range(15):
            st = m.Student.objects.create(
                first_name="Pupil",
                last_name=str(n),
                class_level=cls.arm,
                admission_number=f"PERF/{n:02d}",
            )
            cls.students.append(st)
            m.TermEnrollment.objects.create(student=st, term=cls.term, class_level=cls.arm)
            m.TermEnrollment.objects.create(student=st, term=cls.past, class_level=cls.old)
            for sub in [cls.math, cls.eng]:
                m.SubjectScore.objects.create(
                    student=st, term=cls.term, subject=sub, ca1_score=10, ca2_score=12, exam_score=46
                )
            m.StudentFee.objects.create(
                student=st, term=cls.term, category=cls.tuition, amount=100, discount_amount=5
            )
            m.DailyAttendance.objects.create(
                student=st, class_level=cls.arm, term=cls.term, date=date(2026, 9, 14), units_present=2
            )
        cls.st = cls.students[0]

    def setUp(self):
        self.client.force_login(self.owner)

    def test_query_limits(self):
        for name, params, ceiling in [
            ("financial_reports", {}, 40),
            ("debtors_list", {}, 30),
            ("payment_access_pins", {}, 25),
            ("academic_intelligence", {"class_level": "all"}, 48),
            ("academic_preview", {"class_level": self.arm.pk}, 50),
            ("broadsheet_view", {"class_level": self.arm.pk}, 48),
            ("score_entry", {"class_level": self.arm.pk, "subject": self.math.pk}, 50),
            ("attendance_register", {"class_level": self.arm.pk, "date": "2026-09-14"}, 38),
            ("ss1_stream_placement", {"class_id": self.arm.pk, "term": self.term.pk}, 45),
        ]:
            with self.subTest(name=name), CaptureQueriesContext(connection) as queries:
                response = self.client.get(reverse(name), params)
                self.assertEqual(response.status_code, 200)
                self.assertLessEqual(len(queries), ceiling)

    def test_membership_exemptions_and_scheme_priority(self):
        m.StudentSubject.objects.create(
            student=self.st, term=self.term, subject=self.eng, is_active=False
        )
        m.StudentSubject.objects.create(student=self.st, term=None, subject=self.math, is_active=True)
        m.SubjectScore.objects.create(
            student=self.st, term=self.past, subject=self.math, ca1_score=12, ca2_score=9, exam_score=50
        )
        m.AssessmentScheme.objects.create(
            school=self.school, term=self.term, midterm_uses_ca1_only=False
        )
        m.AssessmentScheme.objects.create(
            school=self.school, class_level=self.arm, midterm_uses_ca1_only=True
        )
        batch = AcademicBatch(self.school, self.students, self.term)
        for term, level in [(self.term, self.arm), (self.past, self.old)]:
            self.assertEqual(batch.class_for(self.st, term), level)
            self.assertEqual(
                batch.registered(self.st, term),
                set(get_student_registered_subjects(self.st, term).values_list("pk", flat=True)),
            )
            self.assertEqual(batch.scheme(level, term), get_assessment_scheme(self.school, level, term))
        mid = build_student_term_report(self.st, self.term, mode="midterm")
        self.assertEqual(mid["total_obtainable"], 15)
        self.assertIsNone(mid["attendance"]["times_school_opened"])
        m.SubjectScore.objects.filter(student=self.st, term=self.term, subject=self.math).update(
            exam_score=None
        )
        self.assertFalse(build_student_term_report(self.st, self.term)["results_complete"])

    def test_manual_attendance_overrides_daily(self):
        m.TermAttendanceSummary.objects.create(
            student=self.st,
            class_level=self.arm,
            term=self.term,
            times_school_opened=80,
            times_present=77,
        )
        m.DailyAttendance.objects.filter(student=self.students[1]).update(
            units_present=0, status="ABSENT"
        )
        m.DailyAttendance.objects.filter(student=self.students[2]).delete()
        week = build_weekly_attendance_register(self.arm, self.term, week_start_date=date(2026, 9, 14))
        for row in week["rows"]:
            expected = get_term_attendance_summary(row["student"], self.term)
            for a, b in [
                ("term_units_obtained", "units_obtained"),
                ("term_units_obtainable", "units_obtainable"),
                ("term_days_present", "days_present"),
                ("term_percentage", "percentage"),
            ]:
                self.assertEqual(row[a], expected[b])

    def test_instalments_void_and_discount(self):
        fee = self.st.fees.get()
        for i, amount in enumerate([10, 15, 20]):
            pay = m.Payment.objects.create(
                student=self.st, recorded_by=self.owner, amount=amount, reference_number=f"TERM-{i}"
            )
            m.PaymentAllocation.objects.create(payment=pay, student_fee=fee, amount_allocated=amount)
        m.Payment.objects.filter(pk=pay.pk).update(status="VOID")
        response = self.client.get(reverse("financial_reports"))
        self.assertEqual(response.context["scope_expected"], 15 * 95)
        self.assertEqual(response.context["scope_collected"], 25)
        self.assertEqual(self.client.get(reverse("debtors_list")).context["total_debt"], 15 * 95 - 25)
        self.assertEqual(
            self.client.get(reverse("class_detail", args=[self.arm.pk])).context["class_collected"], 25
        )

    def test_payments_filter_second_page_and_full_export(self):
        for i in range(51):
            m.Payment.objects.create(
                student=self.st,
                recorded_by=self.owner,
                amount=100,
                payment_method="Cash",
                reference_number=f"PAGE-{i:03d}",
            )
        m.Payment.objects.create(student=self.st, amount=50, reference_number="EXCLUDED")
        query = {"q": "PAGE-", "method": "Cash", "status": "ACTIVE"}
        with CaptureQueriesContext(connection) as queries:
            first = self.client.get(reverse("payment_list"), query)
        self.assertLess(len(queries), 30)
        self.assertEqual(first.context["page_obj"].paginator.count, 51)
        self.assertEqual(len(first.context["payments"]), 50)
        self.assertContains(first, "page=2")
        last = self.client.get(reverse("payment_list"), dict(query, page=2))
        all_rows = first.context["payments"] + last.context["payments"]
        self.assertEqual(len({p.pk for p in all_rows}), 51)
        response = self.client.get(reverse("export_payments_csv"), query)
        sheet = load_workbook(BytesIO(response.content), read_only=True).active
        values = {v for row in sheet.values for v in row if isinstance(v, str)}
        self.assertTrue({p.reference_number for p in all_rows} <= values)
        self.assertNotIn("EXCLUDED", values)

    def test_dual_role_only_shows_class_results_in_own_arm(self):
        teacher = get_user_model().objects.create_user(username="dual_teacher")
        m.StaffProfile.objects.filter(user=teacher).update(school=self.school, role="TEACHER")
        m.ClassTeacherAssignment.objects.create(
            school=self.school, class_level=self.old, term=self.term, teacher=teacher
        )
        m.SubjectTeacherAssignment.objects.create(
            school=self.school, class_level=self.arm, subject=self.math, teacher=teacher, term=self.term
        )
        self.client.force_login(teacher)
        response = self.client.get(reverse("academic_intelligence"), {"class_level": self.arm.pk})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["class_level_view"])
        self.assertEqual([r["subject"] for r in response.context["subject_analytics"]], [self.math])
        self.assertEqual(response.context["pathway_analytics"], [])
