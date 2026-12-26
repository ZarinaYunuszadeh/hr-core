from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _

from . import scope
from .forms import DismissForm, EmployeeForm, HireForm, MoveForm
from .models import AuditLog, Branch, Employee, HRDocument

# Разделы, которые ещё не реализованы: показываем честную заглушку с планом.
PLANNED = {
    "recruiting": (_("Подбор персонала"), [_("Вакансии из вакантных единиц штатного расписания"), _("База кандидатов и этапы отбора"), _("Анкета кандидата через Telegram-бот"), _("Создание приёма на работу из карточки кандидата")]),
    "learning": (_("Адаптация и обучение"), [_("Программа адаптации: 1, 2, 3 и 30-й день"), _("Курсы, уроки и тесты"), _("Назначение курсов по профилю должности"), _("Карта компетенций")]),
    "time": (_("Учёт времени"), [_("Графики работы и смены"), _("Посещаемость по дням"), _("Табель учёта рабочего времени"), _("Отпуска, больничные и заявления")]),
    "payroll": (_("Зарплата"), [_("Виды начислений и удержаний"), _("Начисление зарплаты по табелю"), _("KPI и бонусы"), _("Ведомости и расчётные листки")]),
}


def _post(request, doc):
    try:
        doc.post()
    except ValidationError as e:
        transaction.set_rollback(True)
        return "; ".join(e.messages)
    messages.success(request, _("Документ %(n)s проведён") % {"n": doc.number})
    return None


@login_required
def home(request):
    u = request.user
    if u.role == u.Role.EMPLOYEE:
        return redirect("employee", pk=u.employee_id) if u.employee_id else render(request, "core/empty.html")
    emps = scope.employees_for(u).exclude(status=Employee.Status.DISMISSED)
    units = list(scope.units_for(u))
    by_branch = {}
    for x in units:
        by_branch[x.branch.name] = by_branch.get(x.branch.name, 0) + x.occupied
    ctx = {
        "total": emps.count(),
        "probation": emps.filter(status=Employee.Status.PROBATION).count(),
        "units": sum(x.units for x in units),
        "vacant": sum(x.vacant for x in units),
        "vacancies": [x for x in units if x.vacant],
        "docs": scope.documents_for(u)[:8],
        "by_branch": sorted(by_branch.items()),
        "probationers": emps.filter(status=Employee.Status.PROBATION)[:8],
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
def employee_edit(request, pk):
    u = request.user
    scope.require_hr(u)
    e = get_object_or_404(scope.employees_for(u), pk=pk)
    form = EmployeeForm(request.POST or None, initial={"phone": e.phone, "birth_date": e.birth_date})
    if request.method == "POST" and form.is_valid():
        e.phone, e.birth_date = form.cleaned_data["phone"], form.cleaned_data["birth_date"]
        e.save(update_fields=["phone", "birth_date"])
        AuditLog.objects.create(company=e.company, user=u, action="edit", target=e.full_name, details=_("Изменены личные данные"))
        messages.success(request, _("Записано"))
        return redirect("employee", pk=e.pk)
    return render(request, "core/form.html", {"form": form, "title": f"{e.full_name} ({_('Сотрудник')})", "ok": _("Записать и закрыть"), "back": e.pk})


@login_required
def staff(request):
    units = list(scope.units_for(request.user))
    return render(request, "core/staff.html", {"rows": units, "t_units": sum(x.units for x in units), "t_occ": sum(x.occupied for x in units), "t_vac": sum(x.vacant for x in units)})


@login_required
def structure(request):
    units = list(scope.units_for(request.user))

    def parent(c):
        if not c.reports_to_id:
            return None
        cands = [x for x in units if x.position_id == c.reports_to_id and x.pk != c.pk]
        same = [x for x in cands if x.branch_id == c.branch_id]
        return (same or cands or [None])[0]

    kids = {}
    roots = []
    for c in units:
        par = parent(c)
        (kids.setdefault(par.pk, []) if par else roots).append(c)

    def node(u, depth=0):
        return {"u": u, "kids": [node(c, depth + 1) for c in kids.get(u.pk, [])] if depth < 12 else []}

    return render(request, "core/structure.html", {"tree": [node(u) for u in roots]})


@login_required
def documents(request):
    return render(request, "core/documents.html", {"rows": scope.documents_for(request.user)[:200]})


@login_required
def reports(request):
    u = request.user
    emps = list(scope.employees_for(u).exclude(status=Employee.Status.DISMISSED).order_by("unit__branch__name", "unit__department__name", "last_name"))
    groups = []
    for e in emps:
        b, d = (e.unit.branch.name, e.unit.department.name) if e.unit else ("—", "—")
        if not groups or groups[-1]["name"] != b:
            groups.append({"name": b, "deps": [], "n": 0})
        g = groups[-1]
        if not g["deps"] or g["deps"][-1]["name"] != d:
            g["deps"].append({"name": d, "rows": []})
        g["deps"][-1]["rows"].append(e)
        g["n"] += 1
    return render(request, "core/reports.html", {"groups": groups, "total": len(emps)})


@login_required
def audit(request):
    scope.require_hr(request.user)
    return render(request, "core/audit.html", {"rows": AuditLog.objects.filter(company=scope.company_of(request.user)).select_related("user")[:200]})


@login_required
def planned(request, key):
    scope.company_of(request.user)
    if key not in PLANNED:
        from django.http import Http404
        raise Http404
    title, items = PLANNED[key]
    return render(request, "core/planned.html", {"title": title, "items": items})


def manifest(request):
    return HttpResponse('{"name":"HR: кадры и зарплата","short_name":"HR","start_url":"/","display":"standalone","background_color":"#FBED9E","theme_color":"#FBED9E","icons":[{"src":"/icon.svg","sizes":"any","type":"image/svg+xml","purpose":"any"}]}', content_type="application/manifest+json")


def icon(request):
    return HttpResponse('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512"><rect width="512" height="512" rx="96" fill="#FFDB4D"/><text x="256" y="330" font-family="Arial" font-size="220" font-weight="700" text-anchor="middle" fill="#333">HR</text></svg>', content_type="image/svg+xml")


@login_required
@transaction.atomic
def hire(request):
    u = request.user
    scope.require_hr(u)
    company = scope.company_of(u)
    form = HireForm(request.POST or None, units=scope.units_for(u))
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        no = f"Т-{Employee.objects.filter(company=company).count() + 1:04d}"
        e = Employee.objects.create(company=company, personnel_no=no, last_name=d["last_name"], first_name=d["first_name"], middle_name=d["middle_name"], phone=d["phone"], status=Employee.Status.DISMISSED)
        doc = HRDocument(company=company, number=HRDocument.next_number(company), kind=HRDocument.Kind.HIRE, date=d["date"], employee=e, to_unit=d["unit"], probation_months=d["probation_months"], author=u)
        err = _post(request, doc)
        if not err:
            return redirect("employee", pk=e.pk)
        form.add_error(None, err)
    return render(request, "core/form.html", {"form": form, "title": _("Приём на работу (создание)"), "ok": _("Провести и закрыть")})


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
    return render(request, "core/form.html", {"form": form, "title": _("Кадровый перевод (создание)"), "sub": e.full_name, "ok": _("Провести и закрыть"), "back": e.pk})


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
    return render(request, "core/form.html", {"form": form, "title": _("Увольнение (создание)"), "sub": e.full_name, "ok": _("Провести и закрыть"), "back": e.pk})
