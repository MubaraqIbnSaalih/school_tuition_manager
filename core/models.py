from django.db import models
from django.utils import timezone

class School(models.Model):
    name = models.CharField(max_length=255)
    address = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name

class Guardian(models.Model):
    school = models.ForeignKey(School, on_delete=models.CASCADE)
    name = models.CharField(max_length=255)
    phone_number = models.CharField(max_length=20)
    email = models.EmailField(blank=True, null=True)

    def __str__(self):
        return self.name

class Student(models.Model):
    guardian = models.ForeignKey(Guardian, on_delete=models.CASCADE, related_name='students')
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100)
    admission_number = models.CharField(max_length=50, unique=True)
    current_class = models.CharField(max_length=50)

    def __str__(self):
        return f"{self.first_name} {self.last_name} ({self.admission_number})"

class AcademicSession(models.Model):
    school = models.ForeignKey(School, on_delete=models.CASCADE)
    name = models.CharField(max_length=50) # e.g., "2023/2024"

    def __str__(self):
        return self.name

class Term(models.Model):
    session = models.ForeignKey(AcademicSession, on_delete=models.CASCADE)
    name = models.CharField(max_length=50) # e.g., "First Term"

    def __str__(self):
        return f"{self.name} - {self.session.name}"

class FeeCategory(models.Model):
    school = models.ForeignKey(School, on_delete=models.CASCADE)
    name = models.CharField(max_length=100) # e.g., "Tuition", "Bus"
    parent_category = models.ForeignKey('self', on_delete=models.SET_NULL, blank=True, null=True, related_name='sub_categories')
    is_optional = models.BooleanField(default=False)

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
        # This prevents billing the same student twice for the same category in the same term
        unique_together = ('student', 'term', 'category')

    def __str__(self):
        return f"{self.student.first_name} - {self.category.name} ({self.term.name}): NGN {self.amount}"

class Payment(models.Model):
    guardian = models.ForeignKey(Guardian, on_delete=models.CASCADE, related_name='payments')
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    # Automatically sets the date to today
    payment_date = models.DateField(default=timezone.now) 
    payment_method = models.CharField(max_length=50, default='Cash') 
    reference_number = models.CharField(max_length=100, blank=True, null=True) 
    
    def __str__(self):
        return f"Payment of NGN {self.amount} by {self.guardian.name} on {self.payment_date}"

class PaymentAllocation(models.Model):
    payment = models.ForeignKey(Payment, on_delete=models.CASCADE, related_name='allocations')
    student_fee = models.ForeignKey(StudentFee, on_delete=models.CASCADE, related_name='allocations')
    amount_allocated = models.DecimalField(max_digits=10, decimal_places=2)
    
    def __str__(self):
        return f"NGN {self.amount_allocated} for {self.student_fee.student.first_name} (from {self.payment.guardian.name})"