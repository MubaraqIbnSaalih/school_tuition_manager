from django import forms
from django.db.models import Q

from .models import (
    AcademicSession,
    BankAccount,
    ClassLevel,
    FeeCategory,
    FeeStructure,
    InventoryItem,
    School,
    Student,
    StudentFee,
    Term,
)
from .services import ZERO


class SchoolForm(forms.ModelForm):
    class Meta:
        model = School
        fields = [
            "name",
            "motto",
            "address",
            "phone_number",
            "email",
            "logo",
            "principal_signature",
            "official_stamp",
            "primary_color",
            "secondary_color",
            "next_term_begins",
            "show_cgpa_on_reports",
            "show_gpa_insights",
            "show_stream_guidance",
            "enable_auto_remarks",
        ]
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-control"}),
            "motto": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "placeholder": "e.g., Knowledge, Innovation & Integrity",
                }
            ),
            "address": forms.TextInput(attrs={"class": "form-control"}),
            "phone_number": forms.TextInput(
                attrs={"class": "form-control", "placeholder": "+234 ..."}
            ),
            "email": forms.EmailInput(
                attrs={"class": "form-control", "placeholder": "info@school.edu.ng"}
            ),
            "logo": forms.ClearableFileInput(attrs={"class": "form-control", "accept": "image/*"}),
            "principal_signature": forms.ClearableFileInput(attrs={"class": "form-control", "accept": "image/*"}),
            "official_stamp": forms.ClearableFileInput(attrs={"class": "form-control", "accept": "image/*"}),
            "primary_color": forms.TextInput(
                attrs={"class": "form-control form-control-color", "type": "color"}
            ),
            "secondary_color": forms.TextInput(
                attrs={"class": "form-control form-control-color", "type": "color"}
            ),
            "next_term_begins": forms.DateInput(
                attrs={"class": "form-control", "type": "date"}
            ),
            "show_cgpa_on_reports": forms.CheckboxInput(attrs={"class": "form-check-input"}),
            "show_gpa_insights": forms.CheckboxInput(attrs={"class": "form-check-input"}),
            "show_stream_guidance": forms.CheckboxInput(attrs={"class": "form-check-input"}),
            "enable_auto_remarks": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }


class AcademicSessionForm(forms.ModelForm):
    class Meta:
        model = AcademicSession
        fields = ["name"]
        widgets = {
            "name": forms.TextInput(
                attrs={"class": "form-control", "placeholder": "e.g., 2026/2027"}
            ),
        }


class TermForm(forms.ModelForm):
    class Meta:
        model = Term
        fields = ["session", "name", "term_commenced", "next_term_begins"]
        widgets = {
            "session": forms.Select(attrs={"class": "form-select"}),
            "name": forms.Select(attrs={"class": "form-select"}),
            "term_commenced": forms.DateInput(attrs={"class": "form-control", "type": "date"}),
            "next_term_begins": forms.DateInput(attrs={"class": "form-control", "type": "date"}),
        }


class ClassLevelForm(forms.ModelForm):
    class Meta:
        model = ClassLevel
        fields = ["name"]
        widgets = {
            "name": forms.TextInput(
                attrs={"class": "form-control", "placeholder": "e.g., JSS 1, SS 2"}
            ),
        }


class FeeCategoryForm(forms.ModelForm):
    class Meta:
        model = FeeCategory
        fields = ["name", "is_optional", "parent_category"]
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-control"}),
            "is_optional": forms.CheckboxInput(attrs={"class": "form-check-input"}),
            "parent_category": forms.Select(attrs={"class": "form-select"}),
        }


class FeeStructureForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field, related in (("class_level", "school"), ("term", "session")):
            self.fields[field].queryset = self.fields[field].queryset.select_related(related)

    class Meta:
        model = FeeStructure
        fields = ["class_level", "term", "category", "amount"]
        widgets = {
            "class_level": forms.Select(attrs={"class": "form-select"}),
            "term": forms.Select(attrs={"class": "form-select"}),
            "category": forms.Select(attrs={"class": "form-select"}),
            "amount": forms.NumberInput(
                attrs={"class": "form-control", "step": "0.01", "min": "0"}
            ),
        }


class BankAccountForm(forms.ModelForm):
    class Meta:
        model = BankAccount
        fields = ["bank_name", "account_number", "account_name", "is_active"]
        widgets = {
            "bank_name": forms.TextInput(
                attrs={"class": "form-control", "placeholder": "e.g., GTBank, Zenith"}
            ),
            "account_number": forms.TextInput(
                attrs={"class": "form-control", "placeholder": "10-digit account number"}
            ),
            "account_name": forms.TextInput(
                attrs={"class": "form-control", "placeholder": "School account name"}
            ),
            "is_active": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }


class StudentForm(forms.ModelForm):
    guardian_name = forms.CharField(required=False, label="Parent / Guardian Name", widget=forms.TextInput(attrs={"class": "form-control"}))
    guardian_phone = forms.CharField(required=False, label="Parent / Guardian Phone", widget=forms.TextInput(attrs={"class": "form-control"}))
    guardian_email = forms.EmailField(required=False, label="Parent / Guardian Email", widget=forms.EmailInput(attrs={"class": "form-control"}))
    term = forms.ModelChoiceField(
        queryset=Term.objects.select_related("session").all(),
        required=False,
        label="Registration Term",
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    selected_fees = forms.ModelMultipleChoiceField(
        queryset=FeeCategory.objects.none(),
        required=False,
        label="Fee Categories",
        widget=forms.CheckboxSelectMultiple(attrs={"class": "form-check-input"}),
    )

    class Meta:
        model = Student
        fields = [
            "admission_number",
            "first_name",
            "middle_name",
            "last_name",
            "gender",
            "class_level",
            "status",
        ]
        widgets = {
            "admission_number": forms.TextInput(attrs={"class": "form-control"}),
            "first_name": forms.TextInput(attrs={"class": "form-control"}),
            "middle_name": forms.TextInput(attrs={"class": "form-control"}),
            "last_name": forms.TextInput(attrs={"class": "form-control"}),
            "gender": forms.Select(attrs={"class": "form-select"}),
            "class_level": forms.Select(attrs={"class": "form-select"}),
            "status": forms.Select(attrs={"class": "form-select"}),
        }

    def __init__(self, *args, **kwargs):
        preset_class = kwargs.pop("preset_class", None)
        school = kwargs.pop("school", None) or getattr(preset_class, "school", None)
        super().__init__(*args, **kwargs)

        if school:
            self.fields["class_level"].queryset = ClassLevel.objects.filter(school=school).select_related("school").order_by("name")
            self.fields["term"].queryset = Term.objects.filter(session__school=school).select_related("session").order_by("-session__name", "name")
        else:
            self.fields["class_level"].queryset = ClassLevel.objects.none()
            self.fields["term"].queryset = Term.objects.none()
        categories_qs = (
            FeeCategory.objects.filter(Q(school=school) | Q(school__isnull=True)).order_by("name")
            if school
            else FeeCategory.objects.order_by("name")
        )
        if "selected_fees" in self.fields:
            self.fields["selected_fees"].queryset = categories_qs
            if not self.is_bound:
                self.fields["selected_fees"].initial = list(
                    categories_qs.filter(is_optional=False).values_list("id", flat=True)
                )

        if preset_class:
            self.fields["class_level"].initial = preset_class


class AssignFeeForm(forms.ModelForm):
    class Meta:
        model = StudentFee
        fields = ["term", "category", "amount", "discount_amount", "discount_reason"]
        widgets = {
            "term": forms.Select(attrs={"class": "form-select"}),
            "category": forms.Select(attrs={"class": "form-select"}),
            "amount": forms.NumberInput(
                attrs={"class": "form-control", "step": "0.01", "min": "0"}
            ),
            "discount_amount": forms.NumberInput(
                attrs={"class": "form-control", "step": "0.01", "min": "0"}
            ),
            "discount_reason": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "placeholder": "e.g., Sibling discount, Staff ward",
                }
            ),
        }

    def clean(self):
        cleaned = super().clean()
        amount = cleaned.get("amount") or ZERO
        discount = cleaned.get("discount_amount") or ZERO
        if discount < ZERO:
            self.add_error("discount_amount", "Discount cannot be negative.")
        elif discount > amount:
            self.add_error("discount_amount", "Discount cannot exceed the billed fee amount.")
        return cleaned


class InventoryItemForm(forms.ModelForm):
    class Meta:
        model = InventoryItem
        fields = ["name", "category", "unit_price", "stock_quantity"]
        widgets = {
            "name": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "placeholder": "e.g., Complete School Uniform",
                }
            ),
            "category": forms.Select(attrs={"class": "form-select"}),
            "unit_price": forms.NumberInput(
                attrs={"class": "form-control", "step": "0.01", "min": "0"}
            ),
            "stock_quantity": forms.NumberInput(
                attrs={"class": "form-control", "min": "0"}
            ),
        }