"""Small regression tests. The full dataset is validated by demo_school.py --check."""

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from core import models as m
from mbc_catalogue import class_names, subjects_for_class
from mbc_seed import HOMEROOMS, SPECIALISTS, STAFF, curriculum, instructor
from mbc_verify import signature
from core.academic_services import can_manage_attendance


class MbcRosterTests(SimpleTestCase):
    def test_one_unique_teacher_per_arm(self):
        self.assertEqual(len(HOMEROOMS), 21)
        self.assertEqual([arm for arm, _ in HOMEROOMS], class_names())
        names = {login for _, login in HOMEROOMS}
        self.assertEqual(len(names), 21)
        self.assertTrue(names.isdisjoint(SPECIALISTS))
        self.assertEqual(len(STAFF), 30)
        self.assertEqual({u for u, r in STAFF.items() if r == "TEACHER"}, names | set(SPECIALISTS))

    def test_all_specialists_and_electives_are_covered(self):
        assigned = set()
        for arm, _ in HOMEROOMS:
            offered = curriculum(arm)
            for subject in offered:
                name = instructor(arm, subject)
                self.assertEqual(STAFF[name], "TEACHER")
                assigned.add(name)
            for serial in (1, 2, 3):
                selected = subjects_for_class(arm, serial)
                self.assertTrue(set(selected) <= set(offered))
                self.assertEqual(len(set(selected)), len(selected))
                if arm.startswith("JSS"):
                    self.assertIn("Social Studies", selected)
                    self.assertIn("Civic Education", selected)
                    self.assertEqual(sum(s.endswith("Religious Studies") for s in selected), 1)
        self.assertTrue(set(SPECIALISTS) <= assigned)
        self.assertNotIn("kelechi.umeh", assigned)


class MbcScopeTests(TestCase):
    def setUp(self):
        self.school = m.School.objects.create(name="Test")
        self.teacher = get_user_model().objects.create_user(username="class.teacher")
        m.StaffProfile.objects.update_or_create(
            user=self.teacher, defaults={"school": self.school, "role": "TEACHER"}
        )
        self.cls = m.ClassLevel.objects.create(school=self.school, name="JSS 1A")
        self.other = m.ClassLevel.objects.create(school=self.school, name="JSS 2A")
        self.subject = m.Subject.objects.create(school=self.school, name="Mathematics")
        session = m.AcademicSession.objects.create(school=self.school, name="2026/2027")
        self.now = m.Term.objects.create(session=session, name="Second Term", is_current=True)
        self.past = m.Term.objects.create(session=session, name="First Term")
        for term, arm in [(self.past, self.other), (self.now, self.cls)]:
            fields = dict(teacher=self.teacher, school=self.school, class_level=arm, term=term)
            m.ClassTeacherAssignment.objects.create(**fields)
            m.SubjectTeacherAssignment.objects.create(**fields, subject=self.subject)

    def test_only_selected_term_assignments_listed(self):
        self.client.force_login(self.teacher)
        for term, arm in [(self.now, self.cls), (self.past, self.other)]:
            page = self.client.get(reverse("academics_home"), {"term": term.pk})
            self.assertEqual(page.status_code, 200)
            for key in ("my_class_assignments", "my_subject_assignments"):
                self.assertEqual([a.class_level_id for a in page.context[key]], [arm.pk])
        self.assertTrue(can_manage_attendance(self.teacher, self.cls, self.now))
        self.assertFalse(can_manage_attendance(self.teacher, self.other, self.now))

    def test_standing_assignment_is_visible(self):
        m.ClassTeacherAssignment.objects.filter(term=self.now).update(term=None)
        self.client.force_login(self.teacher)
        page = self.client.get(reverse("academics_home"), {"term": self.now.pk})
        self.assertEqual([a.class_level for a in page.context["my_class_assignments"]], [self.cls])
        self.assertIn(self.cls, page.context["accessible_classes"])

    def test_ignore_password_but_detect_a_roster_edit(self):
        saved = signature()
        self.teacher.set_unusable_password()
        self.teacher.save(update_fields=["password"])
        self.assertEqual(signature(), saved)
        m.ClassTeacherAssignment.objects.filter(term=self.now).update(is_active=False)
        self.assertNotEqual(signature()["roster"], saved["roster"])
