from django.urls import path
from . import views

urlpatterns = [
    path('', views.dashboard, name='dashboard'),
    path('add-school/', views.add_school, name='add_school'),
    path('schools/', views.school_list, name='school_list'),
    path('schools/<int:school_id>/', views.school_detail, name='school_detail'),
    
    path('classes/<int:class_id>/', views.class_detail, name='class_detail'),
    path('classes/<int:class_id>/export/', views.export_class_students, name='export_students'),
    
    path('register-student/', views.register_student, name='register_student'),
    path('students/', views.student_list, name='student_list'),
    path('students/<int:student_id>/', views.student_detail, name='student_detail'),
    path('students/<int:student_id>/pay/', views.record_student_payment, name='record_student_payment'),
    path('students/<int:student_id>/assign-fee/', views.assign_fee, name='assign_fee'),
    
    path('payments/', views.payment_list, name='payment_list'),
    path('payments/<int:payment_id>/allocate/', views.allocate_payment, name='allocate_payment'),
    
    path('fees/setup/', views.fee_category_list, name='fee_category_list'),
    path('fees/setup/add/', views.add_fee_category, name='add_fee_category'),
    path('fees/setup/edit/<int:category_id>/', views.edit_fee_category, name='edit_fee_category'),
    path('record-payment/', views.record_payment_start, name='record_payment_start'),
    path('classes/<int:class_id>/register/', views.register_student, name='register_student_in_class'),
    path('register-student/', views.register_student_start, name='register_student_start'),
    # THIS IS THE LINE THAT WAS MISSING
    path('settings/', views.school_settings, name='school_settings'),
    path('payments/<int:payment_id>/', views.payment_detail, name='payment_detail'), 
    path('payments/<int:payment_id>/delete/', views.delete_payment, name='delete_payment'),
    path('student-fees/<int:fee_id>/edit/', views.edit_student_fee, name='edit_student_fee'),
    path('payments/<int:payment_id>/receipt/', views.print_receipt, name='print_receipt'),
    path('classes/<int:class_id>/generate-invoices/', views.generate_invoices, name='generate_invoices'),
    path('classes/<int:class_id>/print-bills/', views.print_class_bills, name='print_class_bills'),
]