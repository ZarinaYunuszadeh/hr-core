from django.contrib.auth import views as auth
from django.urls import path
from . import views

urlpatterns = [
    path("", views.home, name="home"),
    path("login/", auth.LoginView.as_view(template_name="core/login.html"), name="login"),
    path("logout/", auth.LogoutView.as_view(), name="logout"),
    path("employees/", views.employees, name="employees"),
    path("employees/hire/", views.hire, name="hire"),
    path("employees/<int:pk>/", views.employee, name="employee"),
    path("employees/<int:pk>/move/", views.move, name="move"),
    path("employees/<int:pk>/dismiss/", views.dismiss, name="dismiss"),
    path("staff/", views.staff, name="staff"),
    path("documents/", views.documents, name="documents"),
    path("audit/", views.audit, name="audit"),
]
