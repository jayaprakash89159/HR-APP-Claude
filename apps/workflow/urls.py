from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.urls import path

app_name = 'workflow'

urlpatterns = [
    path('my-approvers/', login_required(lambda r: render(r, 'workflow/my_approvers.html')), name='my_approvers'),
]
