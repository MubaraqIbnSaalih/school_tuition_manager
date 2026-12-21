"""Regression tests for the school bursary correction workflow."""
from io import BytesIO

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from .models import (
    AcademicSession, ClassLevel, FeeCategory, Guardian, Payment, PaymentAllocation,
    School, StaffProfile, Student, StudentFee, Term,
)
from .services import get_student_fee_balance, user_can_void_payments, void_payment


class PaymentVoidTests(TestCase):
    def user(self, name, role, school):
        u = get_user_model().objects.create_user(username=name)
        StaffProfile.objects.update_or_create(user=u, defaults={"school": school, "role": role})
        return get_user_model().objects.get(pk=u.pk)

    def setUp(self):
        self.school = School.objects.create(name="North")
        self.other = School.objects.create(name="South")
        self.bursar = self.user("bursar", StaffProfile.ROLE_BURSAR, self.school)
        self.owner = self.user("owner", StaffProfile.ROLE_OWNER, self.school)
        level = ClassLevel.objects.create(school=self.school, name="JSS 2")
        term = Term.objects.create(
            session=AcademicSession.objects.create(school=self.school, name="2026/27"),
            name="First Term", is_current=True,
        )
        self.student = Student.objects.create(
            class_level=level, admission_number="DEMO-1", first_name="Demo", last_name="Student",
        )
        self.payment = Payment.objects.create(student=self.student, amount=40000, recorded_by=self.bursar)
        self.fees = []
        for name, amount, paid in (("Tuition", 80000, 30000), ("Books", 20000, 10000)):
            fee = StudentFee.objects.create(student=self.student, term=term, amount=amount,
                                            category=FeeCategory.objects.create(school=self.school, name=name))
            self.fees.append(fee)
            PaymentAllocation.objects.create(payment=self.payment, student_fee=fee, amount_allocated=paid)
        self.url = reverse("void_payment", args=[self.payment.pk])
        self.detail = reverse("payment_detail", args=[self.payment.pk])
        self.client.force_login(self.bursar)

    def test_bursar_can_void_own_payment_without_approval(self):
        self.assertTrue(self.bursar.staff_profile.can_void_payments)
        self.assertContains(self.client.get(self.detail), 'name="void_reason"')
        self.assertEqual([get_student_fee_balance(f) for f in self.fees], [50000, 10000])
        original = self.payment.reference_number
        start = timezone.now()
        result = self.client.post(self.url, {"void_reason": " Duplicate receipt "}, follow=True)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, Payment.STATUS_VOID)
        self.assertEqual(self.payment.voided_by, self.bursar)
        self.assertEqual(self.payment.recorded_by, self.bursar)
        self.assertEqual(self.payment.reference_number, original)
        self.assertEqual(self.payment.void_reason, "Duplicate receipt")
        self.assertTrue(start <= self.payment.voided_at <= timezone.now())
        self.assertEqual(self.payment.allocations.count(), 2)
        self.assertEqual([get_student_fee_balance(f) for f in self.fees], [80000, 20000])
        self.assertContains(result, "Voided at")
        self.assertNotContains(result, 'name="void_reason"')
        self.assertContains(self.client.get(reverse("print_receipt", args=[self.payment.pk])), "VOIDED RECEIPT")
        self.assertContains(self.client.get(reverse("payment_list"), {"status": "VOID"}), original)

    def test_colleague_and_original_recorder_are_distinct_in_workbook(self):
        second = self.user("colleague", StaffProfile.ROLE_BURSAR, self.school)
        self.client.force_login(second)
        self.client.post(self.url, {"void_reason": "=duplicate"})
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.voided_by, second)
        self.assertEqual(self.payment.recorded_by, self.bursar)
        response = self.client.get(reverse("export_payments_csv"))
        ws = load_workbook(BytesIO(response.content)).active
        self.assertEqual(ws["J8"].value, "bursar")
        self.assertEqual(ws["K8"].value, "colleague")
        self.assertEqual(ws["L8"].value, timezone.localtime(self.payment.voided_at).strftime("%Y-%m-%d %H:%M:%S %Z"))
        self.assertEqual(ws["M8"].value, "=duplicate")
        self.assertEqual(ws["M8"].data_type, "s")
        self.assertEqual(ws["H9"].value, 0)

    def test_owner_can_void_and_stale_request_cannot_overwrite(self):
        stale = Payment.objects.get(pk=self.payment.pk)
        self.client.force_login(self.owner)
        self.client.post(self.url, {"void_reason": "First reason"})
        self.payment.refresh_from_db()
        stamp = self.payment.voided_at
        self.assertIsNotNone(stamp)
        with self.assertRaisesRegex(ValueError, "already"):
            void_payment(stale, "Second reason", self.bursar)
        self.payment.refresh_from_db()
        self.assertEqual((self.payment.voided_by, self.payment.void_reason, self.payment.voided_at),
                         (self.owner, "First reason", stamp))

    def test_superuser_with_selected_school(self):
        admin = get_user_model().objects.create_superuser(username="technical")
        self.client.force_login(admin)
        session = self.client.session
        session["active_school_id"] = self.school.pk
        session.save()
        self.client.post(self.url, {"void_reason": "Confirmed duplicate"})
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.voided_by, admin)

    def test_reason_required_and_get_has_no_effect(self):
        self.client.get(self.url)
        self.client.post(self.url, {"void_reason": "  "})
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, Payment.STATUS_ACTIVE)
        self.assertIsNone(self.payment.voided_at)

    def test_no_other_roles_or_missing_school(self):
        for role in ("REGISTRAR", "TEACHER", "HEAD_TEACHER", "VIEWER", "BURSAR"):
            with self.subTest(role=role):
                u = self.user(role+"-test", role, self.school if role != "BURSAR" else None)
                self.assertFalse(user_can_void_payments(u))
                self.client.force_login(u)
                self.client.post(self.url, {"void_reason": "Denied"})
                with self.assertRaises(PermissionDenied):
                    void_payment(self.payment, "Denied", u)
                self.payment.refresh_from_db()
                self.assertEqual(self.payment.status, Payment.STATUS_ACTIVE)

    def test_disabled_module(self):
        self.school.enable_bursary_module = False
        self.school.save()
        self.client.post(self.url, {"void_reason": "Denied"})
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, Payment.STATUS_ACTIVE)

    def test_other_school_cannot_void_even_through_old_delete_url(self):
        outsider = self.user("outsider", "BURSAR", self.other)
        self.client.force_login(outsider)
        for url in (self.url, reverse("delete_payment", args=[self.payment.pk])):
            self.assertEqual(self.client.post(url, {"void_reason": "Denied"}).status_code, 404)
        with self.assertRaises(PermissionDenied):
            void_payment(self.payment, "Denied", outsider)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, Payment.STATUS_ACTIVE)

    def test_conflicting_school_links_are_rejected(self):
        self.payment.guardian = Guardian.objects.create(school=self.other, name="Other")
        self.payment.save()
        self.assertEqual(self.client.post(self.url, {"void_reason": "Mixed"}).status_code, 403)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, Payment.STATUS_ACTIVE)

    def test_missing_historical_time_stays_unknown(self):
        Payment.objects.filter(pk=self.payment.pk).update(status="VOID", void_reason="Old void")
        self.payment.refresh_from_db()
        self.payment.save()
        self.payment.refresh_from_db()
        self.assertIsNone(self.payment.voided_at)
        self.assertContains(self.client.get(self.detail), "Time unavailable")

    def test_cannot_use_stale_role_or_missing_actor(self):
        self.assertTrue(user_can_void_payments(self.bursar))
        StaffProfile.objects.filter(user=self.bursar).update(role="TEACHER")
        for actor in (self.bursar, None):
            with self.assertRaises(PermissionDenied):
                void_payment(self.payment, "Denied", actor)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, Payment.STATUS_ACTIVE)

    def test_direct_status_save_also_stores_timestamp(self):
        self.payment.status = "VOID"
        self.payment.void_reason = "Duplicate receipt"
        self.payment.voided_by = self.owner
        self.payment.save(update_fields=["status", "void_reason", "voided_by"])
        self.payment.refresh_from_db()
        self.assertIsNotNone(self.payment.voided_at)
