from django.core.management.base import BaseCommand
from core.models import *
from decimal import Decimal
import random
from datetime import date

class Command(BaseCommand):
    help = 'Seeds the database with comprehensive demo data'

    def handle(self, *args, **kwargs):
        self.stdout.write("Deleting old data...")
        School.objects.all().delete()
        
        self.stdout.write("Creating demo data...")
        school = School.objects.create(name="Bright Future Academy", address="12 Education Way, Lagos")
        
        # 1. Sessions and Terms
        session = AcademicSession.objects.create(school=school, name="2024/2025")
        term1 = Term.objects.create(session=session, name="First Term")
        term2 = Term.objects.create(session=session, name="Second Term")
        
        # 2. Classes
        classes = []
        for name in ["JSS1", "JSS2", "JSS3", "SSS1", "SSS2"]:
            classes.append(ClassLevel.objects.create(school=school, name=name))
            
        # 3. Fee Categories
        tuition = FeeCategory.objects.create(school=school, name="Tuition", is_optional=False)
        transport = FeeCategory.objects.create(school=school, name="Transport", is_optional=True)
        uniform = FeeCategory.objects.create(school=school, name="Uniform", is_optional=True)
        
        # 4. Guardians and Students
        guardians = [
            ("Mr. Adewale Johnson", "08031234567", "adewale@email.com"),
            ("Mrs. Chidinma Okafor", "08069876543", "chidinma@email.com"),
            ("Alhaji Musa Abubakar", "08121234567", "musa@email.com"),
        ]
        
        students_data = [
            ("Tunde", "Johnson", "JSS1"), ("Bola", "Johnson", "JSS2"), # Siblings
            ("Chidi", "Okafor", "JSS1"), ("Nneka", "Okafor", "SSS1"), # Siblings
            ("Aisha", "Abubakar", "JSS3"),
            ("Emeka", "Okafor", "JSS1"),
        ]

        # Create guardians
        guardian_objs = [Guardian.objects.create(school=school, name=g[0], phone_number=g[1], email=g[2]) for g in guardians]
        
        # Create students and assign fees
        for i, (first, last, cls_name) in enumerate(students_data):
            # Assign a random guardian, but keep siblings together
            if last == "Johnson": guardian = guardian_objs[0]
            elif last == "Okafor": guardian = guardian_objs[1]
            else: guardian = guardian_objs[2]
            
            cls = ClassLevel.objects.get(name=cls_name)
            student = Student.objects.create(
                guardian=guardian, class_level=cls, first_name=first, last_name=last, 
                admission_number=f"2024/00{i+1}"
            )
            
            # Assign Invoices (Tuition is compulsory, others are random)
            StudentFee.objects.create(student=student, term=term1, category=tuition, amount=Decimal('150000.00'))
            if random.choice([True, False]):
                StudentFee.objects.create(student=student, term=term1, category=transport, amount=Decimal('30000.00'))
            if random.choice([True, False]):
                StudentFee.objects.create(student=student, term=term1, category=uniform, amount=Decimal('25000.00'))

        # 5. Simulate Payments
        self.stdout.write("Simulating payments...")
        for student in Student.objects.all():
            # Some students pay full, some pay partial, some don't pay
            fees = student.fees.all()
            total_owed = sum(f.amount for f in fees)
            
            if total_owed == 0: continue
            
            payment_type = random.choice(['full', 'partial', 'none'])
            
            if payment_type == 'none':
                continue
                
            amount_paid = total_owed if payment_type == 'full' else total_owed / 2
            
            payment = Payment.objects.create(
                guardian=student.guardian, amount=amount_paid, payment_method=random.choice(['Cash', 'Transfer', 'POS'])
            )
            
            # Allocate the payment to the first fee (Tuition)
            if payment_type == 'full':
                for fee in fees:
                    PaymentAllocation.objects.create(payment=payment, student_fee=fee, amount_allocated=fee.amount)
            else:
                tuition_fee = fees.first()
                allocate_amount = min(amount_paid, tuition_fee.amount)
                PaymentAllocation.objects.create(payment=payment, student_fee=tuition_fee, amount_allocated=allocate_amount)

        self.stdout.write(self.style.SUCCESS("Successfully seeded demo data!"))