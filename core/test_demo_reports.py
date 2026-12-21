from io import StringIO
from unittest.mock import patch
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from .academic_services import build_student_term_report, get_student_registered_subjects
from .models import (
    AcademicSession, AssessmentScheme, ClassLevel, ClassSubject, School, StaffProfile,
    Student, StudentSubject, Subject, SubjectScore, Term, TermEnrollment,
)


class DemoReportsTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Matrix Bolt College")
        owner = get_user_model().objects.create_user("demo_mbc_proprietor")
        StaffProfile.objects.update_or_create(user=owner,defaults={"school":self.school,"role":"OWNER"})
        self.level = ClassLevel.objects.create(school=self.school,name="JSS 1A")
        session = AcademicSession.objects.create(school=self.school,name="2026/2027")
        self.term = Term.objects.create(session=session,name="First Term",is_current=True)
        self.student = Student.objects.create(admission_number="MBC-DEMO/00001",first_name="Test",
                                              last_name="One",class_level=self.level)
        TermEnrollment.objects.create(student=self.student,term=self.term,class_level=self.level)
        self.old, self.civic, self.social = [
            Subject.objects.create(name=name,school=self.school)
            for name in ("Civic & Social Studies", "Civic Education", "Social Studies")
        ]
        self.legacy = ClassSubject.objects.create(subject=self.old,school=self.school,class_level=self.level)
        self.split(self.term)

    def split(self, term):
        for subject in [self.civic, self.social]:
            ClassSubject.objects.create(subject=subject,school=self.school,class_level=self.level,term=term)

    def run_repair(self, apply=True):
        output=StringIO()
        call_command("repair_demo_reports",apply=apply,stdout=output)
        return output.getvalue()

    def test_preview_writes_nothing(self):
        self.assertIn("duplicates=1", self.run_repair(False))
        self.assertFalse(SubjectScore.objects.exists())
        self.assertFalse(StudentSubject.objects.exists())
        self.legacy.refresh_from_db()
        self.assertTrue(self.legacy.is_compulsory)

    def test_remove_only_redundant_combined_and_recompute(self):
        StudentSubject.objects.create(student=self.student,subject=self.old,is_active=True)
        score=SubjectScore.objects.create(student=self.student,subject=self.civic,term=self.term,
                                          ca1_score=0,ca2_score=11,exam_score=None)
        self.assertIn("pending=0",self.run_repair())
        score.refresh_from_db()
        self.assertEqual((score.ca1_score,score.ca2_score),(0,11))
        self.assertIsNotNone(score.exam_score)
        self.assertFalse(SubjectScore.objects.filter(subject=self.old).exists())
        report=build_student_term_report(self.student,self.term,include_track_guidance=False)
        self.assertTrue(report["results_complete"])
        self.assertEqual(report["registered_subject_count"],2)
        self.assertIsNotNone(report["term_gpa"])
        self.assertIsNotNone(report["cgpa"])
        self.assertNotEqual(report["class_position_label"],"Pending")
        before=list(SubjectScore.objects.values())
        self.assertIn("Before reports=1 duplicates=0",self.run_repair())
        self.assertEqual(list(SubjectScore.objects.values()),before)

    def test_combined_only_history_is_preserved(self):
        earlier=Term.objects.create(session=AcademicSession.objects.create(
            school=self.school,name="2025/2026"),name="Third Term")
        TermEnrollment.objects.create(student=self.student,term=earlier,class_level=self.level)
        StudentSubject.objects.create(student=self.student,subject=self.old,is_active=True)
        saved=SubjectScore.objects.create(student=self.student,term=earlier,subject=self.old,
                                          ca1_score=10,ca2_score=14,exam_score=55)
        self.run_repair()
        self.assertEqual(list(get_student_registered_subjects(self.student,earlier)),[self.old])
        self.assertEqual(set(get_student_registered_subjects(self.student,self.term)),{self.civic,self.social})
        saved.refresh_from_db()
        self.assertEqual(saved.total_score,79)

    def test_combined_with_entered_mark_is_preserved(self):
        score=SubjectScore.objects.create(student=self.student,term=self.term,subject=self.old,exam_score=0)
        self.run_repair()
        score.refresh_from_db()
        self.assertEqual(score.exam_score,0)
        self.assertIsNotNone(score.ca1_score)
        self.assertIn(self.old,get_student_registered_subjects(self.student,self.term))

    def test_respects_custom_scheme_and_disabled_components(self):
        AssessmentScheme.objects.create(school=self.school,term=self.term,class_level=self.level,
                                        max_ca1=Decimal("10"),max_ca2=0,max_exam=Decimal("40"))
        self.run_repair()
        for score in SubjectScore.objects.all():
            self.assertIsNone(score.ca2_score)
            self.assertTrue(0 <= score.ca1_score <= 10)
            self.assertTrue(0 <= score.exam_score <= 40)

    def test_foreign_student_blocks_all_changes(self):
        Student.objects.create(admission_number="OTHER",first_name="Sample",last_name="Two",class_level=self.level)
        with self.assertRaises(CommandError):
            self.run_repair()
        self.assertFalse(SubjectScore.objects.exists())

    def test_refuses_second_school(self):
        School.objects.create(name="Real school")
        with self.assertRaises(CommandError):
            self.run_repair()

    def test_refuses_unrecognised_pending_course(self):
        extra=Subject.objects.create(school=self.school,name="Course outside demo")
        StudentSubject.objects.create(student=self.student,subject=extra,term=self.term)
        with self.assertRaises(CommandError):
            self.run_repair()
        self.assertFalse(SubjectScore.objects.exists())

    def test_transaction_rolls_back_if_validation_fails(self):
        from core.management.commands import repair_demo_reports as module
        original=module.scan
        def fail_validation(*args):
            if args[-1]:
                return original(*args)
            raise CommandError("Forced verification failure")
        with patch.object(module,"scan",side_effect=fail_validation),self.assertRaises(CommandError):
            self.run_repair()
        self.legacy.refresh_from_db()
        self.assertTrue(self.legacy.is_compulsory)
        self.assertFalse(StudentSubject.objects.exists())
        self.assertFalse(SubjectScore.objects.exists())

    def test_render_actions_require_demo_host(self):
        import render_demo
        with patch.dict("os.environ",{"TAMS_DEMO_REFRESH":"REPAIR-REPORTS",
                                      "RENDER_EXTERNAL_HOSTNAME":"client.invalid"}):
            with self.assertRaises(SystemExit):
                render_demo.main()

    def test_render_report_actions_do_not_invoke_reseed(self):
        import render_demo
        with patch.dict("os.environ",{"TAMS_DEMO_REFRESH":"CHECK-REPORTS",
                                     "RENDER_EXTERNAL_HOSTNAME":render_demo.DEMO_HOST,
                                     "DATABASE_URL":"local-test-only"}), \
                patch("django.db.connection.vendor","postgresql"), \
                patch("django.core.management.call_command") as mocked,patch("seed_demo.run") as reseed, \
                patch("sys.stdout",new_callable=StringIO):
            render_demo.main()
            mocked.assert_called_once_with("repair_demo_reports",apply=False)
            with patch.dict("os.environ",{"TAMS_DEMO_REFRESH":"REPAIR-REPORTS"}):
                render_demo.main()
                mocked.assert_called_with("repair_demo_reports",apply=True)
            reseed.assert_not_called()

    def test_old_504_subject_names_supported_for_active_demo_enrolments(self):
        for name in ("Cultural & Creative Arts", "Animal Husbandry", "Data Processing", "Marketing"):
            subject = Subject.objects.create(school=self.school, name=name)
            StudentSubject.objects.create(student=self.student, term=self.term, subject=subject)
        self.student.admission_number = "MBC/2026/001"
        self.student.save()
        self.assertIn("pending=0", self.run_repair())
        report = build_student_term_report(self.student, self.term, include_track_guidance=False)
        self.assertTrue(report["results_complete"])
        self.assertEqual(report["registered_subject_count"], 6)

    def test_withdrawn_legacy_student_receives_no_synthetic_marks(self):
        other = Student.objects.create(
            admission_number="MBC/2026/040", first_name="Left", last_name="School",
            class_level=self.level, status=Student.STATUS_WITHDRAWN,
        )
        TermEnrollment.objects.create(student=other, class_level=self.level, term=self.term,
                                      status=Student.STATUS_WITHDRAWN)
        course = Subject.objects.create(school=self.school, name="Data Processing")
        StudentSubject.objects.create(student=other, subject=course)
        out = self.run_repair()
        self.assertIn("reports=1 ", out)
        self.assertIn("skipped_inactive=1", out)
        self.assertIn("pending=0", out)
        self.assertFalse(SubjectScore.objects.filter(student=other).exists())
        self.assertFalse(StudentSubject.objects.filter(student=other, subject=self.old).exists())
        self.assertEqual(SubjectScore.objects.filter(student=self.student).count(), 2)

    def test_preview_lists_unknown_subjects_without_exposing_students(self):
        for name in ("Local course", "Other course"):
            extra = Subject.objects.create(school=self.school, name=name)
            StudentSubject.objects.create(student=self.student, subject=extra)
        out = self.run_repair(False)
        self.assertIn("Local course", out)
        self.assertIn("Other course", out)
        self.assertNotIn(self.student.admission_number, out)
        self.assertFalse(SubjectScore.objects.exists())
        with self.assertRaisesRegex(CommandError, "Local course"):
            self.run_repair()
        self.assertFalse(SubjectScore.objects.exists())
        self.legacy.refresh_from_db()
        self.assertTrue(self.legacy.is_compulsory)

    def test_render_pauses_when_subject_still_unknown(self):
        from .management.commands.repair_demo_reports import UnrecognisedCourses
        import render_demo
        with patch.dict("os.environ", {"TAMS_DEMO_REFRESH": "REPAIR-REPORTS",
                                      "RENDER_EXTERNAL_HOSTNAME": render_demo.DEMO_HOST,
                                      "DATABASE_URL": "local-test-only"}), \
             patch("django.db.connection.vendor", "postgresql"), \
             patch("django.core.management.call_command", side_effect=UnrecognisedCourses("Local course")), \
             patch("sys.stdout", new_callable=StringIO) as out:
            render_demo.main()
            self.assertIn("REPAIR PAUSED", out.getvalue())
            self.assertIn("Local course", out.getvalue())
            self.assertNotIn("Report action complete", out.getvalue())
