from io import BytesIO
from decimal import Decimal
from PIL import Image
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.template.loader import render_to_string
from core.models import (
    School, ClassLevel, Student, StaffProfile, AcademicSession, Term, TermEnrollment,
    FeeStructure, FeeCategory, StudentFee, ClassTeacherAssignment, Payment, PaymentAllocation,
)
from core.services import get_current_term, preview_new_term_registration, get_next_class_level
from .models import Portrait, PhotoPolicy


def photo():
    buf = BytesIO()
    Image.new('RGB',(800,600),'#447799').save(buf,format="JPEG",exif=b"Exif\x00\x00metadata")
    return SimpleUploadedFile('test.jpg',buf.getvalue(),content_type='image/jpeg')


class SchoolTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name='Sample College')
        self.group = ClassLevel.objects.create(name='JSS 1A',school=self.school)
        self.student = Student.objects.create(first_name='Ada',last_name='A',class_level=self.group,admission_number='DEMO/1')
        self.next = Student.objects.create(first_name='Bola',last_name='B',class_level=self.group,admission_number='DEMO/2')
        self.user = get_user_model().objects.create_user(username='testuser')
        self.role(StaffProfile.ROLE_OWNER)
        self.client.force_login(self.user)
        self.url = reverse('student_photography')
        self.detail = reverse('student_detail',args=[self.student.pk])
        self.policy = PhotoPolicy.objects.create(school=self.school,enabled=True)
        self.term = Term.objects.create(session=AcademicSession.objects.create(school=self.school,name='2025/2026'), name='Third Term')
        self.new = Term.objects.create(session=AcademicSession.objects.create(school=self.school,name='2026/2027'), name='First Term',is_current=True)
        TermEnrollment.objects.create(term=self.term,student=self.student,class_level=self.group)

    def role(self,role):
        StaffProfile.objects.filter(user=self.user).update(school=self.school,role=role)

    def send(self, **changes):
        data={'action':'save','class':self.group.pk,'student':self.student.pk,'version':'','photo':photo()}
        return self.client.post(self.url,{**data,**changes})

    def test_registry_save_and_next(self):
        self.role(StaffProfile.ROLE_REGISTRAR)
        r=self.send()
        self.assertRedirects(r,self.url+f'?class={self.group.pk}&student={self.next.pk}')
        portrait=Portrait.objects.get()
        self.assertEqual(portrait.updated_by_id,self.user.pk)
        img=Image.open(BytesIO(portrait.jpeg))
        self.assertEqual(img.size,(360,480))
        self.assertFalse(img.getexif())
        self.assertEqual(self.client.get(self.url).context['left'],1)

    def test_off_hides_photos(self):
        self.send()
        self.client.post(self.url,{'action':'disable'})
        self.assertNotContains(self.client.get(self.detail),'data:image/jpeg;base64,')
        self.assertEqual(self.send().status_code,403)
        self.assertEqual(Portrait.objects.count(),1)
        self.client.post(self.url,{'action':'enable'})
        self.assertContains(self.client.get(self.detail),'data:image/jpeg;base64,')

    def test_owner_controls_policy(self):
        self.role(StaffProfile.ROLE_REGISTRAR)
        self.assertEqual(self.client.post(self.url,{'action':'disable'}).status_code,403)

    def test_wrong_school(self):
        c=ClassLevel.objects.create(name='Other',school=School.objects.create(name='Second'))
        self.assertEqual(self.send(**{'class':c.pk}).status_code,404)
        self.assertEqual(self.client.get(self.url,{'class':c.pk}).status_code,404)
        self.assertFalse(Portrait.objects.exists())

    def test_wrong_student_and_withdrawn(self):
        self.student.status=Student.STATUS_WITHDRAWN
        self.student.save()
        self.assertEqual(self.send().status_code,404)
        self.assertEqual(self.send(student='bogus').status_code,404)
        self.assertEqual(self.client.get(self.url).context['total'],1)

    def test_unreadable_file(self):
        self.send(photo=SimpleUploadedFile('fake.jpg',b'bad'))
        self.assertFalse(Portrait.objects.exists())

    def test_existing_and_stale_forms(self):
        self.send()
        version=Portrait.objects.get().updated_at.isoformat()
        self.send(action='remove',version='old')
        self.assertEqual(Portrait.objects.count(),1)
        self.send(version=version)
        current=Portrait.objects.get()
        self.assertNotEqual(current.updated_at.isoformat(),version)
        self.send(action='remove',version=current.updated_at.isoformat())
        self.assertFalse(Portrait.objects.exists())

    def test_denied_to_unassigned_teacher(self):
        self.role(StaffProfile.ROLE_TEACHER)
        self.assertEqual(self.send().status_code,302)
        self.assertEqual(self.client.get(self.detail).status_code,403)
        self.assertFalse(Portrait.objects.exists())

    def test_profile_bursary_and_portal(self):
        self.send()
        self.assertIn("no-store",self.client.get(self.detail)["Cache-Control"])
        self.role(StaffProfile.ROLE_BURSAR)
        self.assertNotContains(self.client.get(self.detail),'data:image/jpeg;base64,')
        self.client.logout()
        session=self.client.session
        session['parent_portal_student_id']=self.student.pk
        session.save()
        self.assertNotContains(self.client.get(reverse("parent_payment_portal")),'data:image/jpeg;base64,')

    def test_reports_and_transcript(self):
        self.send()
        self.school.show_cgpa_on_reports=self.school.show_gpa_insights=False
        self.school.save()
        transcript = self.client.get(reverse("student_transcript",args=[self.student.id]))
        self.assertContains(transcript, 'data:image/jpeg;base64,')
        self.assertNotContains(transcript, 'CGPA')
        self.role(StaffProfile.ROLE_TEACHER)
        ClassTeacherAssignment.objects.create(teacher=self.user,school=self.school,class_level=self.group,term=self.term)
        for mode in ("midterm","terminal"):
            r=self.client.get(reverse('student_report_card',args=[self.student.id]),{'term':self.term.pk,'mode':mode})
            self.assertContains(r,'data:image/jpeg;base64,')
            self.assertNotContains(r,'Term GPA / Cumulative GPA')
            self.assertNotContains(r,'class="tams-insight-strip"')
            self.assertEqual(b'Times Present' in r.content, mode=='terminal')

    def test_zero_scores_print(self):
        row=dict(ca1=Decimal('0.00'),ca2=Decimal('0.00'),exam=Decimal('0.00'),class_lowest=Decimal('0.00'))
        h=render_to_string('core/academics/student_report_card.html',{'mode':'terminal','student':self.student,'report':{'score_rows':[row]}})
        self.assertGreaterEqual(h.count('>0.00</td>'),4)

    def test_class_progression(self):
        def make(n):
            return ClassLevel.objects.create(school=self.school,name=n)
        second=make("JSS 2A")
        self.assertEqual(get_next_class_level(self.group),second)
        a,b=make("SS 1B Science"),make("SS 2B Science")
        self.assertEqual(get_next_class_level(a),b)
        self.assertIsNone(get_next_class_level(make("JSS 3A")))
        for ending in ('A Science','B Science','C Arts','D Commercial'):
            self.assertIsNone(get_next_class_level(make("SS 3"+ending)))

    def test_explicit_current_term(self):
        self.assertEqual(get_current_term(school=self.school),self.new)

    def test_existing_placement_kept(self):
        chosen=ClassLevel.objects.create(school=self.school,name='JSS 2B')
        TermEnrollment.objects.create(student=self.student,term=self.new,class_level=chosen)
        self.assertEqual(preview_new_term_registration(self.new)['candidates'][0]['suggested_class'],chosen)

    def test_missing_selection_blocks_sync(self):
        self.client.post(reverse("new_term_registration"),{'term_id':self.new.pk,'returning_student_ids':[self.student.pk],f'target_class_{self.student.pk}':''})
        self.assertFalse(TermEnrollment.objects.filter(term=self.new).exists())

    def test_invoice_and_print_use_selected_term(self):
        category=FeeCategory.objects.create(school=self.school,name="Tuition")
        FeeStructure.objects.create(term=self.term,category=category,class_level=self.group,amount=500)
        self.student.class_level=ClassLevel.objects.create(school=self.school,name="JSS 2A")
        self.student.save()
        past=StudentFee.objects.create(student=self.student,term=self.new,category=category,amount=300)
        r=self.client.post(reverse('generate_invoices',args=[self.group.pk]),{'term':self.term.pk},follow=True)
        bill=StudentFee.objects.get(term=self.term)
        self.assertEqual(bill.student_id,self.student.pk)
        self.assertContains(r,bill.invoice_number)
        self.assertNotContains(r,past.invoice_number)
        self.assertFalse(StudentFee.objects.filter(student=self.next).exists())

    def test_ledger_excludes_voids(self):
        category=FeeCategory.objects.create(school=self.school,name='Tuition')
        fee=StudentFee.objects.create(student=self.student,category=category,amount=500,term=self.term)
        for status in (Payment.STATUS_VOID,Payment.STATUS_ACTIVE):
            pay=Payment.objects.create(student=self.student,amount=150,status=status,recorded_by=self.user)
            PaymentAllocation.objects.create(student_fee=fee,payment=pay,amount_allocated=150)
        r=self.client.get(self.detail)
        self.assertEqual(r.context['outstanding_balance'],350)

    def test_historical_dashboard_and_voided_allocation(self):
        fee = StudentFee.objects.create(student=self.student, category=FeeCategory.objects.create(
            school=self.school, name="Tuition"), term=self.term, amount=500, discount_amount=50)
        for status in (Payment.STATUS_VOID, Payment.STATUS_ACTIVE):
            payment = Payment.objects.create(student=self.student, amount=150, status=status, recorded_by=self.user)
            PaymentAllocation.objects.create(student_fee=fee, payment=payment, amount_allocated=150)
        self.student.class_level = ClassLevel.objects.create(school=self.school, name="JSS 2A")
        self.student.save()
        data = self.client.get(reverse("dashboard"), {"term": self.term.pk}).context
        self.assertEqual(data["total_outstanding"], 300)
        row = next(r for r in data["class_data"] if r["class_obj"] == self.group)
        self.assertEqual((row["expected"],row["collected"],row["student_count"]), (450,150,1))

    def test_stock_is_rechecked_before_issue(self):
        from core.models import InventoryItem, InventoryIssue
        from core.services import issue_inventory_to_student
        item = InventoryItem.objects.create(school=self.school, name="Tie", stock_quantity=1, unit_price=25)
        stale = InventoryItem.objects.get(pk=item.pk)
        issue_inventory_to_student(item,self.student,1,self.term,issued_by=self.user)
        with self.assertRaisesRegex(ValueError, 'Insufficient stock'):
            issue_inventory_to_student(stale,self.next,1,self.term,issued_by=self.user)
        self.assertEqual(InventoryIssue.objects.count(), 1)

    def test_historical_roster_does_not_create_enrollments(self):
        TermEnrollment.objects.all().delete()
        self.client.get(reverse("student_list"),{"term_id":self.term.pk})
        self.assertFalse(TermEnrollment.objects.exists())

    def test_zero_maximum_never_adds_old_mark(self):
        from types import SimpleNamespace
        from core.academic_services import _score_for_mode
        scheme = SimpleNamespace(max_ca1=20, max_ca2=0, max_exam=80, midterm_uses_ca1_only=False)
        score = SimpleNamespace(ca1_score=18,ca2_score=15,exam_score=55)
        self.assertEqual(_score_for_mode(score,scheme,True),(True,18,20))
        self.assertEqual(_score_for_mode(score,scheme,False),(True,73,100))

    def test_registration_overrides_used_in_class_rank(self):
        from core.academic_services import build_student_term_report
        from core.models import ClassSubject, Subject, StudentSubject, SubjectScore, AssessmentScheme
        TermEnrollment.objects.create(student=self.next,term=self.term,class_level=self.group)
        AssessmentScheme.objects.create(school=self.school,class_level=self.group,term=self.term,
                                        max_ca1=15,max_ca2=15,max_exam=70)
        maths, art, music = [Subject.objects.create(school=self.school,name=name)
                             for name in ("Maths","Art","Music")]
        for subject in (maths,art):
            ClassSubject.objects.create(school=self.school,class_level=self.group,subject=subject)
        StudentSubject.objects.create(student=self.next,subject=art,term=self.term,is_active=False)
        StudentSubject.objects.create(student=self.next,subject=music,term=self.term,is_active=True)
        for student, subject, mark in [(self.student,maths,40),(self.student,art,40),
                                       (self.next,maths,50),(self.next,music,50)]:
            SubjectScore.objects.create(student=student,term=self.term,subject=subject,
                                        ca1_score=10,ca2_score=10,exam_score=mark)
        report = build_student_term_report(self.student,self.term,include_track_guidance=False)
        self.assertTrue(report["class_position_label"].lower().startswith("2"))

    def test_registry_term_and_billing_link(self):
        url=reverse("registry_settings")
        data={"session":self.new.session_id,"name":"Second Term","add_term":"1"}
        self.assertEqual(self.client.post(url,data).status_code,302)
        second=Term.objects.get(name="Second Term")
        self.assertEqual(second.previous_billing_term_id,self.new.pk)
        self.client.post(url,data)
        self.assertEqual(Term.objects.filter(name="Second Term").count(),1)
        self.client.post(url,{"make_current":second.pk})
        self.assertEqual(Term.objects.get(is_current=True),second)
        self.assertEqual(get_current_term(self.school),second)

    def test_payments_follow_one_invoice_across_terms(self):
        from core.services import rollover_term_balances, get_student_portal_fee_items
        category = FeeCategory.objects.create(school=self.school,name="Tuition")
        fee = StudentFee.objects.create(student=self.student, term=self.term, category=category, amount=10000)
        second = Term.objects.create(session=self.new.session, name="Second Term")
        self.assertTrue(rollover_term_balances(self.term,self.new))
        self.assertFalse(rollover_term_balances(self.term,self.new))
        self.assertTrue(rollover_term_balances(self.new,second))
        self.assertEqual(StudentFee.objects.count(),1)
        self.assertEqual(self.client.get(self.detail).context["outstanding_balance"],10000)
        pay = Payment.objects.create(student=self.student, amount=4000, recorded_by=self.user)
        PaymentAllocation.objects.create(payment=pay,student_fee=fee,amount_allocated=4000)
        self.assertEqual(get_student_portal_fee_items(self.student,second)["total_open_balance"],6000)
        pay.status = Payment.STATUS_VOID
        pay.save()
        self.assertEqual(get_student_portal_fee_items(self.student,second)["total_open_balance"],10000)
        with self.assertRaises(ValueError):
            rollover_term_balances(second,self.term)

    def test_legacy_invoices_remain_separate_and_review_is_read_only(self):
        from core.services import rollover_term_balances
        from django.core.management import call_command
        from io import StringIO
        legacy = FeeCategory.objects.create(school=self.school,name="Previous Term Arrears")
        fee = StudentFee.objects.create(student=self.student,term=self.new,category=legacy,amount=2000)
        with self.assertRaises(ValueError):
            rollover_term_balances(self.term,self.new)
        out = StringIO()
        call_command("review_arrears",stdout=out)
        self.assertIn("found: 1. Open: 1",out.getvalue())
        self.assertNotIn(fee.invoice_number,out.getvalue())
        self.assertEqual(StudentFee.objects.get().amount,2000)

    def test_terminal_register_and_manual_override(self):
        from datetime import date, timedelta
        from core.models import DailyAttendance, TermAttendanceSummary
        from core.academic_services import get_term_attendance_summary
        args = dict(student=self.student, class_level=self.group, term=self.term)
        for i in range(5):
            DailyAttendance.objects.create(**args, date=date(2026, 1, 5)+timedelta(days=i))
        report = get_term_attendance_summary(self.student, self.term)
        self.assertEqual((report['times_school_opened'],report['times_present']), (10,10))
        TermAttendanceSummary.objects.create(**args, times_school_opened=10, times_present=9)
        self.assertEqual(get_term_attendance_summary(self.student,self.term)['times_present'],9)
        with self.assertNumQueries(0):
            self.assertIsNone(get_term_attendance_summary(self.student,self.term,'midterm')['times_present'])

    def test_parent_portal_only_shows_linked_terms(self):
        from core.services import rollover_term_balances
        cat = FeeCategory.objects.create(school=self.school,name="Tuition")
        fee = StudentFee.objects.create(student=self.student, term=self.term, category=cat, amount=5000)
        later = Term.objects.create(session=self.new.session, name="Second Term")
        future = StudentFee.objects.create(student=self.student, term=later, category=cat, amount=1000)
        self.client.logout()
        session = self.client.session
        session["parent_portal_student_id"] = self.student.pk
        session.save()
        url = reverse("parent_payment_portal")
        self.assertNotContains(self.client.get(url),fee.invoice_number)
        rollover_term_balances(self.term,self.new)
        response = self.client.get(url)
        self.assertContains(response,fee.invoice_number)
        self.assertNotContains(response,future.invoice_number)
        self.assertEqual(response.context["portal_data"]["total_open_balance"],5000)

    def test_seed_instalments_do_not_overpay_the_first_item(self):
        from random import Random
        from seed_demo import settle_fees
        from core.services import get_student_fee_balance
        from core.models import BankAccount
        student = Student.objects.create(pk=105,first_name="Seed",last_name="Example",
                                         class_level=self.group,admission_number="DEMO/105")
        fees = [StudentFee.objects.create(student=student,term=self.term,amount=500,
                category=FeeCategory.objects.create(school=self.school,name=name))
                for name in ("Tuition", "Exam")]
        bank=BankAccount.objects.create(school=self.school,bank_name="Test",account_number="0000000000")
        for _ in range(2):
            settle_fees(fees,[bank],self.user,Random(1))
            self.assertEqual([get_student_fee_balance(f) for f in fees], [0,150])
            self.assertEqual(Payment.objects.count(),2)

    def test_disabled_component_agrees_on_all_sheets(self):
        from core.academic_services import build_class_broadsheet, build_subject_broadsheet, build_student_term_report
        from core.models import Subject, ClassSubject, AssessmentScheme, SubjectScore
        subject = Subject.objects.create(school=self.school,name="Maths")
        ClassSubject.objects.create(school=self.school,subject=subject,class_level=self.group)
        AssessmentScheme.objects.create(school=self.school,class_level=self.group,term=self.term,
                                        max_ca1=20,max_ca2=0,max_exam=80,midterm_uses_ca1_only=False)
        SubjectScore.objects.create(student=self.student,subject=subject,term=self.term,
                                    ca1_score=18,ca2_score=12,exam_score=55)
        for mode,expected in (("midterm",18),("terminal",73)):
            report=build_student_term_report(self.student,self.term,mode,include_track_guidance=False)
            _,rows=build_class_broadsheet(self.group,self.term,mode)
            by_subject=build_subject_broadsheet(subject,self.group,self.term,mode)
            self.assertEqual(report["total_obtained"],expected)
            self.assertEqual(rows[0]["total_obtained"],expected)
            self.assertEqual(by_subject["rows"][0]["total"],expected)
