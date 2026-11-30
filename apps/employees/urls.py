"""WorkSphere HR - Employee Web URLs"""
from django.contrib.auth.decorators import login_required
from django.urls import path
from django.shortcuts import redirect, render
from apps.authentication.utils import hr_portal_only
app_name = 'employees'
urlpatterns = [
    path('', hr_portal_only(lambda r: render(r, 'employees/modern_list.html')), name='list'),
    path('profile/', login_required(lambda r: redirect('/me/')), name='profile'),
    path('documents/', login_required(lambda r: redirect('/me/documents/')), name='documents'),
]
