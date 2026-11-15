from django.contrib import admin
from .models import School, Guardian, Student, AcademicSession, Term, FeeCategory, StudentFee, Payment, PaymentAllocation, ClassLevel

admin.site.register(School)
admin.site.register(ClassLevel) # <--- ADD THIS
admin.site.register(Guardian)
admin.site.register(Student)
admin.site.register(AcademicSession)
admin.site.register(Term)
admin.site.register(FeeCategory)
admin.site.register(StudentFee)
admin.site.register(Payment)
admin.site.register(PaymentAllocation)