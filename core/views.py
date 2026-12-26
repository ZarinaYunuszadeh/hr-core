from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _

from . import scope
from .forms import DismissForm, HireForm, MoveForm
from .models import AuditLog, Branch, Employee, HRDocument


def _post(request, doc):
    try:
        doc.post()
    except ValidationError as e:
        transaction.set_rollback(True)
        return "; ".join(e.messages)
    messages.success(request, _("%(n)s o‘tkazildi") % {"n": doc.number})
    return None


@login_required
def home(request):
    u = request.user
    if u.role == u.Role.EMPLOYEE:
        return redirect("employee", pk=u.employee_id) if u.employee_id else render(request, "core/empty.html")
    emps = scope.employees_for(u).exclude(status=Employee.Status.DISMISSED)
    units = list(scope.units_for(u))
    ctx = {
        "total": emps.count(),
        "probation": emps.filter(status=Employee.Status.PROBATION).count(),
        "units": sum(x.units for x in units),
        "vacant": sum(x.vacant for x in units),
        "vacancies": [x for x in units if x.vacant],
        "docs": scope.documents_for(u)[:8],
    }
    return render(request, "core/home.html", ctx)


@login_required
def employees(request):
    u = request.user
    qs = scope.employees_for(u)
    q, branch, status = request.GET.get("q", "").strip(), request.GET.get("branch", ""), request.GET.get("status", "")
    if q:
        qs = qs.filter(Q(last_name__icontains=q) | Q(first_name__icontains=q) | Q(personnel_no__icontains=q) | Q(unit__position__name__icontains=q))
    if branch.isdigit():
        qs = qs.filter(unit__branch_id=branch)
    qs = qs.filter(status=status) if status else qs.exclude(status=Employee.Status.DISMISSED)
    return render(request, "core/employees.html", {"rows": qs, "q": q, "branch": branch, "status": status,
                                                   "branches": Branch.objects.filter(company=scope.company_of(u)), "statuses": Employee.Status.choices})


@login_required
def employee(request, pk):
    e = get_object_or_404(scope.employees_for(request.user), pk=pk)
    return render(request, "core/employee.html", {"e": e, "docs": e.documents.filter(posted=True).select_related("to_unit__position", "to_unit__branch", "from_unit__position", "from_unit__branch")})


@login_required
def staff(request):
    units = list(scope.units_for(request.user))
    return render(request, "core/staff.html", {"rows": units, "t_units": sum(x.units for x in units), "t_occ": sum(x.occupied for x in units), "t_vac": sum(x.vacant for x in units)})


@login_required
def documents(request):
    return render(request, "core/documents.html", {"rows": scope.documents_for(request.user)[:200]})


@login_required
def audit(request):
    scope.require_hr(request.user)
    return render(request, "core/audit.html", {"rows": AuditLog.objects.filter(company=scope.company_of(request.user)).select_related("user")[:200]})


@login_required
@transaction.atomic
def hire(request):
    u = request.user
    scope.require_hr(u)
    company = scope.company_of(u)
    form = HireForm(request.POST or None, units=scope.units_for(u))
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        no = f"T-{Employee.objects.filter(company=company).count() + 1:04d}"
        e = Employee.objects.create(company=company, personnel_no=no, last_name=d["last_name"], first_name=d["first_name"], middle_name=d["middle_name"], phone=d["phone"], status=Employee.Status.DISMISSED)
        doc = HRDocument(company=company, number=HRDocument.next_number(company), kind=HRDocument.Kind.HIRE, date=d["date"], employee=e, to_unit=d["unit"], probation_months=d["probation_months"], author=u)
        err = _post(request, doc)
        if not err:
            return redirect("employee", pk=e.pk)
        form.add_error(None, err)
    return render(request, "core/form.html", {"form": form, "title": _("Ishga qabul qilish buyrug‘i"), "ok": _("O‘tkazish")})


@login_required
@transaction.atomic
def move(request, pk):
    u = request.user
    scope.require_hr(u)
    e = get_object_or_404(scope.employees_for(u), pk=pk)
    form = MoveForm(request.POST or None, units=scope.units_for(u).exclude(pk=e.unit_id or 0))
    if request.method == "POST" and form.is_valid():
        doc = HRDocument(company=e.company, number=HRDocument.next_number(e.company), kind=HRDocument.Kind.TRANSFER, date=form.cleaned_data["date"], employee=e, to_unit=form.cleaned_data["unit"], author=u)
        err = _post(request, doc)
        if not err:
            return redirect("employee", pk=e.pk)
        form.add_error(None, err)
    return render(request, "core/form.html", {"form": form, "title": _("Boshqa ishga o‘tkazish") + " · " + e.full_name, "ok": _("O‘tkazish")})


@login_required
@transaction.atomic
def dismiss(request, pk):
    u = request.user
    scope.require_hr(u)
    e = get_object_or_404(scope.employees_for(u), pk=pk)
    form = DismissForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        doc = HRDocument(company=e.company, number=HRDocument.next_number(e.company), kind=HRDocument.Kind.DISMISSAL, date=form.cleaned_data["date"], employee=e, reason=form.cleaned_data["reason"], author=u)
        err = _post(request, doc)
        if not err:
            return redirect("employee", pk=e.pk)
        form.add_error(None, err)
    return render(request, "core/form.html", {"form": form, "title": _("Ishdan bo‘shatish buyrug‘i") + " · " + e.full_name, "ok": _("O‘tkazish")})
