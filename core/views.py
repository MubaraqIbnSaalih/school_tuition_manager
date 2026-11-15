import re
import csv
from decimal import Decimal
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.db import transaction
from django.http import HttpResponse
from .models import *
from .forms import *

# --- Dashboard & School ---
def dashboard(request):
    school = School.objects.first()
    if not school:
        return redirect('add_school')
    
    total_expected = 0
    total_collected = 0
    
    for student in Student.objects.filter(guardian__school=school):
        for fee in student.fees.all():
            total_expected += float(fee.amount)
            total_collected += sum(float(a.amount_allocated) for a in fee.allocations.all())
            
    total_outstanding = total_expected - total_collected
    collection_percentage = (total_collected / total_expected * 100) if total_expected > 0 else 0
    
    classes = ClassLevel.objects.filter(school=school)
    class_data = []
    
    for cls in classes:
        cls_expected = 0
        cls_collected = 0
        student_count = Student.objects.filter(class_level=cls).count()
        
        for student in Student.objects.filter(class_level=cls):
            for fee in student.fees.all():
                cls_expected += float(fee.amount)
                cls_collected += sum(float(a.amount_allocated) for a in fee.allocations.all())
                
        cls_outstanding = cls_expected - cls_collected
        cls_rate = (cls_collected / cls_expected * 100) if cls_expected > 0 else 0
        
        class_data.append({
            'class_obj': cls,
            'student_count': student_count,
            'expected': cls_expected,
            'collected': cls_collected,
            'outstanding': cls_outstanding,
            'rate': round(cls_rate, 1)
        })
    
    context = {
        'school': school,
        'total_expected': total_expected,
        'total_collected': total_collected,
        'total_outstanding': total_outstanding,
        'collection_percentage': round(collection_percentage, 1),
        'class_data': class_data,
    }
    return render(request, 'dashboard.html', context)

def add_school(request):
    if request.method == 'POST':
        form = SchoolForm(request.POST)
        if form.is_valid():
            form.save()
            return redirect('dashboard')
    else:
        form = SchoolForm()
    return render(request, 'add_school.html', {'form': form})

def school_list(request):
    schools = School.objects.all()
    return render(request, 'school_list.html', {'schools': schools})

def school_detail(request, school_id):
    school = get_object_or_404(School, id=school_id)
    classes = ClassLevel.objects.filter(school=school)
    return render(request, 'school_detail.html', {'school': school, 'classes': classes})

# --- Classes & Students ---
def class_detail(request, class_id):
    class_level = get_object_or_404(ClassLevel, id=class_id)
    students = Student.objects.filter(class_level=class_level)
    
    filter_category = request.GET.get('filter_category')
    filter_status = request.GET.get('filter_status')
    student_data = []
    
    class_expected = 0
    class_collected = 0
    
    for student in students:
        fees = student.fees.all()
        total_owed = sum(fee.amount for fee in fees)
        total_paid = sum(allocation.amount_allocated for fee in fees for allocation in fee.allocations.all())
        balance = total_owed - total_paid
        
        if total_owed == 0: status, status_color = "No Fees", "secondary"
        elif balance <= 0: status, status_color = "Cleared", "success"
        elif total_paid > 0: status, status_color = "Partial", "warning"
        else: status, status_color = "Owing", "danger"
            
        student.total_owed = total_owed
        student.total_paid = total_paid
        student.balance = balance
        student.status = status
        student.status_color = status_color
        
        if filter_status == 'owing' and balance <= 0: continue
        if filter_status == 'cleared' and (balance > 0 or total_owed == 0): continue
        if filter_category and not fees.filter(category__name=filter_category).exists(): continue
                
        student_data.append(student)
        class_expected += total_owed
        class_collected += total_paid

    class_outstanding = class_expected - class_collected
    class_rate = (class_collected / class_expected * 100) if class_expected > 0 else 0

    categories = FeeCategory.objects.all()
    context = {
        'class_level': class_level, 'students': student_data,
        'categories': categories, 'filter_category': filter_category, 'filter_status': filter_status,
        'class_expected': class_expected, 'class_collected': class_collected,
        'class_outstanding': class_outstanding, 'class_rate': round(class_rate, 1)
    }
    return render(request, 'class_detail.html', context)

def export_class_students(request, class_id):
    class_level = get_object_or_404(ClassLevel, id=class_id)
    students = Student.objects.filter(class_level=class_level)
    
    filter_category = request.GET.get('filter_category')
    filter_status = request.GET.get('filter_status')

    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = f'attachment; filename="{class_level.name}_financials.csv"'
    
    writer = csv.writer(response)
    writer.writerow([f"{class_level.name} FINANCIAL REPORT"])
    writer.writerow(['Admission No', 'Student Name', 'Guardian', 'Phone', 'Total Owed', 'Total Paid', 'Balance', 'Status'])

    total_expected = 0
    total_collected = 0

    for student in students:
        fees = student.fees.all()
        total_owed = sum(fee.amount for fee in fees)
        total_paid = sum(allocation.amount_allocated for fee in fees for allocation in fee.allocations.all())
        balance = total_owed - total_paid
        
        if total_owed == 0: status = "No Fees"
        elif balance <= 0: status = "Cleared"
        elif total_paid > 0: status = "Partial"
        else: status = "Owing"
        
        if filter_status == 'owing' and balance <= 0: continue
        if filter_status == 'cleared' and (balance > 0 or total_owed == 0): continue
        if filter_category and not fees.filter(category__name=filter_category).exists(): continue

        full_name = f"{student.first_name} {student.last_name}"
        writer.writerow([student.admission_number, full_name, student.guardian.name, student.guardian.phone_number, total_owed, total_paid, balance, status])
        
        total_expected += total_owed
        total_collected += total_paid

    collection_rate = (total_collected / total_expected * 100) if total_expected > 0 else 0
    writer.writerow([])
    writer.writerow(['CLASS TOTALS', '', '', '', total_expected, total_collected, total_expected - total_collected, ''])
    writer.writerow(['COLLECTION RATE', '', '', '', f'{collection_rate:.1f}%', '', '', ''])
    
    return response

def register_student_start(request):
    classes = ClassLevel.objects.all()
    return render(request, 'register_student_start.html', {'classes': classes})

def register_student(request, class_id=None):
    preset_class = None
    if class_id:
        preset_class = get_object_or_404(ClassLevel, id=class_id)

    if request.method == 'POST':
        form = StudentForm(request.POST, preset_class=preset_class)
        if form.is_valid():
            student = form.save(commit=False)
            guardian_name = form.cleaned_data.get('guardian_name')
            if not guardian_name:
                guardian_name = f"{student.first_name} {student.last_name} Parent"
            guardian, created = Guardian.objects.get_or_create(name=guardian_name, school=School.objects.first())
            student.guardian = guardian
            student.save()
            
            term = form.cleaned_data.get('term')
            selected_fees = form.cleaned_data.get('selected_fees')
            if term and selected_fees:
                for category in selected_fees:
                    StudentFee.objects.create(
                        student=student, term=term, category=category, amount=0
                    )
            
            messages.success(request, "Student registered successfully!")
            return redirect('class_detail', class_id=student.class_level.id) 
    else:
        form = StudentForm(preset_class=preset_class)
    return render(request, 'add_student.html', {'form': form})

def student_list(request):
    students = Student.objects.all()
    return render(request, 'student_list.html', {'students': students})

def student_detail(request, student_id):
    student = get_object_or_404(Student, id=student_id)
    fees = student.fees.all()
    total_owed = sum(fee.amount for fee in fees)
    total_paid = sum(allocation.amount_allocated for fee in fees for allocation in fee.allocations.all())
    
    for fee in fees:
        fee.paid = sum(allocation.amount_allocated for allocation in fee.allocations.all())
        fee.balance = fee.amount - fee.paid
        
    context = {
        'student': student, 'fees': fees, 'total_owed': total_owed, 
        'total_paid': total_paid, 'outstanding_balance': total_owed - total_paid,
    }
    return render(request, 'student_detail.html', context)

def record_student_payment(request, student_id):
    if request.method == 'POST':
        student = get_object_or_404(Student, id=student_id)
        
        # 1. Clean the total amount string (removes commas, spaces, etc.)
        raw_total = request.POST.get('total_amount', '')
        clean_total = re.sub(r'[^\d.]', '', raw_total) 
        
        if not clean_total:
            messages.error(request, "Please enter a valid Total Amount Received.")
            return redirect('student_detail', student_id=student.id)
            
        total_amount = Decimal(clean_total)
        payment_method = request.POST.get('payment_method')
        
        # 2. Calculate total allocated
        total_allocated = Decimal('0.00')
        for key, value in request.POST.items():
            if key.startswith('fee_') and value:
                fee_id = key.split('_')[1]
                clean_value = re.sub(r'[^\d.]', '', value)
                
                if clean_value:
                    amount_to_allocate = Decimal(clean_value)
                else:
                    amount_to_allocate = Decimal('0.00')
                    
                if amount_to_allocate > 0:
                    total_allocated += amount_to_allocate
                    
        if total_allocated > total_amount:
            messages.error(request, f"Error: You tried to allocate ₦{total_allocated:,.2f}, but only received ₦{total_amount:,.2f}.")
            return redirect('student_detail', student_id=student.id)

        # 3. Save the Payment
        payment = Payment.objects.create(guardian=student.guardian, amount=total_amount, payment_method=payment_method)
        
        # 4. Save the Allocations
        for key, value in request.POST.items():
            if key.startswith('fee_') and value:
                fee_id = key.split('_')[1]
                clean_value = re.sub(r'[^\d.]', '', value)
                
                if clean_value:
                    amount_to_allocate = Decimal(clean_value)
                else:
                    continue
                    
                if amount_to_allocate > 0:
                    student_fee = StudentFee.objects.get(id=fee_id)
                    PaymentAllocation.objects.create(payment=payment, student_fee=student_fee, amount_allocated=amount_to_allocate)
                    
        unallocated = total_amount - total_allocated
        if unallocated > 0: 
            messages.warning(request, f"Payment recorded. ₦{unallocated:,.2f} was left unallocated.")
        else: 
            messages.success(request, "Payment recorded and fully allocated successfully!")
            
        return redirect('student_detail', student_id=student.id)

def assign_fee(request, student_id):
    student = get_object_or_404(Student, id=student_id)
    if request.method == 'POST':
        form = AssignFeeForm(request.POST)
        if form.is_valid():
            student_fee = form.save(commit=False)
            student_fee.student = student
            
            raw_amount = form.cleaned_data.get('amount')
            if isinstance(raw_amount, str):
                student_fee.amount = Decimal(re.sub(r'[^\d.]', '', raw_amount))
                
            student_fee.save()
            messages.success(request, f"Added fee.")
            return redirect('student_detail', student_id=student.id)
    else:
        form = AssignFeeForm()
    return render(request, 'assign_fee.html', {'form': form, 'student': student})

# --- Payments & Allocations ---
def payment_list(request):
    payments = Payment.objects.all().order_by('-payment_datetime')
    return render(request, 'payment_list.html', {'payments': payments})

def allocate_payment(request, payment_id):
    payment = get_object_or_404(Payment, id=payment_id)
    students = payment.guardian.students.all()
    student_fees = StudentFee.objects.filter(student__in=students)
    allocated_so_far = sum(allocation.amount_allocated for allocation in payment.allocations.all())
    unallocated_balance = payment.amount - allocated_so_far
    
    if request.method == 'POST':
        total_allocating_now = 0
        allocations_to_create = []
        for key, value in request.POST.items():
            if key.startswith('fee_') and value:
                fee_id = key.split('_')[1]
                clean_value = re.sub(r'[^\d.]', '', value)
                amount_to_allocate = float(clean_value) if clean_value else 0.0
                
                if amount_to_allocate > 0:
                    total_allocating_now += amount_to_allocate
                    student_fee = StudentFee.objects.get(id=fee_id)
                    allocations_to_create.append(PaymentAllocation(payment=payment, student_fee=student_fee, amount_allocated=amount_to_allocate))
        if total_allocating_now > float(unallocated_balance):
            messages.error(request, f"Error: Trying to allocate more than available.")
        else:
            with transaction.atomic():
                for allocation in allocations_to_create: allocation.save()
            messages.success(request, f"Successfully allocated!")
            return redirect('payment_list')
            
    return render(request, 'allocate_payment.html', {'payment': payment, 'student_fees': student_fees, 'unallocated_balance': unallocated_balance})

# --- Fees Setup ---
def fee_category_list(request):
    categories = FeeCategory.objects.all()
    return render(request, 'fee_category_list.html', {'categories': categories})

def add_fee_category(request):
    if request.method == 'POST':
        form = FeeCategoryForm(request.POST)
        if form.is_valid():
            category = form.save(commit=False)
            category.school = School.objects.first()
            category.save()
            messages.success(request, "Fee Category added.")
            return redirect('fee_category_list')
    else:
        form = FeeCategoryForm()
    return render(request, 'add_fee_category.html', {'form': form})

def edit_fee_category(request, category_id):
    category = get_object_or_404(FeeCategory, id=category_id)
    if request.method == 'POST':
        form = FeeCategoryForm(request.POST, instance=category)
        if form.is_valid():
            form.save()
            messages.success(request, "Category updated.")
            return redirect('fee_category_list')
    else:
        form = FeeCategoryForm(instance=category)
    return render(request, 'edit_fee_category.html', {'form': form, 'category': category})

# --- School Settings ---
def school_settings(request):
    school = School.objects.first()
    
    if request.method == 'POST':
        if 'add_session' in request.POST:
            session_form = AcademicSessionForm(request.POST)
            if session_form.is_valid():
                session = session_form.save(commit=False)
                session.school = school
                session.save()
                messages.success(request, "Academic Session added.")
                return redirect('school_settings')
                
        elif 'add_term' in request.POST:
            term_form = TermForm(request.POST)
            if term_form.is_valid():
                term_form.save()
                messages.success(request, "Term added.")
                return redirect('school_settings')
                
        elif 'add_class' in request.POST:
            class_form = ClassLevelForm(request.POST)
            if class_form.is_valid():
                class_level = class_form.save(commit=False)
                class_level.school = school
                class_level.save()
                messages.success(request, "Class Level added.")
                return redirect('school_settings')
    else:
        session_form = AcademicSessionForm()
        term_form = TermForm()
        class_form = ClassLevelForm()
        
    sessions = AcademicSession.objects.filter(school=school)
    terms = Term.objects.filter(session__school=school)
    classes = ClassLevel.objects.filter(school=school)
    
    context = {
        'session_form': session_form, 'term_form': term_form, 'class_form': class_form,
        'sessions': sessions, 'terms': terms, 'classes': classes,
    }
    return render(request, 'school_settings.html', context)

def record_payment_start(request):
    classes = ClassLevel.objects.all()
    return render(request, 'record_payment_start.html', {'classes': classes})