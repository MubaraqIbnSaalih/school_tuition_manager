from django.db import models
import uuid
from django.utils import timezone

class School(models.Model):
    name = models.CharField(max_length=255)
    address = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name

class ClassLevel(models.Model):
    school = models.ForeignKey(School, on_delete=models.CASCADE)
    name = models.CharField(max_length=50) # e.g., "JSS1", "Primary 1"

    def __str__(self):
        return f"{self.name} ({self.school.name})"

class Guardian(models.Model):
    school = models.ForeignKey(School, on_delete=models.CASCADE)
    name = models.CharField(max_length=255)
    phone_number = models.CharField(max_length=20)
    email = models.EmailField(blank=True, null=True)

    def __str__(self):
        return self.name

class Student(models.Model):
    guardian = models.ForeignKey(Guardian, on_delete=models.CASCADE, related_name='students')
    class_level = models.ForeignKey(ClassLevel, on_delete=models.SET_NULL, null=True) # Now a dropdown
    first_name = models.CharField(max_length=100)
    middle_name = models.CharField(max_length=100, blank=True, null=True)
    last_name = models.CharField(max_length=100)
    admission_number = models.CharField(max_length=50, unique=True)

    def __str__(self):
        return f"{self.first_name} {self.last_name} ({self.admission_number})"

class AcademicSession(models.Model):
    school = models.ForeignKey(School, on_delete=models.CASCADE)
    name = models.CharField(max_length=50) # e.g., "2023/2024"

    def __str__(self):
        return self.name

class Term(models.Model):
    TERM_CHOICES = (
        ('First Term', 'First Term'),
        ('Second Term', 'Second Term'),
        ('Third Term', 'Third Term'),
    )
    session = models.ForeignKey(AcademicSession, on_delete=models.CASCADE)
    name = models.CharField(max_length=50, choices=TERM_CHOICES) # Now a dropdown

    def __str__(self):
        return f"{self.name} - {self.session.name}"

class FeeCategory(models.Model):
    school = models.ForeignKey(School, on_delete=models.CASCADE)
    name = models.CharField(max_length=100) 
    parent_category = models.ForeignKey('self', on_delete=models.SET_NULL, blank=True, null=True, related_name='sub_categories')
    is_optional = models.BooleanField(default=False)

    class Meta:
        verbose_name = "Fee Category"
        verbose_name_plural = "Fee Categories" # Fixes the spelling!

    def __str__(self):
        if self.parent_category:
            return f"{self.parent_category.name} -> {self.name}"
        return self.name

class StudentFee(models.Model):
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='fees')
    term = models.ForeignKey(Term, on_delete=models.CASCADE)
    category = models.ForeignKey(FeeCategory, on_delete=models.CASCADE)
    amount = models.DecimalField(max_digits=10, decimal_places=2) 

    class Meta:
        unique_together = ('student', 'term', 'category')

    def __str__(self):
        return f"{self.student.first_name} - {self.category.name} ({self.term.name}): NGN {self.amount}"

class Payment(models.Model):
    guardian = models.ForeignKey(Guardian, on_delete=models.CASCADE, related_name='payments')
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    payment_datetime = models.DateTimeField(default=timezone.now) 
    payment_method = models.CharField(max_length=50, default='Cash') 
    # Auto-generates a reference number like 'REF-8A2B9C' if left blank
    reference_number = models.CharField(max_length=100, blank=True, unique=True) 
    
    def save(self, *args, **kwargs):
        if not self.reference_number:
            self.reference_number = f"REF-{uuid.uuid4().hex[:6].upper()}"
        super().save(*args, **kwargs)
    
    def __str__(self):
        return f"{self.reference_number} - NGN {self.amount} by {self.guardian.name}"

class PaymentAllocation(models.Model):
    payment = models.ForeignKey(Payment, on_delete=models.CASCADE, related_name='allocations')
    student_fee = models.ForeignKey(StudentFee, on_delete=models.CASCADE, related_name='allocations')
    amount_allocated = models.DecimalField(max_digits=10, decimal_places=2)
    
    def __str__(self):
        return f"NGN {self.amount_allocated} for {self.student_fee.student.first_name}"

class FeeStructure(models.Model):
    class_level = models.ForeignKey(ClassLevel, on_delete=models.CASCADE, related_name='fee_structures')
    term = models.ForeignKey(Term, on_delete=models.CASCADE)
    category = models.ForeignKey(FeeCategory, on_delete=models.CASCADE)
    amount = models.DecimalField(max_digits=10, decimal_places=2)

    class Meta:
        unique_together = ('class_level', 'term', 'category')

    def __str__(self):
        return f"{self.class_level.name} - {self.category.name} ({self.term.name}): NGN {self.amount}"