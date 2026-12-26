from django.contrib.auth import views as auth
from django.urls import path
from . import views
from .forms import LoginForm

urlpatterns = [
    path("", views.home, name="home"),
    path("login/", auth.LoginView.as_view(template_name="core/login.html", authentication_form=LoginForm), name="login"),
    path("logout/", auth.LogoutView.as_view(), name="logout"),
    path("manifest.webmanifest", views.manifest, name="manifest"),
    path("icon.svg", views.icon, name="icon"),
    path("employees/", views.employees, name="employees"),
    path("employees/hire/", views.hire, name="hire"),
    path("employees/<int:pk>/", views.employee, name="employee"),
    path("employees/<int:pk>/edit/", views.employee_edit, name="employee_edit"),
    path("employees/<int:pk>/move/", views.move, name="move"),
    path("employees/<int:pk>/dismiss/", views.dismiss, name="dismiss"),
    path("staff/", views.staff, name="staff"),
    path("staff/<int:pk>/", views.position, name="position"),
    path("staff/<int:pk>/edit/", views.position_edit, name="position_edit"),
    path("structure/", views.structure, name="structure"),
    path("documents/", views.documents, name="documents"),
    path("documents/<int:pk>/", views.document, name="document"),
    path("documents/<int:pk>/print/<str:kind>/", views.document_print, name="document_print"),
    path("files/<int:pk>/", views.file_download, name="file"),
    path("workplace/", views.workplace, name="workplace"),
    path("archive/", views.archive, name="archive"),
    path("assistant/", views.assistant, name="assistant"),
    path("templates/", views.tpls, name="tpls"),
    path("templates/upload/", views.tpl_upload, name="tpl_upload"),
    path("templates/new/", views.tpl_text, name="tpl_new"),
    path("templates/<int:pk>/edit/", views.tpl_text, name="tpl_edit"),
    path("templates/<int:pk>/file/", views.tpl_file, name="tpl_file"),
    path("templates/<int:pk>/create/", views.tpl_fill, name="tpl_fill"),
    path("templates/<int:pk>/delete/", views.tpl_delete, name="tpl_delete"),
    path("reports/", views.reports, name="reports"),
    path("audit/", views.audit, name="audit"),
    path("section/<str:key>/", views.planned, name="planned"),
]
