from django.contrib import admin
from django.urls import path, include

urlpatterns = [
    path('admin/', admin.site.urls),
    path('accounts/', include('django.contrib.auth.urls')), # <--- THIS LINE IS CRUCIAL FOR LOGOUT
    path('', include('core.urls')), 
]