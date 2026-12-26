from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from . import models


@admin.register(models.User)
class CoreUserAdmin(UserAdmin):
    fieldsets = UserAdmin.fieldsets + (("HR", {"fields": ("company", "role", "branch", "employee")}),)
    list_display = ("username", "company", "role", "is_active")


for m in (models.Company, models.Branch, models.Department, models.Position, models.StaffUnit, models.Employee, models.HRDocument, models.AuditLog):
    admin.site.register(m)
