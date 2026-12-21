from decimal import Decimal
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.templatetags.static import static
from django.utils import timezone


def hex_to_rgb_str(hex_color: str, fallback: str = "31, 94, 52") -> str:
    cleaned = (hex_color or "").strip().lstrip("#")
    if len(cleaned) == 3:
        cleaned = "".join(ch * 2 for ch in cleaned)
    if len(cleaned) != 6:
        return fallback
    try:
        r = int(cleaned[0:2], 16)
        g = int(cleaned[2:4], 16)
        b = int(cleaned[4:6], 16)
        return f"{r}, {g}, {b}"
    except ValueError:
        return fallback


class School(models.Model):
    name = models.CharField(max_length=255)
    motto = models.CharField(max_length=255, blank=True, default="")
    address = models.TextField(blank=True, null=True)
    phone_number = models.CharField(max_length=40, blank=True, default="")
    email = models.EmailField(blank=True, null=True)
    logo = models.ImageField(upload_to="school_logos/", blank=True, null=True)
    principal_signature = models.ImageField(
        upload_to="school_documents/signatures/", blank=True, null=True
    )
    official_stamp = models.ImageField(
        upload_to="school_documents/stamps/", blank=True, null=True
    )
    primary_color = models.CharField(max_length=7, default="#1F5E34")
    secondary_color = models.CharField(max_length=7, default="#E06016")
    next_term_begins = models.DateField(blank=True, null=True)
    enable_bursary_module = models.BooleanField(default=True)
    enable_academics_module = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    show_cgpa_on_reports = models.BooleanField(
        default=True,
        help_text="Display cumulative GPA (CGPA) alongside term GPA on report sheets and broadsheets.",
    )
    show_gpa_insights = models.BooleanField(
        default=True,
        help_text="Show plain-English percentage vs. GPA diagnostic insight on report sheets.",
    )
    show_stream_guidance = models.BooleanField(
        default=True,
        help_text="Show cumulative JSS track orientation and SSS departmental readiness.",
    )
    enable_auto_remarks = models.BooleanField(
        default=True,
        help_text="Pre-fill editable Class Teacher and Principal remarks from student performance.",
    )

    custom_insight_verdicts = models.JSONField(
        default=dict,
        blank=True,
        help_text="Optional override map for result verdict labels per school.",
    )

    @property
    def primary_rgb(self) -> str:
        return hex_to_rgb_str(self.primary_color, "31, 94, 52")

    @property
    def secondary_rgb(self) -> str:
        return hex_to_rgb_str(self.secondary_color, "224, 96, 22")

    @property
    def is_matrix_bolt_demo(self) -> bool:
        return "matrix bolt" in (self.name or "").lower()

    @property
    def crest_url(self) -> str:
        if self.logo:
            try:
                return self.logo.url
            except Exception:
                pass
        if self.is_matrix_bolt_demo:
            return static("images/matrix_bolt_college_crest.svg")
        return static("images/tams_logo.svg")

    def __str__(self):
        return self.name


class StaffProfile(models.Model):
    ROLE_OWNER = "OWNER"
    ROLE_BURSAR = "BURSAR"
    ROLE_REGISTRAR = "REGISTRAR"
    ROLE_HEAD_TEACHER = "HEAD_TEACHER"
    ROLE_TEACHER = "TEACHER"
    ROLE_VIEWER = "VIEWER"
    ROLE_CHOICES = (
        (ROLE_OWNER, "Proprietor / Owner"),
        (ROLE_BURSAR, "Bursar"),
        (ROLE_REGISTRAR, "Registrar"),
        (ROLE_HEAD_TEACHER, "Head of Class Teachers"),
        (ROLE_TEACHER, "Teacher"),
        (ROLE_VIEWER, "Viewer / Auditor"),
    )

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="staff_profile",
    )
    school = models.ForeignKey(
        School,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="staff_profiles",
    )
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default=ROLE_BURSAR)
    phone_number = models.CharField(max_length=20, blank=True, default="")

    def __str__(self):
        return f"{self.user.username} ({self.get_role_display()})"

    @property
    def can_manage_finance(self):
        return self.role in (self.ROLE_OWNER, self.ROLE_BURSAR)

    @property
    def can_manage_students(self):
        return self.role in (self.ROLE_BURSAR, self.ROLE_REGISTRAR)

    @property
    def can_void_payments(self):
        return self.role in (self.ROLE_OWNER, self.ROLE_BURSAR)

    @property
    def can_manage_settings(self):
        return self.role == self.ROLE_OWNER

    @property
    def can_override_academics(self):
        return self.role in (
            self.ROLE_OWNER,
            self.ROLE_HEAD_TEACHER,
            self.ROLE_REGISTRAR,
        )

    @property
    def can_view_reports_and_remarks(self):
        return self.role in (
            self.ROLE_OWNER,
            self.ROLE_HEAD_TEACHER,
            self.ROLE_REGISTRAR,
            self.ROLE_VIEWER,
        )


@receiver(post_save, sender=settings.AUTH_USER_MODEL)
def create_or_save_staff_profile(sender, instance, created, **kwargs):
    if created:
        default_role = StaffProfile.ROLE_OWNER if instance.is_superuser else StaffProfile.ROLE_BURSAR
        StaffProfile.objects.create(
            user=instance,
            school=None,
            role=default_role,
        )
    else:
        StaffProfile.objects.get_or_create(
            user=instance,
            defaults={
                "school": None,
                "role": StaffProfile.ROLE_OWNER if instance.is_superuser else StaffProfile.ROLE_BURSAR,
            },
        )


class BankAccount(models.Model):
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="bank_accounts")
    bank_name = models.CharField(max_length=100)
    account_name = models.CharField(max_length=255)
    account_number = models.CharField(max_length=30)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["bank_name", "account_number"]
        unique_together = ("school", "bank_name", "account_number")

    def __str__(self):
        return f"{self.bank_name} - {self.account_number} ({self.account_name})"


class ClassLevel(models.Model):
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="class_levels")
    name = models.CharField(max_length=50)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} ({self.school.name})"


class Guardian(models.Model):
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="guardians")
    name = models.CharField(max_length=255)
    phone_number = models.CharField(max_length=20, blank=True, default="")
    email = models.EmailField(blank=True, null=True)

    def __str__(self):
        return self.name


class Student(models.Model):
    STATUS_ACTIVE = "ACTIVE"
    STATUS_WITHDRAWN = "WITHDRAWN"
    STATUS_GRADUATED = "GRADUATED"
    STATUS_CHOICES = (
        (STATUS_ACTIVE, "Active"),
        (STATUS_WITHDRAWN, "Withdrawn"),
        (STATUS_GRADUATED, "Graduated"),
    )

    GENDER_MALE = "M"
    GENDER_FEMALE = "F"
    GENDER_CHOICES = (
        (GENDER_MALE, "Male"),
        (GENDER_FEMALE, "Female"),
    )

    guardian = models.ForeignKey(
        Guardian, on_delete=models.SET_NULL, related_name="students",
        null=True, blank=True,
    )
    class_level = models.ForeignKey(
        ClassLevel,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="students",
    )
    first_name = models.CharField(max_length=100)
    middle_name = models.CharField(max_length=100, blank=True, null=True)
    last_name = models.CharField(max_length=100)
    gender = models.CharField(max_length=1, choices=GENDER_CHOICES, blank=True, default="")
    admission_number = models.CharField(max_length=50, unique=True)
    status = models.CharField(
        max_length=15,
        choices=STATUS_CHOICES,
        default=STATUS_ACTIVE,
    )

    def __str__(self):
        return f"{self.first_name} {self.last_name} ({self.admission_number})"


class PaymentAccessPIN(models.Model):
    """Encrypted, retrievable Payment Access PIN for one student."""
    student = models.OneToOneField(Student, on_delete=models.CASCADE, related_name="payment_access_pin")
    encrypted_pin = models.TextField()
    generated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="generated_payment_pins")
    updated_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_revealed_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"Payment Access PIN — {self.student.admission_number}"


class PaymentAccessPINLog(models.Model):
    ACTION_GENERATED = "GENERATED"
    ACTION_REVEALED = "REVEALED"
    ACTION_RESET = "RESET"
    ACTION_PRINTED = "PRINTED"
    ACTION_CHOICES = [(value, value.title()) for value in (ACTION_GENERATED, ACTION_REVEALED, ACTION_RESET, ACTION_PRINTED)]
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="payment_pin_logs")
    action = models.CharField(max_length=20, choices=ACTION_CHOICES)
    performed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    performed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-performed_at"]


class AcademicSession(models.Model):
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="sessions")
    name = models.CharField(max_length=50)

    def __str__(self):
        return self.name


class Term(models.Model):
    TERM_CHOICES = (
        ("First Term", "First Term"),
        ("Second Term", "Second Term"),
        ("Third Term", "Third Term"),
    )
    session = models.ForeignKey(AcademicSession, on_delete=models.CASCADE, related_name="terms")
    name = models.CharField(max_length=50, choices=TERM_CHOICES)
    is_current = models.BooleanField(default=False)
    # Existing terms retain their original invoice scope. New terms can reference
    # earlier open invoices without posting an additional charge to the ledger.
    previous_billing_term = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.RESTRICT,
        related_name="following_billing_terms", editable=False,
    )
    term_commenced = models.DateField(blank=True, null=True)
    next_term_begins = models.DateField(blank=True, null=True)
    midterm_attendance_cutoff = models.DateField(blank=True, null=True)

    def __str__(self):
        return f"{self.name} - {self.session.name}"


class FeeCategory(models.Model):
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="fee_categories")
    name = models.CharField(max_length=100)
    parent_category = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="sub_categories",
    )
    is_optional = models.BooleanField(default=False)

    class Meta:
        verbose_name = "Fee Category"
        verbose_name_plural = "Fee Categories"

    def __str__(self):
        if self.parent_category:
            return f"{self.parent_category.name} -> {self.name}"
        return self.name


class StudentFee(models.Model):
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="fees")
    term = models.ForeignKey(Term, on_delete=models.CASCADE, related_name="student_fees")
    category = models.ForeignKey(FeeCategory, on_delete=models.CASCADE, related_name="student_fees")
    invoice_number = models.CharField(max_length=32, unique=True, blank=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    discount_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    discount_reason = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        unique_together = ("student", "term", "category")

    @property
    def net_amount(self) -> Decimal:
        net = (self.amount or Decimal("0.00")) - (self.discount_amount or Decimal("0.00"))
        return net if net > Decimal("0.00") else Decimal("0.00")

    def clean(self):
        if self.amount is not None and self.amount < Decimal("0.00"):
            raise ValidationError("Fee amount cannot be negative.")
        if self.discount_amount is not None and self.discount_amount < Decimal("0.00"):
            raise ValidationError("Discount amount cannot be negative.")
        if (
            self.amount is not None
            and self.discount_amount is not None
            and self.discount_amount > self.amount
        ):
            raise ValidationError("Discount cannot exceed the billed fee amount.")

    def save(self, *args, **kwargs):
        if not self.invoice_number:
            year = timezone.now().year
            self.invoice_number = f"INV-{year}-{uuid.uuid4().hex[:16].upper()}"
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.invoice_number} | {self.student.first_name} - {self.category.name} ({self.term.name}): NGN {self.net_amount}"


class InventoryItem(models.Model):
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="inventory_items")
    category = models.ForeignKey(
        FeeCategory,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="inventory_items",
    )
    name = models.CharField(max_length=120)
    sku = models.CharField(max_length=40, unique=True, blank=True)
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    stock_quantity = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["name"]

    def save(self, *args, **kwargs):
        if not self.sku:
            self.sku = f"ITM-{uuid.uuid4().hex[:6].upper()}"
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} (Stock: {self.stock_quantity} @ NGN {self.unit_price})"


class InventoryIssue(models.Model):
    item = models.ForeignKey(InventoryItem, on_delete=models.PROTECT, related_name="issues")
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="inventory_issues")
    term = models.ForeignKey(Term, on_delete=models.SET_NULL, null=True, blank=True)
    quantity = models.PositiveIntegerField(default=1)
    unit_price_at_issue = models.DecimalField(max_digits=12, decimal_places=2)
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    issued_at = models.DateTimeField(default=timezone.now)
    billed_to_student = models.BooleanField(default=True)

    class Meta:
        ordering = ["-issued_at"]

    @property
    def total_value(self) -> Decimal:
        return self.unit_price_at_issue * Decimal(self.quantity)

    def __str__(self):
        return f"{self.quantity}x {self.item.name} -> {self.student.first_name} {self.student.last_name}"


class Payment(models.Model):
    STATUS_ACTIVE = "ACTIVE"
    STATUS_VOID = "VOID"
    STATUS_CHOICES = (
        (STATUS_ACTIVE, "Active"),
        (STATUS_VOID, "Voided"),
    )

    METHOD_CASH = "Cash"
    METHOD_TRANSFER = "Bank Transfer"
    METHOD_POS = "POS"
    METHOD_PAYSTACK = "Paystack"
    METHOD_CHOICES = (
        (METHOD_CASH, "Cash"),
        (METHOD_TRANSFER, "Bank Transfer"),
        (METHOD_POS, "POS"),
        (METHOD_PAYSTACK, "Paystack"),
    )

    guardian = models.ForeignKey(
        Guardian,
        on_delete=models.PROTECT,
        related_name="payments",
        null=True,
        blank=True,
    )
    student = models.ForeignKey(
        Student,
        on_delete=models.PROTECT,
        related_name="payments",
        null=True,
        blank=True,
    )
    payer_name = models.CharField(max_length=255, blank=True, null=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    payment_datetime = models.DateTimeField(default=timezone.now)
    payment_method = models.CharField(max_length=50, choices=METHOD_CHOICES, default=METHOD_CASH)
    bank_account = models.ForeignKey(
        BankAccount,
        on_delete=models.SET_NULL,
        related_name="payments",
        null=True,
        blank=True,
    )
    reference_number = models.CharField(max_length=100, blank=True, unique=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_ACTIVE)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="recorded_payments",
        null=True,
        blank=True,
    )
    voided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="voided_payments",
        null=True,
        blank=True,
    )
    voided_at = models.DateTimeField(blank=True, null=True)
    void_reason = models.TextField(blank=True, null=True)
    notes = models.TextField(blank=True, null=True)

    def clean(self):
        if self.amount is not None and self.amount <= Decimal("0.00"):
            raise ValidationError("Payment amount must be greater than zero.")
        if self.status == self.STATUS_VOID and not (self.void_reason and self.void_reason.strip()):
            raise ValidationError("A void reason is required when voiding a payment.")

    def save(self, *args, **kwargs):
        if not self.reference_number:
            self.reference_number = f"REF-{uuid.uuid4().hex[:6].upper()}"
        if self.status == self.STATUS_VOID and not self.voided_at:
            # Never invent a time for a legacy void during a later edit.
            if self._state.adding or type(self).objects.filter(pk=self.pk, status=self.STATUS_ACTIVE).exists():
                self.voided_at = timezone.now()
                if kwargs.get("update_fields") is not None and "status" in kwargs["update_fields"]:
                    kwargs["update_fields"] = set(kwargs["update_fields"]) | {"voided_at"}
        super().save(*args, **kwargs)

    def __str__(self):
        payer = self.payer_name or (self.guardian.name if self.guardian else "Unknown")
        status_tag = " [VOID]" if self.status == self.STATUS_VOID else ""
        return f"{self.reference_number} - NGN {self.amount} by {payer}{status_tag}"


class PaymentAllocation(models.Model):
    payment = models.ForeignKey(Payment, on_delete=models.PROTECT, related_name="allocations")
    student_fee = models.ForeignKey(StudentFee, on_delete=models.PROTECT, related_name="allocations")
    amount_allocated = models.DecimalField(max_digits=12, decimal_places=2)
    allocated_at = models.DateTimeField(auto_now_add=True)

    def clean(self):
        if self.amount_allocated is not None and self.amount_allocated <= Decimal("0.00"):
            raise ValidationError("Allocated amount must be greater than zero.")
        if self.payment_id and self.payment.student_id and self.student_fee_id:
            if self.payment.student_id != self.student_fee.student_id:
                raise ValidationError("A student-focused payment can only be allocated to that student's fee records.")

    def __str__(self):
        return f"NGN {self.amount_allocated} for {self.student_fee.student.first_name}"


class FeeStructure(models.Model):
    class_level = models.ForeignKey(ClassLevel, on_delete=models.CASCADE, related_name="fee_structures")
    term = models.ForeignKey(Term, on_delete=models.CASCADE, related_name="fee_structures")
    category = models.ForeignKey(FeeCategory, on_delete=models.CASCADE, related_name="fee_structures")
    amount = models.DecimalField(max_digits=12, decimal_places=2)

    class Meta:
        unique_together = ("class_level", "term", "category")

    def __str__(self):
        return f"{self.class_level.name} - {self.category.name} ({self.term.name}): NGN {self.amount}"


class TermEnrollment(models.Model):
    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name="enrollments",
    )
    term = models.ForeignKey(
        Term,
        on_delete=models.CASCADE,
        related_name="enrollments",
    )
    class_level = models.ForeignKey(
        ClassLevel,
        on_delete=models.PROTECT,
        related_name="term_enrollments",
    )
    status = models.CharField(
        max_length=20,
        choices=Student.STATUS_CHOICES,
        default=Student.STATUS_ACTIVE,
    )
    carried_from_term = models.ForeignKey(
        Term,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="spawned_enrollments",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("student", "term")
        ordering = ["class_level__name", "student__first_name", "student__last_name"]

    def __str__(self):
        return f"{self.student} — {self.term} ({self.class_level.name}: {self.status})"


class Subject(models.Model):
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="subjects")
    name = models.CharField(max_length=120)
    code = models.CharField(max_length=25, blank=True, default="")
    credit_weight = models.DecimalField(max_digits=4, decimal_places=1, default=Decimal("1.0"))
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        unique_together = ("school", "name")

    def __str__(self):
        return f"{self.name} ({self.code})" if self.code else self.name


class ClassTeacherAssignment(models.Model):
    """Supports multiple class teachers per class arm and mid-term handovers/relief."""

    school = models.ForeignKey(
        School,
        on_delete=models.CASCADE,
        related_name="class_teacher_assignments",
    )
    class_level = models.ForeignKey(
        ClassLevel,
        on_delete=models.CASCADE,
        related_name="class_teacher_assignments",
    )
    term = models.ForeignKey(
        Term,
        on_delete=models.CASCADE,
        related_name="class_teacher_assignments",
        null=True,
        blank=True,
    )
    teacher = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="class_teacher_assignments",
    )
    is_active = models.BooleanField(default=True)
    start_date = models.DateField(default=timezone.localdate)
    end_date = models.DateField(null=True, blank=True)
    handover_note = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["class_level__name", "-is_active", "teacher__username"]

    def __str__(self):
        state = "Active" if self.is_active else "Ended"
        return f"{self.teacher.username} -> {self.class_level.name} ({state})"


class SubjectTeacherAssignment(models.Model):
    """
    Allows a teacher to teach multiple subjects/classes, multiple teachers to share a subject
    across arms (e.g. JSS 1A-1D), and mid-term teacher handovers without losing scores.
    """

    school = models.ForeignKey(
        School,
        on_delete=models.CASCADE,
        related_name="subject_teacher_assignments",
    )
    teacher = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="subject_teacher_assignments",
    )
    subject = models.ForeignKey(
        Subject,
        on_delete=models.CASCADE,
        related_name="teacher_assignments",
    )
    class_level = models.ForeignKey(
        ClassLevel,
        on_delete=models.CASCADE,
        related_name="subject_teacher_assignments",
    )
    term = models.ForeignKey(
        Term,
        on_delete=models.CASCADE,
        related_name="subject_teacher_assignments",
        null=True,
        blank=True,
    )
    is_active = models.BooleanField(default=True)
    start_date = models.DateField(default=timezone.localdate)
    end_date = models.DateField(null=True, blank=True)
    handover_note = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["class_level__name", "subject__name", "-is_active"]

    def __str__(self):
        state = "Active" if self.is_active else "Ended"
        return f"{self.teacher.username}: {self.subject.name} @ {self.class_level.name} ({state})"


class AssessmentScheme(models.Model):
    """Configures CA/Exam max marks (defaults: 1st CA 15, 2nd CA 15, Exam 70 = 100)."""

    school = models.ForeignKey(
        School,
        on_delete=models.CASCADE,
        related_name="assessment_schemes",
    )
    class_level = models.ForeignKey(
        ClassLevel,
        on_delete=models.CASCADE,
        related_name="assessment_schemes",
        null=True,
        blank=True,
    )
    term = models.ForeignKey(
        Term,
        on_delete=models.CASCADE,
        related_name="assessment_schemes",
        null=True,
        blank=True,
    )
    max_ca1 = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("15.00"))
    max_ca2 = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("15.00"))
    max_exam = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("70.00"))
    midterm_uses_ca1_only = models.BooleanField(default=True)

    class Meta:
        ordering = ["school_id", "class_level_id", "term_id"]

    @property
    def total_obtainable(self) -> Decimal:
        return (
            (self.max_ca1 or Decimal("0.00"))
            + (self.max_ca2 or Decimal("0.00"))
            + (self.max_exam or Decimal("0.00"))
        )

    def __str__(self):
        scope = self.class_level.name if self.class_level else "Default"
        return f"{scope} ({self.max_ca1}/{self.max_ca2}/{self.max_exam})"


class DailyAttendance(models.Model):
    """
    Register roll call entry.
    Standard convention: 2 units = Present (full day), 1 unit = Half day, 0 units = Absent (5 days = 10).
    """

    STATUS_PRESENT = "PRESENT"
    STATUS_HALF_DAY = "HALF_DAY"
    STATUS_ABSENT = "ABSENT"
    STATUS_EXCUSED = "EXCUSED"
    STATUS_CHOICES = (
        (STATUS_PRESENT, "Present"),
        (STATUS_HALF_DAY, "Half Day"),
        (STATUS_ABSENT, "Absent"),
        (STATUS_EXCUSED, "Excused"),
    )

    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name="daily_attendances",
    )
    class_level = models.ForeignKey(
        ClassLevel,
        on_delete=models.CASCADE,
        related_name="daily_attendances",
    )
    term = models.ForeignKey(
        Term,
        on_delete=models.CASCADE,
        related_name="daily_attendances",
    )
    date = models.DateField(default=timezone.localdate)
    status = models.CharField(
        max_length=15,
        choices=STATUS_CHOICES,
        default=STATUS_PRESENT,
    )
    units_present = models.DecimalField(max_digits=4, decimal_places=1, default=Decimal("2.0"))
    max_daily_units = models.DecimalField(max_digits=4, decimal_places=1, default=Decimal("2.0"))
    note = models.CharField(max_length=255, blank=True, default="")
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="recorded_attendances",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("student", "term", "date")
        ordering = ["-date", "student__first_name", "student__last_name"]

    def __str__(self):
        return f"{self.student.admission_number} | {self.date}: {self.units_present}/{self.max_daily_units}"


class TermAttendanceSummary(models.Model):
    PERIOD_MIDTERM = "MIDTERM"
    PERIOD_TERMINAL = "TERMINAL"
    PERIOD_CHOICES = (
        (PERIOD_MIDTERM, "Mid-Term"),
        (PERIOD_TERMINAL, "Terminal"),
    )

    student = models.ForeignKey(
        Student, on_delete=models.CASCADE,
        related_name="term_attendance_summaries",
    )
    class_level = models.ForeignKey(
        ClassLevel, on_delete=models.CASCADE,
        related_name="term_attendance_summaries",
    )
    term = models.ForeignKey(
        Term, on_delete=models.CASCADE,
        related_name="attendance_summaries",
    )
    report_period = models.CharField(
        max_length=10, choices=PERIOD_CHOICES, default=PERIOD_TERMINAL
    )
    times_school_opened = models.PositiveSmallIntegerField(default=0)
    times_present = models.PositiveSmallIntegerField(default=0)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="recorded_term_attendance_summaries",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["student", "term", "report_period"],
                name="uniq_student_term_period_attendance_summary",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    times_present__lte=models.F("times_school_opened")
                ),
                name="term_att_present_lte_opened",
            ),
        ]
        ordering = ["student__first_name", "student__last_name"]

    def clean(self):
        super().clean()
        if self.times_school_opened % 2:
            raise ValidationError(
                "Times school opened must be an even number (two sessions per school day)."
            )
        if self.times_present > self.times_school_opened:
            raise ValidationError(
                "Times present cannot exceed times school opened."
            )
        if self.student_id and self.class_level_id:
            student_class = self.student.class_level
            if student_class and student_class.school_id != self.class_level.school_id:
                raise ValidationError(
                    "The student and class must belong to the same school."
                )
        if (
            self.term_id and self.class_level_id
            and self.term.session.school_id != self.class_level.school_id
        ):
            raise ValidationError(
                "The term and class must belong to the same school."
            )

    def __str__(self):
        return (
            f"{self.student} — {self.term} ({self.get_report_period_display()}): "
            f"{self.times_present}/{self.times_school_opened}"
        )


class SubjectScore(models.Model):
    """Three-component score record (1st CA, 2nd CA, Exam) for a student, subject, and term."""

    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name="subject_scores",
    )
    subject = models.ForeignKey(
        Subject,
        on_delete=models.CASCADE,
        related_name="scores",
    )
    term = models.ForeignKey(
        Term,
        on_delete=models.CASCADE,
        related_name="subject_scores",
    )
    ca1_score = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    ca2_score = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    exam_score = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    teacher_remark = models.CharField(max_length=255, blank=True, default="")
    entered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="entered_scores",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="updated_scores",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("student", "subject", "term")
        ordering = ["subject__name", "student__first_name", "student__last_name"]

    @property
    def total_score(self) -> Decimal:
        return (
            (self.ca1_score or Decimal("0.00"))
            + (self.ca2_score or Decimal("0.00"))
            + (self.exam_score or Decimal("0.00"))
        )

    def __str__(self):
        return f"{self.student} — {self.subject.name} ({self.term}): {self.total_score}"


class TermReportRemark(models.Model):
    """Stores qualitative remarks by Class Teacher and Principal/Head for a student's term report."""

    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name="term_remarks",
    )
    term = models.ForeignKey(
        Term,
        on_delete=models.CASCADE,
        related_name="term_remarks",
    )
    class_teacher_remark = models.TextField(blank=True, default="")
    principal_remark = models.TextField(blank=True, default="")
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="updated_term_remarks",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("student", "term")

    def __str__(self):
        return f"Remarks: {self.student} — {self.term}"


class StudentSubject(models.Model):
    """Tracks which subjects a student is registered to offer in a given term (or across terms)."""

    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name="registered_subjects",
    )
    subject = models.ForeignKey(
        Subject,
        on_delete=models.CASCADE,
        related_name="student_registrations",
    )
    term = models.ForeignKey(
        Term,
        on_delete=models.CASCADE,
        related_name="student_subjects",
        null=True,
        blank=True,
    )
    is_active = models.BooleanField(default=True)
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="assigned_student_subjects",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("student", "subject", "term")
        ordering = ["student__first_name", "student__last_name", "subject__name"]

    def __str__(self):
        scope = self.term.name if self.term else "All Terms"
        return f"{self.student} -> {self.subject.name} ({scope})"


class ClassSubject(models.Model):
    """Compulsory / default subjects offered by a class arm (optionally scoped to a term)."""

    school = models.ForeignKey(
        School,
        on_delete=models.CASCADE,
        related_name="class_subjects",
    )
    class_level = models.ForeignKey(
        ClassLevel,
        on_delete=models.CASCADE,
        related_name="class_subjects",
    )
    subject = models.ForeignKey(
        Subject,
        on_delete=models.CASCADE,
        related_name="class_offerings",
    )
    term = models.ForeignKey(
        Term,
        on_delete=models.CASCADE,
        related_name="class_subjects",
        null=True,
        blank=True,
    )
    is_compulsory = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("class_level", "subject", "term")
        ordering = ["class_level__name", "subject__name"]

    def __str__(self):
        scope = str(self.term) if self.term else "All Terms"
        kind = "Compulsory" if self.is_compulsory else "Elective"
        return f"{self.class_level.name} — {self.subject.name} ({kind}, {scope})"

class AcademicIntervention(models.Model):
    """A teacher-owned follow-up record for a student's identified learning need."""

    STATUS_OPEN = "OPEN"
    STATUS_IN_PROGRESS = "IN_PROGRESS"
    STATUS_COMPLETED = "COMPLETED"
    STATUS_CHOICES = (
        (STATUS_OPEN, "Open"),
        (STATUS_IN_PROGRESS, "In Progress"),
        (STATUS_COMPLETED, "Completed"),
    )

    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="academic_interventions")
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="academic_interventions")
    term = models.ForeignKey(Term, on_delete=models.CASCADE, related_name="academic_interventions")
    subject = models.ForeignKey(Subject, on_delete=models.SET_NULL, null=True, blank=True, related_name="academic_interventions")
    concern = models.TextField()
    action_plan = models.TextField()
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="assigned_academic_interventions"
    )
    review_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_OPEN)
    outcome = models.TextField(blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="created_academic_interventions"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["status", "review_date", "-updated_at"]
        indexes = [
            models.Index(fields=["school", "term", "status"], name="acad_int_school_term_status"),
        ]

    def clean(self):
        super().clean()
        student_school_ids = set()
        if self.student_id:
            if self.student.class_level_id:
                student_school_ids.add(self.student.class_level.school_id)
            if self.student.guardian_id:
                student_school_ids.add(self.student.guardian.school_id)
        if self.school_id and student_school_ids and self.school_id not in student_school_ids:
            raise ValidationError("The student does not belong to this school.")
        if self.subject_id and self.subject.school_id != self.school_id:
            raise ValidationError("The selected subject belongs to another school.")
        if self.term_id and self.term.session.school_id != self.school_id:
            raise ValidationError("The selected term belongs to another school.")

    def __str__(self):
        return f"{self.student} — {self.term} ({self.get_status_display()})"
