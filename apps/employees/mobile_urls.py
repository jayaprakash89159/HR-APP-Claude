"""Mobile app API (see apps.employees.mobile_api)."""
from django.urls import path

from . import mobile_api as m

urlpatterns = [
    path('home/', m.HomeView.as_view(), name='m_home'),
    path('grid/<str:key>/', m.GridView.as_view(), name='m_grid'),
    path('page/<str:key>/', m.PageView.as_view(), name='m_page'),
    path('form/<str:kind>/', m.FormView.as_view(), name='m_form'),
    path('action/', m.ActionView.as_view(), name='m_action'),
    path('approvals/', m.ApprovalsView.as_view(), name='m_approvals'),
    path('download/<str:what>/', m.DownloadView.as_view(), name='m_download'),
    path('download/<str:what>/<int:pk>/', m.DownloadView.as_view(), name='m_download_pk'),
]
