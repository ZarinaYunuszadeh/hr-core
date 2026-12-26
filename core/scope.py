"""Kim nimani ko‘radi: hamma so‘rov shu yerdan o‘tadi."""
from django.core.exceptions import PermissionDenied
from .i18n import t as _
from .models import Employee, HRDocument, StaffUnit


def company_of(user):
    if not user.company_id:
        raise PermissionDenied(_("Пользователь не привязан к компании."))
    return user.company


def employees_for(user):
    qs = Employee.objects.filter(company=company_of(user)).select_related("unit__branch", "unit__department", "unit__position").defer("photo")
    if user.sees_whole_company:
        return qs
    if user.role == user.Role.BRANCH_MANAGER and user.branch_id:
        return qs.filter(unit__branch_id=user.branch_id)
    return qs.filter(pk=user.employee_id or 0)


def units_for(user):
    qs = StaffUnit.objects.filter(company=company_of(user)).select_related("branch", "department", "position", "reports_to")
    if user.sees_whole_company:
        return qs
    if user.role == user.Role.BRANCH_MANAGER and user.branch_id:
        return qs.filter(branch_id=user.branch_id)
    return qs.none()


def documents_for(user):
    qs = HRDocument.objects.filter(company=company_of(user)).select_related("employee", "to_unit__position", "to_unit__branch", "author")
    return qs if user.sees_whole_company else qs.filter(employee__in=employees_for(user))


def require_hr(user):
    if not user.can_edit_hr:
        raise PermissionDenied(_("Действие доступно только HR."))
