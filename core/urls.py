from django.urls import path
from . import views, academic_views
from django.conf import settings
from django.conf.urls.static import static
from student_photos.views import photography

urlpatterns = [
    path("registry/photography/", photography, name="student_photography"),
    # --- Portal Home (Desk Picker) ---
    path("", views.desk_home, name="desk_home"),
    path("role-home/", academic_views.role_homepage_view, name="role_homepage"),

    # --- BursarDesk ---
    path("bursary/", views.dashboard, name="dashboard"),
    path("record-payment/", views.record_payment_start, name="record_payment_start"),
    path("payments/", views.payment_list, name="payment_list"),
    path("payments/export/", views.export_payments_csv, name="export_payments_csv"),
    path("payments/paystack/webhook/", views.paystack_webhook, name="paystack_webhook"),
    path("payments/<int:payment_id>/", views.payment_detail, name="payment_detail"),
    path("payments/<int:payment_id>/allocate/", views.allocate_payment, name="allocate_payment"),
    path("payments/<int:payment_id>/void/", views.void_payment_view, name="void_payment"),
    path("payments/<int:payment_id>/delete/", views.delete_payment, name="delete_payment"),
    path("payments/<int:payment_id>/receipt/", views.print_receipt, name="print_receipt"),

    path("reports/", views.financial_reports, name="financial_reports"),
    path("debtors/", views.debtors_list, name="debtors_list"),
    path("inventory/", views.inventory_list, name="inventory_list"),
    path("student-fees/<int:fee_id>/edit/", views.edit_student_fee, name="edit_student_fee"),
    path("fees/setup/", views.fee_category_list, name="fee_category_list"),
    path("fees/setup/add/", views.add_fee_category, name="add_fee_category"),
    path("fees/setup/edit/<int:category_id>/", views.edit_fee_category, name="edit_fee_category"),
    path("settings/", views.school_settings, name="school_settings"),

    path("students/<int:student_id>/pay/", views.record_student_payment, name="record_student_payment"),
    path("students/<int:student_id>/assign-fee/", views.assign_fee, name="assign_fee"),
    path("students/<int:student_id>/paystack/initialize/", views.paystack_initialize, name="paystack_initialize"),
    path("payments/paystack/verify/", views.paystack_verify_callback, name="paystack_verify_callback"),
    path("pay/", views.parent_payment_portal, name="parent_payment_portal"),

    # --- RegistryDesk ---
    path("students/", views.student_list, name="student_list"),
    path("students/roster/pdf/", views.export_student_roster_pdf, name="export_student_roster_pdf"),
    path("students/register/", views.register_student_start, name="register_student_start"),
    path("students/register/new/", views.register_student, name="register_student"),
    path("students/register/<int:class_id>/", views.register_student, name="register_student_class"),
    path("students/register/class/<int:class_id>/", views.register_student, name="register_student_in_class"),
    path("students/new-term-registration/", views.new_term_registration, name="new_term_registration"),
    path("students/<int:student_id>/", views.student_detail, name="student_detail"),
    path("students/<int:student_id>/status/", views.update_student_status, name="update_student_status"),
    path("students/<int:student_id>/guardian/", views.update_student_guardian, name="update_student_guardian"),
    path("teachers/register/", views.register_teacher, name="register_teacher"),

    path("classes/<int:class_id>/", views.class_detail, name="class_detail"),
    path("classes/<int:class_id>/export/", views.export_class_students, name="export_students"),
    path("classes/<int:class_id>/export-csv/", views.export_class_students, name="export_class_students"),
    path("classes/<int:class_id>/generate-invoices/", views.generate_invoices, name="generate_invoices"),
    path("classes/<int:class_id>/print-bills/", views.print_class_bills, name="print_class_bills"),

    path("add-school/", views.add_school, name="add_school"),
    path("schools/", views.school_list, name="school_list"),
    path("schools/<int:school_id>/", views.school_detail, name="school_detail"),
    path("registry/settings/", views.registry_settings, name="registry_settings"),
    path("registry/payment-access-pins/", views.payment_access_pins, name="payment_access_pins"),
    path("registry/payment-access-pins/action/", views.payment_access_pin_action, name="payment_access_pin_action"),
    path("registry/payment-access-pins/slips/", views.payment_access_slips, name="payment_access_slips"),

    # --- ResultDesk: Academics, Attendance, 5.0 GPA & Transcripts ---
    path("academics/", academic_views.academics_home, name="academics_home"),
    path("academics/intelligence/", academic_views.academic_intelligence, name="academic_intelligence"),
    path("academics/staff-hub/", academic_views.academic_staff_hub, name="academic_staff_hub"),
    path("academics/attendance/", academic_views.attendance_register, name="attendance_register"),
    path("academics/scores/", academic_views.score_entry, name="score_entry"),
    path("academics/preview/", academic_views.academic_preview, name="academic_preview"),
    path("academics/broadsheet/", academic_views.broadsheet_view, name="broadsheet_view"),
    path("academics/subject-broadsheet/", academic_views.subject_broadsheet_view, name="subject_broadsheet_view"),
    path("academics/report-cards/", academic_views.report_card_lookup, name="report_card_lookup"),
    path("academics/report-cards/<int:student_id>/", academic_views.student_report_card, name="student_report_card"),
    path("academics/transcripts/", academic_views.transcript_lookup, name="transcript_lookup"),
    path("academics/transcripts/<int:student_id>/", academic_views.student_transcript, name="student_transcript"),
    path("academics/ss1-placement/", academic_views.ss1_stream_placement, name="ss1_stream_placement"),
    path("academics/ss1-placement/export/excel/", academic_views.ss1_stream_placement_export_excel, name="ss1_stream_placement_export_excel"),
    path("academics/ss1-placement/export/pdf/", academic_views.ss1_stream_placement_export_pdf, name="ss1_stream_placement_export_pdf"),
    path(
    "school/document-settings/",
    academic_views.school_document_settings,
    name="school_document_settings",
),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)