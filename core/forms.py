from django import forms
from decimal import Decimal
from .models import Guardian, School, Student, ClassLevel, Payment, StudentFee, FeeCategory, Term, AcademicSession, FeeStructure

class SchoolForm(forms.ModelForm):
    class Meta:
        model = School
        fields = ['name', 'address'] # Removed 'school_type'
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control'}),
            'address': forms.Textarea(attrs={'rows': 3, 'class': 'form-control'}),
        }

class GuardianForm(forms.ModelForm):
    class Meta:
        model = Guardian
        fields = ['name', 'phone_number', 'email'] 
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control'}),
            'phone_number': forms.TextInput(attrs={'class': 'form-control'}),
            'email': forms.EmailInput(attrs={'class': 'form-control'}),
        }

class StudentForm(forms.ModelForm):
    guardian_name = forms.CharField(
        max_length=255, required=False, 
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Type guardian name (or leave blank)'})
    )
    
    # Add Term and Fee Selection
    term = forms.ModelChoiceField(
        queryset=Term.objects.all(), required=False, 
        widget=forms.Select(attrs={'class': 'form-select'}),
        help_text="Select a term if you are assigning fees now."
    )
    selected_fees = forms.ModelMultipleChoiceField(
        queryset=FeeCategory.objects.all(), required=False,
        widget=forms.CheckboxSelectMultiple(attrs={'class': 'form-check-input'}),
        help_text="Select the fees this student should pay."
    )
    
    class Meta:
        model = Student
        fields = ['first_name', 'middle_name', 'last_name', 'admission_number', 'class_level']
        widgets = {
            'first_name': forms.TextInput(attrs={'class': 'form-control'}),
            'middle_name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Optional'}),
            'last_name': forms.TextInput(attrs={'class': 'form-control'}),
            'admission_number': forms.TextInput(attrs={'class': 'form-control'}),
            'class_level': forms.Select(attrs={'class': 'form-select'}),
        }

    def __init__(self, *args, **kwargs):
        preset_class = kwargs.pop('preset_class', None)
        super().__init__(*args, **kwargs)
        if preset_class:
            self.fields['class_level'].initial = preset_class
            self.fields['class_level'].widget = forms.HiddenInput()

class PaymentForm(forms.ModelForm):
    class Meta:
        model = Payment
        fields = ['guardian', 'amount', 'payment_method', 'reference_number']
        widgets = {
            'guardian': forms.Select(attrs={'class': 'form-select'}),
            'amount': forms.NumberInput(attrs={'class': 'form-control', 'placeholder': 'e.g. 300000'}),
            'payment_method': forms.TextInput(attrs={'class': 'form-control'}),
            'reference_number': forms.TextInput(attrs={'class': 'form-control'}),
        }

class AssignFeeForm(forms.ModelForm):
    amount = forms.CharField(widget=forms.TextInput(attrs={'class': 'form-control money-input', 'placeholder': 'e.g. 50,000'}))
    class Meta:
        model = StudentFee
        fields = ['term', 'category', 'amount']
        widgets = {
            'term': forms.Select(attrs={'class': 'form-select'}),
            'category': forms.Select(attrs={'class': 'form-select'}),
        }
    def clean_amount(self):
        raw_amount = self.cleaned_data.get('amount')
        if not raw_amount: raise forms.ValidationError("This field is required.")
        clean_amount = str(raw_amount).replace(',', '').strip()
        try: return Decimal(clean_amount)
        except ValueError: raise forms.ValidationError("Enter a valid number.")

class FeeCategoryForm(forms.ModelForm):
    class Meta:
        model = FeeCategory
        fields = ['name', 'parent_category', 'is_optional']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. School Fees, Uniform, Transport'}),
            'parent_category': forms.Select(attrs={'class': 'form-select'}),
            'is_optional': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

class AcademicSessionForm(forms.ModelForm):
    class Meta:
        model = AcademicSession
        fields = ['name']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. 2024/2025'}),
        }

class TermForm(forms.ModelForm):
    class Meta:
        model = Term
        fields = ['session', 'name']
        widgets = {
            'session': forms.Select(attrs={'class': 'form-select'}),
            'name': forms.Select(attrs={'class': 'form-select'}),
        }

class ClassLevelForm(forms.ModelForm):
    class Meta:
        model = ClassLevel
        fields = ['name']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. JSS1, Primary 4'}),
        }


class FeeStructureForm(forms.ModelForm):
    class Meta:
        model = FeeStructure
        fields = ['class_level', 'term', 'category', 'amount']
        widgets = {
            'class_level': forms.Select(attrs={'class': 'form-select'}),
            'term': forms.Select(attrs={'class': 'form-select'}),
            'category': forms.Select(attrs={'class': 'form-select'}),
            'amount': forms.TextInput(attrs={'class': 'form-control money-input', 'placeholder': 'e.g. 150,000'}),
        }
    def clean_amount(self):
        raw_amount = self.cleaned_data.get('amount')
        if not raw_amount: raise forms.ValidationError("This field is required.")
        clean_amount = str(raw_amount).replace(',', '').strip()
        try: return Decimal(clean_amount)
        except ValueError: raise forms.ValidationError("Enter a valid number.")