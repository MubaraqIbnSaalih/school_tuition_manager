from decimal import Decimal
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from .academic_services import (
    DEFAULT_INSIGHT_VERDICTS,
    _score_for_mode,
    build_result_insight,
    build_student_cumulative_transcript,
    build_student_term_report,
    build_subject_broadsheet,
    can_view_student_report,
    get_user_academic_scope,
    get_student_term_class_level,
    can_view_subject_broadsheet,
    can_edit_subject_scores,
    can_view_class_broadsheet,
    can_manage_attendance,
    grade_from_percentage,
)
from .models import (
    AcademicIntervention,
    AcademicSession,
    AssessmentScheme,
    ClassLevel,
    ClassSubject,
    ClassTeacherAssignment,
    Guardian,
    School,
    StaffProfile,
    Student,
    Subject,
    SubjectScore,
    Term,
    TermEnrollment,
    SubjectTeacherAssignment,
)


class GradeFromPercentageTests(SimpleTestCase):
    def test_grade_boundaries(self):
        cases = [
            ("100", "A1", "5.00"),
            ("75", "A1", "5.00"),
            ("74.99", "B2", "4.50"),
            ("70", "B2", "4.50"),
            ("69.99", "B3", "4.00"),
            ("65", "B3", "4.00"),
            ("64.99", "C4", "3.50"),
            ("60", "C4", "3.50"),
            ("59.99", "C5", "3.00"),
            ("55", "C5", "3.00"),
            ("54.99", "C6", "2.50"),
            ("50", "C6", "2.50"),
            ("49.99", "D7", "2.00"),
            ("45", "D7", "2.00"),
            ("44.99", "E8", "1.00"),
            ("40", "E8", "1.00"),
            ("39.99", "F9", "0.00"),
            ("0", "F9", "0.00"),
        ]
        for percentage, expected_grade, expected_points in cases:
            with self.subTest(percentage=percentage):
                grade, points, _remark = grade_from_percentage(Decimal(percentage))
                self.assertEqual(grade, expected_grade)
                self.assertEqual(points, Decimal(expected_points))


class ResultInsightTests(SimpleTestCase):
    def test_default_masked_weakness_label_is_professional(self):
        self.assertEqual(
            DEFAULT_INSIGHT_VERDICTS["masked_weakness"],
            "Uneven Subject Performance",
        )

    def test_masked_weakness_uses_matching_default_label(self):
        result = build_result_insight(
            Decimal("62.00"),
            Decimal("2.30"),
            [
                {"grade": "A1", "percentage": Decimal("89.00")},
                {"grade": "F9", "percentage": Decimal("35.00")},
            ],
        )
        self.assertEqual(result["verdict"], "Uneven Subject Performance")

    def test_masked_weakness_message_does_not_assume_f9_grades(self):
        result = build_result_insight(
            Decimal("62.00"),
            Decimal("2.30"),
            [
                {"grade": "A1", "percentage": Decimal("100.00")},
                {"grade": "D7", "percentage": Decimal("45.00")},
                {"grade": "D7", "percentage": Decimal("45.00")},
                {"grade": "D7", "percentage": Decimal("45.00")},
                {"grade": "D7", "percentage": Decimal("45.00")},
            ],
        )
        self.assertEqual(result["verdict"], "Uneven Subject Performance")
        self.assertNotIn("F9", result["message"])

    def test_school_can_override_masked_weakness_label(self):
        school = SimpleNamespace(
            custom_insight_verdicts={"masked_weakness": "Uneven Performance"}
        )
        result = build_result_insight(
            Decimal("62.00"),
            Decimal("2.30"),
            [
                {"grade": "A1", "percentage": Decimal("79.00")},
                {"grade": "D7", "percentage": Decimal("45.00")},
            ],
            school=school,
        )
        self.assertEqual(result["verdict"], "Uneven Performance")

    def test_empty_score_rows_return_no_insight(self):
        result = build_result_insight(Decimal("0"), Decimal("0"), [])
        self.assertEqual(result, {"verdict": "", "tone": "secondary", "message": ""})


class ScoreCompletenessTests(SimpleTestCase):
    def setUp(self):
        self.scheme = SimpleNamespace(
            max_ca1=Decimal("15.00"),
            max_ca2=Decimal("15.00"),
            max_exam=Decimal("70.00"),
            midterm_uses_ca1_only=True,
        )

    def test_terminal_score_is_incomplete_when_any_required_component_is_blank(self):
        score = SimpleNamespace(
            ca1_score=Decimal("12.00"),
            ca2_score=None,
            exam_score=None,
        )
        self.assertEqual(
            _score_for_mode(score, self.scheme, is_midterm=False),
            (False, Decimal("0"), Decimal("0")),
        )

    def test_zero_is_a_valid_entered_mark_when_all_components_are_present(self):
        score = SimpleNamespace(
            ca1_score=Decimal("0.00"),
            ca2_score=Decimal("0.00"),
            exam_score=Decimal("0.00"),
        )
        self.assertEqual(
            _score_for_mode(score, self.scheme, is_midterm=False),
            (True, Decimal("0.00"), Decimal("100.00")),
        )

    def test_midterm_ca1_only_does_not_require_later_assessments(self):
        score = SimpleNamespace(
            ca1_score=Decimal("12.00"),
            ca2_score=None,
            exam_score=None,
        )
        self.assertEqual(
            _score_for_mode(score, self.scheme, is_midterm=True),
            (True, Decimal("12.00"), Decimal("15.00")),
        )

    def test_zero_weight_component_is_not_required(self):
        scheme = SimpleNamespace(
            max_ca1=Decimal("15.00"),
            max_ca2=Decimal("0.00"),
            max_exam=Decimal("85.00"),
            midterm_uses_ca1_only=False,
        )
        score = SimpleNamespace(
            ca1_score=Decimal("10.00"),
            ca2_score=None,
            exam_score=Decimal("60.00"),
        )
        self.assertEqual(
            _score_for_mode(score, scheme, is_midterm=False),
            (True, Decimal("70.00"), Decimal("100.00")),
        )


class TermEnrollmentFixtureMixin:
    def setUp(self):
        self.school = School.objects.create(name="North School")
        self.other_school = School.objects.create(name="South School")
        self.previous_class = ClassLevel.objects.create(school=self.school, name="JSS 2")
        self.current_class = ClassLevel.objects.create(school=self.school, name="JSS 3")
        self.session = AcademicSession.objects.create(school=self.school, name="2025/2026")
        self.term = Term.objects.create(session=self.session, name="First Term")
        guardian = Guardian.objects.create(school=self.school, name="Parent")
        self.student = Student.objects.create(
            guardian=guardian,
            class_level=self.current_class,
            first_name="Test",
            last_name="Student",
            admission_number="TAMS-TEST-001",
        )
        TermEnrollment.objects.create(
            student=self.student,
            term=self.term,
            class_level=self.previous_class,
        )
        super().setUp()


class TeacherScopeTests(TermEnrollmentFixtureMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.math = Subject.objects.create(school=self.school, name="Mathematics")
        self.french = Subject.objects.create(school=self.school, name="French")
        self.other_class = ClassLevel.objects.create(school=self.school, name="JSS 1")
        self.teacher = get_user_model().objects.create_user(username="scoped_teacher", password="test")
        StaffProfile.objects.update_or_create(
            user=self.teacher,
            defaults={"school": self.school, "role": StaffProfile.ROLE_TEACHER},
        )

    def test_class_teacher_does_not_automatically_receive_subject_access(self):
        ClassTeacherAssignment.objects.create(
            school=self.school, class_level=self.previous_class, term=self.term, teacher=self.teacher
        )
        scope = get_user_academic_scope(self.teacher, self.school, term=self.term)
        self.assertEqual(scope["managed_class_ids"], {self.previous_class.id})
        self.assertEqual(scope["allowed_subject_pairs"], set())
        self.assertEqual(scope["all_subjects"], [])
        self.assertTrue(can_view_class_broadsheet(self.teacher, self.school, self.previous_class, self.term))
        self.assertTrue(can_manage_attendance(self.teacher, self.previous_class, self.term))
        self.assertFalse(can_view_subject_broadsheet(self.teacher, self.school, self.math, self.previous_class, self.term))
        self.assertFalse(can_edit_subject_scores(self.teacher, self.math, self.previous_class, self.term, self.school))

    def test_subject_teacher_sees_only_assigned_class_subject_pair(self):
        SubjectTeacherAssignment.objects.create(
            school=self.school, teacher=self.teacher, subject=self.math,
            class_level=self.previous_class, term=self.term
        )
        scope = get_user_academic_scope(self.teacher, self.school, term=self.term)
        self.assertEqual(scope["all_classes"], [self.previous_class])
        self.assertEqual(scope["all_subjects"], [self.math])
        self.assertTrue(can_view_subject_broadsheet(self.teacher, self.school, self.math, self.previous_class, self.term))
        self.assertFalse(can_view_class_broadsheet(self.teacher, self.school, self.previous_class, self.term))
        self.assertFalse(can_manage_attendance(self.teacher, self.previous_class, self.term))
        self.assertFalse(can_view_student_report(self.teacher, self.school, self.student, self.term))
        self.assertFalse(can_view_subject_broadsheet(self.teacher, self.school, self.french, self.previous_class, self.term))
        self.assertFalse(can_view_subject_broadsheet(self.teacher, self.school, self.math, self.other_class, self.term))

    def test_teacher_with_both_roles_gets_union_without_subject_scope_expansion(self):
        ClassTeacherAssignment.objects.create(
            school=self.school, class_level=self.previous_class, term=self.term, teacher=self.teacher
        )
        SubjectTeacherAssignment.objects.create(
            school=self.school, teacher=self.teacher, subject=self.math,
            class_level=self.previous_class, term=self.term
        )
        scope = get_user_academic_scope(self.teacher, self.school, term=self.term)
        self.assertTrue(scope["is_class_teacher"])
        self.assertTrue(scope["is_subject_teacher"])
        self.assertEqual(scope["all_subjects"], [self.math])
        self.assertFalse(can_view_subject_broadsheet(self.teacher, self.school, self.french, self.previous_class, self.term))


class TermEnrollmentContextTests(TermEnrollmentFixtureMixin, TestCase):
    def test_historical_class_comes_from_term_enrollment(self):
        self.assertEqual(
            get_student_term_class_level(self.student, term=self.term),
            self.previous_class,
        )

    def test_class_teacher_can_view_historical_class_report(self):
        user = get_user_model().objects.create_user(username="historical_teacher", password="test")
        StaffProfile.objects.update_or_create(
            user=user,
            defaults={"school": self.school, "role": StaffProfile.ROLE_TEACHER},
        )
        ClassTeacherAssignment.objects.create(
            school=self.school,
            class_level=self.previous_class,
            term=self.term,
            teacher=user,
        )
        self.assertTrue(can_view_student_report(user, self.school, self.student, self.term))

    def test_class_teacher_cannot_view_unassigned_historical_class(self):
        user = get_user_model().objects.create_user(username="other_teacher", password="test")
        StaffProfile.objects.update_or_create(
            user=user,
            defaults={"school": self.school, "role": StaffProfile.ROLE_TEACHER},
        )
        ClassTeacherAssignment.objects.create(
            school=self.school,
            class_level=self.current_class,
            term=self.term,
            teacher=user,
        )
        self.assertFalse(can_view_student_report(user, self.school, self.student, self.term))

    def test_viewer_can_view_reports_within_their_school(self):
        user = get_user_model().objects.create_user(
            username="school_viewer", password="test"
        )
        StaffProfile.objects.update_or_create(
            user=user,
            defaults={"school": self.school, "role": StaffProfile.ROLE_VIEWER},
        )
        self.assertTrue(can_view_student_report(user, self.school, self.student, self.term))

    def test_viewer_cannot_view_student_from_another_school(self):
        user = get_user_model().objects.create_user(username="isolated_viewer", password="test")
        StaffProfile.objects.update_or_create(
            user=user,
            defaults={"school": self.school, "role": StaffProfile.ROLE_VIEWER},
        )
        self.assertFalse(can_view_student_report(user, self.other_school, self.student, self.term))

    def test_report_permission_rejects_another_school(self):
        user = get_user_model().objects.create_superuser(
            username="tams_superuser", email="tams@example.test", password="test"
        )
        self.assertFalse(can_view_student_report(user, self.other_school, self.student, self.term))


class StudentTermReportCompletenessTests(TermEnrollmentFixtureMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.math = Subject.objects.create(school=self.school, name="Mathematics")
        self.english = Subject.objects.create(school=self.school, name="English")
        ClassSubject.objects.create(
            school=self.school, class_level=self.previous_class, subject=self.math
        )
        ClassSubject.objects.create(
            school=self.school, class_level=self.previous_class, subject=self.english
        )
        AssessmentScheme.objects.create(
            school=self.school,
            class_level=self.previous_class,
            term=self.term,
            max_ca1=Decimal("15.00"),
            max_ca2=Decimal("15.00"),
            max_exam=Decimal("70.00"),
        )
        peer_guardian = Guardian.objects.create(school=self.school, name="Peer Parent")
        self.peer = Student.objects.create(
            guardian=peer_guardian,
            class_level=self.current_class,
            first_name="Peer",
            last_name="Student",
            admission_number="TAMS-TEST-002",
        )
        TermEnrollment.objects.create(
            student=self.peer,
            term=self.term,
            class_level=self.previous_class,
        )

    def add_score(self, student, subject, ca1, ca2, exam):
        return SubjectScore.objects.create(
            student=student,
            subject=subject,
            term=self.term,
            ca1_score=ca1,
            ca2_score=ca2,
            exam_score=exam,
        )

    def test_incomplete_subject_prevents_final_gpa_and_class_position(self):
        self.add_score(self.student, self.math, Decimal("12"), Decimal("12"), Decimal("60"))
        self.add_score(self.student, self.english, Decimal("10"), None, None)
        self.add_score(self.peer, self.math, Decimal("10"), Decimal("10"), Decimal("50"))
        self.add_score(self.peer, self.english, Decimal("10"), Decimal("10"), Decimal("50"))

        report = build_student_term_report(self.student, self.term)

        self.assertFalse(report["results_complete"])
        self.assertEqual(report["pending_subject_count"], 1)
        self.assertEqual(report["pending_subjects"][0]["subject"], self.english)
        self.assertEqual(report["class_position_label"], "Pending")
        self.assertFalse(report["gpa_available"])
        self.assertFalse(report["cgpa_available"])
        self.assertEqual(report["complete_result_count"], 1)
        self.assertEqual(report["class_level"], self.previous_class)

    def test_complete_student_is_ranked_using_term_enrollment_class(self):
        for subject in (self.math, self.english):
            self.add_score(self.student, subject, Decimal("12"), Decimal("12"), Decimal("60"))
            self.add_score(self.peer, subject, Decimal("10"), Decimal("10"), Decimal("50"))

        report = build_student_term_report(self.student, self.term)

        self.assertTrue(report["results_complete"])
        self.assertEqual(report["overall_grade"], "")
        self.assertNotEqual(report["class_position_label"], "Pending")
        self.assertEqual(report["class_level"], self.previous_class)

    def test_intervention_rejects_cross_school_subject(self):
        other_subject = Subject.objects.create(school=self.other_school, name="Other Subject")
        intervention = AcademicIntervention(
            school=self.school, student=self.student, term=self.term, subject=other_subject,
            concern="Needs support", action_plan="Provide guided practice",
        )
        from django.core.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            intervention.full_clean()

    def test_incomplete_term_is_retained_in_transcript_but_excluded_from_cgpa(self):
        self.add_score(self.student, self.math, Decimal("12"), Decimal("12"), Decimal("60"))
        self.add_score(self.student, self.english, Decimal("10"), None, None)

        transcript = build_student_cumulative_transcript(self.student)

        self.assertEqual(len(transcript["term_reports"]), 1)
        self.assertFalse(transcript["term_reports"][0]["results_complete"])
        self.assertEqual(transcript["cgpa"], Decimal("0.00"))
        self.assertFalse(transcript["cgpa_available"])

    def test_subject_broadsheet_marks_partial_assessment_as_pending(self):
        self.add_score(self.student, self.math, Decimal("12"), None, None)

        result = build_subject_broadsheet(self.math, self.previous_class, self.term)
        row = next(item for item in result["rows"] if item["student"].id == self.student.id)

        self.assertFalse(row["results_complete"])
        self.assertIsNone(row["percentage"])
        self.assertEqual(row["position_label"], "Pending")
        self.assertIn("CA 2", row["remark"])


class PaymentAccessPINTests(TestCase):
    def setUp(self):
        from .models import PaymentAccessPIN
        from .views import _payment_pin_cipher
        self.PaymentAccessPIN = PaymentAccessPIN
        self.cipher = _payment_pin_cipher()
        self.school = School.objects.create(name="PIN Test School")
        self.class_level = ClassLevel.objects.create(school=self.school, name="JSS 1")
        guardian = Guardian.objects.create(school=self.school, name="Parent Contact", phone_number="08030000000")
        self.student = Student.objects.create(
            guardian=guardian, class_level=self.class_level,
            first_name="Test", last_name="Student", admission_number="PIN/001",
        )

    def test_student_can_exist_without_guardian_contact_record(self):
        student = Student.objects.create(
            guardian=None, class_level=self.class_level,
            first_name="No", last_name="Contact", admission_number="PIN/NO-GUARDIAN",
        )
        self.assertIsNone(student.guardian_id)

    def test_pin_is_encrypted_and_can_be_verified(self):
        from .views import _lookup_student_for_parent
        pin = "00482173"
        encrypted = self.cipher.encrypt(pin.encode()).decode()
        credential = self.PaymentAccessPIN.objects.create(student=self.student, encrypted_pin=encrypted)
        self.assertNotIn(pin, credential.encrypted_pin)
        self.assertEqual(self.cipher.decrypt(credential.encrypted_pin.encode()).decode(), pin)
        self.assertEqual(_lookup_student_for_parent("PIN/001", pin), self.student)
        self.assertIsNone(_lookup_student_for_parent("PIN/001", "00482174"))

    def test_payment_access_pin_is_unique_per_student(self):
        from django.db import IntegrityError, transaction
        self.PaymentAccessPIN.objects.create(student=self.student, encrypted_pin=self.cipher.encrypt(b"12345678").decode())
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.PaymentAccessPIN.objects.create(student=self.student, encrypted_pin=self.cipher.encrypt(b"87654321").decode())

    def test_student_focused_payment_cannot_be_allocated_to_another_student(self):
        from django.core.exceptions import ValidationError
        from .models import AcademicSession, FeeCategory, Payment, PaymentAllocation, StudentFee, Term
        other_guardian = Guardian.objects.create(school=self.school, name="Another Parent")
        other_student = Student.objects.create(
            guardian=other_guardian, class_level=self.class_level,
            first_name="Other", last_name="Student", admission_number="PIN/002",
        )
        session = AcademicSession.objects.create(school=self.school, name="2026/2027")
        term = Term.objects.create(session=session, name="First Term")
        category = FeeCategory.objects.create(school=self.school, name="Tuition")
        fee = StudentFee.objects.create(student=other_student, term=term, category=category, amount=Decimal("100.00"))
        payment = Payment.objects.create(student=self.student, amount=Decimal("100.00"))
        allocation = PaymentAllocation(payment=payment, student_fee=fee, amount_allocated=Decimal("50.00"))
        with self.assertRaises(ValidationError):
            allocation.full_clean()
