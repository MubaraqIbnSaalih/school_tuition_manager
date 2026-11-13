from django.shortcuts import render
from .models import Guardian

def guardian_list(request):
    guardians = Guardian.objects.all() 
    return render(request, 'guardian_list.html', {'guardians': guardians})
