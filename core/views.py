from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from .i18n import t as _

from . import scope
from . import ai
from . import docfill
from .forms import CandidateForm, SetupForm, UnitForm
from .forms import DismissForm, EmployeeForm, FillForm, HireForm, MoveForm, PositionForm, TemplateTextForm, TemplateUploadForm, UploadForm
from .models import Candidate, CandidateEvent
from .models import Attachment, AuditLog, Branch, Department, Employee, HRDocument, Position, StaffUnit, Template
from .models import Company, GreetingLog, Holiday
from .models import BizFilial, BizMonth, BizSettings
from . import biz

# Разделы, которые ещё не реализованы: показываем честную заглушку с планом.
PLANNED = {
    "learning": (_("Адаптация и обучение"), [_("Программа адаптации: 1, 2, 3 и 30-й день"), _("Курсы, уроки и тесты"), _("Назначение курсов по профилю должности"), _("Карта компетенций")]),
    "time": (_("Учёт времени"), [_("Графики работы и смены"), _("Посещаемость по дням"), _("Табель учёта рабочего времени"), _("Отпуска, больничные и заявления")]),
    "payroll": (_("Зарплата"), [_("Виды начислений и удержаний"), _("Начисление зарплаты по табелю"), _("KPI и бонусы"), _("Ведомости и расчётные листки")]),
}


def _post(request, doc):
    # Откатываем только сам документ (точка сохранения), чтобы страницу с ошибкой можно было показать дальше
    try:
        with transaction.atomic():
            doc.post()
    except ValidationError as e:
        return "; ".join(e.messages)
    messages.success(request, _("Документ %(n)s проведён") % {"n": doc.number})
    return None


MONTHS = ["Янв", "Фев", "Мар", "Апр", "Май", "Июн", "Июл", "Авг", "Сен", "Окт", "Ноя", "Дек"]


def _line(labels, values):
    """SVG-график из реальных значений."""
    w, h, pad = 320, 120, 18
    mx, mn = max(values), min(values)
    span = (mx - mn) or 1
    step = (w - 2 * pad) / max(1, len(values) - 1)
    pts = [(round(pad + i * step, 1), round(h - pad - (v - mn) / span * (h - 2 * pad - 14), 1)) for i, v in enumerate(values)]
    return {"w": w, "h": h, "poly": " ".join(f"{x},{y}" for x, y in pts), "ly": str(h - 1), "pts": [{"x": str(x), "y": str(y), "ty": str(round(y - 8, 1)), "v": str(v), "l": l} for (x, y), v, l in zip(pts, values, labels)]}


def _donut(parts):
    import math
    total = sum(p[1] for p in parts) or 1
    c, off, segs = 2 * math.pi * 40, 0, []
    for name, val, color in parts:
        ln = val / total * c
        segs.append({"name": name, "val": val, "color": color, "dash": f"{ln:.2f} {c - ln:.2f}", "off": f"{-off:.2f}"})
        off += ln
    return {"segs": segs, "total": sum(p[1] for p in parts)}


def _finish_probation(company):
    """Испытательный срок закончился по дате: сотрудник считается работающим без отдельного документа."""
    from django.utils import timezone
    today = timezone.localdate()
    for e in Employee.objects.filter(company=company, status=Employee.Status.PROBATION):
        d = e.documents.filter(kind=HRDocument.Kind.HIRE, posted=True).order_by("-date", "-id").first()
        if d and d.probation_end and d.probation_end < today:
            e.status = Employee.Status.ACTIVE
            e.save(update_fields=["status"])


def _greeting_default():
    return _("Уважаемая(ый) {Ism}! Коллектив {Kompaniya} от всей души поздравляет вас с днём рождения. Желаем здоровья, счастья и успехов в работе!")


def _holiday_defaults():
    """Праздники с постоянной датой и два переходящих без даты: их дату на год вписывает пользователь."""
    return [
        (1, 1, _("Новый год"), _("Дорогие коллеги! Поздравляем вас с Новым годом! Пусть новый год принесёт здоровье, радость и новые успехи каждому из вас и вашим семьям.")),
        (3, 8, _("Международный женский день"), _("Дорогие коллеги! Поздравляем с 8 Марта! Желаем здоровья, радости, тепла и весеннего настроения.")),
        (3, 21, _("Навруз"), _("Дорогие коллеги! Поздравляем с праздником Навруз! Пусть весна принесёт в каждый дом достаток, мир и хорошее настроение.")),
        (5, 9, _("День памяти и почестей"), _("Уважаемые коллеги! Поздравляем с Днём памяти и почестей. Мира, здоровья и благополучия вам и вашим близким.")),
        (9, 1, _("День независимости"), _("Уважаемые коллеги! Поздравляем с Днём независимости! Желаем мира, благополучия и успехов.")),
        (10, 1, _("День учителей и наставников"), _("Уважаемые коллеги! Поздравляем с Днём учителей и наставников. Спасибо всем, кто делится знаниями и опытом.")),
        (12, 8, _("День Конституции"), _("Уважаемые коллеги! Поздравляем с Днём Конституции! Желаем здоровья и благополучия.")),
        (None, None, _("Рамазан хайит"), _("Дорогие коллеги! Поздравляем с праздником Рамазан хайит! Мира, здоровья и благополучия вам и вашим семьям.")),
        (None, None, _("Курбан хайит"), _("Дорогие коллеги! Поздравляем с праздником Курбан хайит! Мира, здоровья и благополучия вам и вашим семьям.")),
    ]


def _holidays(company):
    """Список праздников компании; при первом обращении создаётся стандартный набор."""
    if not Holiday.objects.filter(company=company).exists():
        Holiday.objects.bulk_create([Holiday(company=company, month=m, day=d, name=n, text=t) for m, d, n, t in _holiday_defaults()])
    return sorted(Holiday.objects.filter(company=company), key=lambda h: (h.month is None, h.month or 0, h.day or 0, h.name))


def _parse_day(text):
    """«01.01» — каждый год; «20.03.2027» — только в этом году. Возвращает (месяц, день, год) или None."""
    import datetime
    parts = [p for p in (text or "").strip().replace("/", ".").replace("-", ".").split(".") if p]
    if len(parts) not in (2, 3) or not all(p.isdigit() for p in parts):
        return None
    d, m = int(parts[0]), int(parts[1])
    y = int(parts[2]) if len(parts) == 3 else None
    if y is not None and y < 100:
        y += 2000
    try:
        datetime.date(y or 2028, m, d)
    except ValueError:
        return None
    return m, d, y


def timezone_today():
    from django.utils import timezone
    return timezone.localdate()


def _sms_phone(raw):
    """Номер для отправки: только цифры и плюс; слишком короткий считаем пустым."""
    p = "".join(ch for ch in (raw or "") if ch.isdigit() or ch == "+")
    return p if len(p.lstrip("+")) >= 9 else ""


def _greetings_today(company, today):
    """Кому и что отправить сегодня: именинникам с именем, в праздник всем один общий текст."""
    sign = ("\n\n" + company.greeting_sign) if company.greeting_sign else ""
    greet = (company.birthday_text or "").strip() or _greeting_default()
    emps = list(Employee.objects.filter(company=company).exclude(status=Employee.Status.DISMISSED))
    out = []
    for e in emps:
        b = e.birth_date
        if b and (b.month, b.day) == (today.month, today.day) or (b and (b.month, b.day) == (2, 29) and (today.month, today.day) == (2, 28) and today.year % 4):
            out.append((e, "birthday", greet.replace("{Ism}", e.first_name).replace("{F.I.Sh.}", e.full_name).replace("{Kompaniya}", company.name) + sign))
    for h in _holidays(company):
        if h.next_date(today) == today and h.text.strip():
            out += [(e, f"holiday:{h.pk}", h.text.strip() + sign) for e in emps]
    return out


def sms_feed(request, key, mode="today"):
    """Телефон HR раз в день забирает отсюда список «номер + текст» и сам отправляет SMS со своей SIM-карты."""
    import hmac
    from django.http import JsonResponse
    from django.utils import timezone
    company = Company.objects.filter(sms_key=key).first() if len(key) >= 32 else None
    if not company or not hmac.compare_digest(company.sms_key, key):
        raise Http404
    if mode == "test":
        phone = _sms_phone(company.sms_test_phone)
        text = _("Проверка HR Markaz: если вы читаете это сообщение, автоматическая отправка работает.")
        h = Holiday.objects.filter(company=company, pk=company.sms_test_holiday).first() if company.sms_test_holiday else None
        if h and h.text.strip():
            text = h.text.strip() + (("\n\n" + company.greeting_sign) if company.greeting_sign else "")
        return JsonResponse({"messages": [{"phone": phone, "text": text}] if phone else []}, json_dumps_params={"ensure_ascii": False})
    today = timezone.localdate()
    msgs = []
    with transaction.atomic():
        for e, kind, text in _greetings_today(company, today):
            phone = _sms_phone(e.phone)
            if not phone:
                continue
            _log, new = GreetingLog.objects.get_or_create(company=company, date=today, employee=e, kind=kind)
            if new:
                msgs.append({"phone": phone, "text": text})
    return JsonResponse({"messages": msgs}, json_dumps_params={"ensure_ascii": False})


@login_required
@transaction.atomic
def greeting(request):
    """Поздравления: текст ко дню рождения (с именем) и общие тексты к праздникам (без имени)."""
    u = request.user
    scope.require_hr(u)
    company = scope.company_of(u)
    items = _holidays(company)
    bad = []
    if request.method == "POST":
        P = request.POST
        if P.get("reset"):
            company.birthday_text = ""
            company.save(update_fields=["birthday_text"])
            return redirect("greeting")
        if P.get("sms") in ("new", "off"):
            import secrets
            company.sms_key = secrets.token_urlsafe(32) if P["sms"] == "new" else ""
            company.save(update_fields=["sms_key"])
            AuditLog.objects.create(company=company, user=u, action="settings", target=_("Поздравления"), details=_("Ссылка для телефона создана заново") if company.sms_key else _("Ссылка для телефона отключена"))
            return redirect(reverse("greeting") + "#sms")
        if P.get("defaults"):
            Holiday.objects.filter(company=company).delete()
            _holidays(company)
            messages.success(request, _("Праздники и тексты восстановлены на языке программы"))
            return redirect("greeting")
        if P.get("delete", "").isdigit():
            Holiday.objects.filter(company=company, pk=P["delete"]).delete()
            return redirect("greeting")
        company.birthday_text = P.get("text", "").strip()[:600]
        company.greeting_sign = " ".join(P.get("sign", "").split())[:200]
        company.sms_test_phone = P.get("sms_test_phone", company.sms_test_phone).strip()[:30]
        pick = P.get("sms_test_holiday", "")
        company.sms_test_holiday = int(pick) if pick.isdigit() and Holiday.objects.filter(company=company, pk=pick).exists() else None
        company.save(update_fields=["birthday_text", "greeting_sign", "sms_test_phone", "sms_test_holiday"])
        for h in items:
            name = P.get(f"h{h.pk}_name", "").strip()[:120]
            if not name:
                continue
            raw = P.get(f"h{h.pk}_date", "").strip()
            when = _parse_day(raw) if raw else (None, None, None)
            if when is None:
                bad.append(name)
                when = (h.month, h.day, h.year)
            h.name, h.text, h.active = name, P.get(f"h{h.pk}_text", "").strip()[:600], bool(P.get(f"h{h.pk}_on"))
            h.month, h.day, h.year = when
            h.save()
        name = P.get("new_name", "").strip()[:120]
        if name:
            raw = P.get("new_date", "").strip()
            when = _parse_day(raw) if raw else (None, None, None)
            if when is None:
                bad.append(name)
            else:
                Holiday.objects.create(company=company, name=name, month=when[0], day=when[1], year=when[2], text=P.get("new_text", "").strip()[:600])
        if bad:
            messages.error(request, _("Дата введена неверно:") + " " + ", ".join(bad) + ". " + _("Пример: 01.01 или 20.03.2027"))
        else:
            messages.success(request, _("Записано"))
        return redirect("greeting")
    text = company.birthday_text or _greeting_default()
    return render(request, "core/greeting.html", {"text": text, "own": bool(company.birthday_text), "items": items, "sign": company.greeting_sign,
                                                  "sms_url": request.build_absolute_uri(reverse("sms_feed", args=[company.sms_key])) if company.sms_key else "",
                                                  "sms_test_url": request.build_absolute_uri(reverse("sms_feed_test", args=[company.sms_key])) if company.sms_key else "",
                                                  "sms_test_phone": company.sms_test_phone, "sms_test_holiday": company.sms_test_holiday, "sms_today": GreetingLog.objects.filter(company=company, date=timezone_today()).count(),
                                                  "sms_no_phone": Employee.objects.filter(company=company, phone__in=["", "+998", "+998 "]).exclude(status=Employee.Status.DISMISSED).count(),
                                                  "sample": text.replace("{Ism}", "Madina").replace("{F.I.Sh.}", "Karimova Madina").replace("{Kompaniya}", company.name)})


@login_required
def home(request):
    from datetime import date, timedelta
    from django.utils import timezone
    u = request.user
    if u.role == u.Role.EMPLOYEE:
        return redirect("employee", pk=u.employee_id) if u.employee_id else render(request, "core/empty.html")
    if u.can_edit_hr and not StaffUnit.objects.filter(company=scope.company_of(u)).exists():
        return redirect("setup")
    _finish_probation(scope.company_of(u))
    all_emps = list(scope.employees_for(u))
    emps = [e for e in all_emps if e.status != Employee.Status.DISMISSED]
    units = list(scope.units_for(u))
    today = timezone.localdate()
    m0 = today.replace(day=1)
    total, t_units = len(emps), sum(x.units for x in units)
    vacant = sum(x.vacant for x in units)
    probation = [e for e in emps if e.status == Employee.Status.PROBATION]
    hired_m = sum(1 for e in all_emps if e.hired_on and e.hired_on >= m0)
    fired_m = sum(1 for e in all_emps if e.dismissed_on and e.dismissed_on >= m0)
    no_phone = sum(1 for e in emps if not e.phone)
    no_birth = sum(1 for e in emps if not e.birth_date)
    by_branch = {}
    for x in units:
        by_branch[x.branch.name] = by_branch.get(x.branch.name, 0) + x.occupied
    mxb = max(by_branch.values(), default=1) or 1
    # численность на конец каждого из последних 6 месяцев: из дат приёма и увольнения
    labels, values, d = [], [], m0
    ends = []
    for _i in range(6):
        nxt = (d.replace(day=28) + timedelta(days=4)).replace(day=1)
        ends.append((d, min(nxt - timedelta(days=1), today)))
        d = (d - timedelta(days=1)).replace(day=1)
    for start, end in reversed(ends):
        labels.append(_(MONTHS[start.month - 1]))
        values.append(sum(1 for e in all_emps if e.hired_on and e.hired_on <= end and (not e.dismissed_on or e.dismissed_on > end)))
    # Дни рождения: сегодня и в ближайшие две недели (29 февраля в невисокосный год отмечаем 28-го)
    def next_birthday(b):
        for y in (today.year, today.year + 1):
            try:
                d = b.replace(year=y)
            except ValueError:
                d = b.replace(year=y, day=28)
            if d >= today:
                return d
    soon = sorted(((next_birthday(e.birth_date), e) for e in emps if e.birth_date), key=lambda x: (x[0], x[1].last_name))
    company = scope.company_of(u)
    greet = (company.birthday_text or "").strip() or _greeting_default()
    sign = ("\n\n" + company.greeting_sign) if company.greeting_sign else ""
    bdays = []
    for d, e in soon:
        days = (d - today).days
        if days > 14:
            break
        text = greet.replace("{Ism}", e.first_name).replace("{F.I.Sh.}", e.full_name).replace("{Kompaniya}", company.name) + sign
        bdays.append({"e": e, "date": d, "days": days, "today": days == 0, "text": text, "initials": ((e.last_name[:1] + e.first_name[:1]) or "?").upper(), "tone": e.pk % 5,
                      "phone": "".join(ch for ch in e.phone if ch.isdigit() or ch == "+") if e.phone and len(e.phone.strip()) > 6 else ""})
    b_today = [b for b in bdays if b["today"]]
    hols = sorted(((h.next_date(today), h) for h in _holidays(company)), key=lambda x: (x[0] is None, x[0] or today))
    hols = [{"h": h, "date": d, "days": (d - today).days, "today": d == today, "text": h.text + sign} for d, h in hols if d and (d - today).days <= 10]
    h_today = [x for x in hols if x["today"]]
    # Задачи с приоритетом: 1 — срочно, 2 — на этой неделе, 3 — когда будет время
    tasks = []
    if h_today:
        tasks.append((1, _("Поздравьте коллектив с праздником"), ", ".join(x["h"].name for x in h_today), "#bday"))
    if b_today:
        tasks.append((1, _("Поздравьте с днём рождения") + f": {len(b_today)}", ", ".join(b["e"].full_name for b in b_today[:3]), "#bday"))
    if probation:
        tasks.append((1, _("Испытательный срок") + f": {len(probation)}", _("Проверьте сроки и примите решение"), reverse("employees") + "?show=probation"))
    if u.can_edit_hr and (not company.signer_name or Branch.objects.filter(company=company, employer="").exists()):
        tasks.append((2, _("Не заполнены реквизиты приказов"), _("Без них в приказах остаются пустые строки"), reverse("doc_settings")))
    if vacant:
        tasks.append((2, _("Вакантные штатные единицы") + f": {vacant}", _("Откройте штатное расписание"), reverse("staff") + "?vacant=1"))
    if no_phone:
        tasks.append((3, _("Карточки без телефона") + f": {no_phone}", _("Заполните личные данные сотрудников"), reverse("employees")))
    if no_birth:
        tasks.append((3, _("Карточки без даты рождения") + f": {no_birth}", _("Без даты программа не напомнит о дне рождения"), reverse("employees")))
    tasks.sort(key=lambda t: t[0])
    levels = {1: _("Срочно"), 2: _("На этой неделе"), 3: _("Когда будет время")}
    tasks = [{"level": lv, "level_name": levels[lv], "title": t, "sub": sb, "url": url} for lv, t, sb, url in tasks]
    K = HRDocument.Kind
    kind_names = {K.HIRE: _("Приём на работу"), K.TRANSFER: _("Ротация"), K.DISMISSAL: _("Увольнение")}
    recent = list(scope.documents_for(u).select_related("from_unit__position", "from_unit__branch").order_by("-date", "-id")[:6])
    for d in recent:
        cur = d.to_unit if d.kind in (K.HIRE, K.TRANSFER) else d.from_unit
        d.kind_name = kind_names.get(d.kind, d.get_kind_display())
        d.place = f"{cur.position} · {cur.branch}" if cur else ""
        d.initials = ((d.employee.last_name[:1] + d.employee.first_name[:1]) or "?").upper()
        d.tone = d.employee_id % 5
    avg = (values[-1] + values[-2]) / 2 if len(values) > 1 and (values[-1] + values[-2]) else 0
    ctx = {
        "today": today, "total": total, "probation": len(probation), "units": t_units, "vacant": vacant,
        "hired_m": hired_m, "fired_m": fired_m, "fill": round(total / t_units * 100) if t_units else 0,
        "docs_m": scope.documents_for(u).filter(date__gte=m0).count(),
        "tasks": tasks, "docs": recent, "bdays": bdays, "b_today": b_today, "b_next": bdays[0] if bdays and not b_today else None,
        "b_later": (soon[0] if soon and not bdays else None), "no_birth": no_birth, "has_birth": bool(soon), "h_today": h_today, "h_soon": [x for x in hols if not x["today"]], "b_soon": [b for b in bdays if not b["today"]],
        "by_branch": [(n, c, round(c / mxb * 100)) for n, c in sorted(by_branch.items())],
        "donut": _donut([(_("Работает"), total - len(probation), "#0E9AA7"), (_("Испытательный срок"), len(probation), "#FFB454"), (_("Вакантно"), vacant, "#D5E6E8")]),
        "donut_urls": [reverse("employees"), reverse("employees") + "?show=probation", reverse("staff") + "?vacant=1"],
        "line": _line(labels, values),
        "turnover": f"{fired_m / avg * 100:.1f}".replace(".", ",") if avg else "0",
    }
    return render(request, "core/home.html", ctx)


SORTS = {"name": ["last_name", "first_name"], "no": ["personnel_no"], "pos": ["unit__position__name", "last_name"], "branch": ["unit__branch__name", "last_name"], "dep": ["unit__department__name", "last_name"], "hired": ["hired_on"], "status": ["status", "last_name"]}
LIST_COLS = ("name", "pos", "branch", "hired", "status")
COLS = [("name", "Сотрудник"), ("no", "Табельный номер"), ("pos", "Должность"), ("branch", "Филиал"), ("dep", "Подразделение"), ("hired", "Дата приёма"), ("status", "Состояние")]


def _tenure(start, today):
    """Стаж словами: «2 г. 3 мес.», «5 мес.», «12 дн.»."""
    if not start or start > today:
        return ""
    months = (today.year - start.year) * 12 + today.month - start.month - (1 if today.day < start.day else 0)
    if months < 1:
        return f"{(today - start).days} {_('дн.')}"
    y, m = divmod(months, 12)
    return " ".join(filter(None, [f"{y} {_('г.')}" if y else "", f"{m} {_('мес.')}" if m else ""]))


@login_required
def employees(request):
    import calendar
    import datetime
    from django.utils import timezone
    u = request.user
    _finish_probation(scope.company_of(request.user))
    S = Employee.Status
    today = timezone.localdate()
    scoped = scope.employees_for(u)
    G = request.GET
    q, branch, show, period = G.get("q", "").strip(), G.get("branch", ""), G.get("show", ""), G.get("period", "")
    if show not in ("hired", "left", "probation"):
        show = ""

    def day(text):
        """Дата, набранная руками: 01.12.2026 (допускаем 1.12.26 и 2026-12-01)."""
        text = (text or "").strip()
        for fmt in ("%d.%m.%Y", "%d.%m.%y", "%Y-%m-%d"):
            try:
                return datetime.datetime.strptime(text, fmt).date()
            except ValueError:
                pass
        return None

    # Период: даты «с» и «по» (по умолчанию текущий месяц) или period=all — за всё время.
    month_start = today.replace(day=1)
    month_end = today.replace(day=calendar.monthrange(today.year, today.month)[1])
    start = end = None
    bad = False
    if period != "all":
        period = ""
        raw_from, raw_to = G.get("from", ""), G.get("to", "")
        start, end = day(raw_from), day(raw_to)
        bad = bool((raw_from.strip() and not start) or (raw_to.strip() and not end))
        if start and not end:
            end = start.replace(day=calendar.monthrange(start.year, start.month)[1])
        elif end and not start:
            start = end.replace(day=1)
        elif not start:
            start, end = month_start, month_end
        if start > end:
            start, end = end, start
    is_now = bool(start) and (start, end) == (month_start, month_end)
    current = period == "all" or end >= today
    in_hired = Q(hired_on__range=(start, end)) if start else Q(hired_on__isnull=False)
    in_left = Q(status=S.DISMISSED) & (Q(dismissed_on__range=(start, end)) if start else Q())
    # Кто числился на конец периода: принят не позже конца месяца и не уволен к этому дню
    staff = ~Q(status=S.DISMISSED) if current else (Q(hired_on__lte=end) | Q(hired_on__isnull=True)) & (~Q(status=S.DISMISSED) | Q(dismissed_on__gt=end))
    working = scoped.filter(staff)
    per_branch = {}
    for b in working.exclude(unit=None).values_list("unit__branch_id", flat=True):
        per_branch[b] = per_branch.get(b, 0) + 1
    qs = scoped
    if q:
        qs = qs.filter(Q(last_name__icontains=q) | Q(first_name__icontains=q) | Q(personnel_no__icontains=q) | Q(unit__position__name__icontains=q) | Q(phone__icontains=q))
    if branch.isdigit():
        qs = qs.filter(unit__branch_id=branch)
    qs = qs.filter({"hired": in_hired, "left": in_left, "probation": Q(status=S.PROBATION), "": staff}[show])
    sort, direction = G.get("sort", "name"), G.get("dir", "asc")
    if sort not in SORTS:
        sort = "name"
    qs = qs.order_by(*[("-" if direction == "desc" else "") + f for f in SORTS[sort]]).select_related("unit__position", "unit__branch", "unit__department").defer("photo")
    base = G.copy()
    for k in ("sort", "dir", "format", "status", "new", "from", "to", "period"):
        base.pop(k, None)
    if period == "all":
        base["period"] = "all"
    elif not is_now:
        base["from"], base["to"] = f"{start:%d.%m.%Y}", f"{end:%d.%m.%Y}"

    def link(**change):
        p = base.copy()
        for k, v in change.items():
            p.pop(k, None)
            if v:
                p[k] = v
        return "?" + p.urlencode() if p else "?"

    cols = [{"key": k, "label": _(l), "on": k == sort, "desc": k == sort and direction == "desc",
             "url": "?" + "&".join(filter(None, [base.urlencode(), f"sort={k}", "dir=desc" if k == sort and direction != "desc" else "dir=asc"]))} for k, l in COLS if k in LIST_COLS]
    rows = list(qs)
    for e in rows:
        e.tenure = _tenure(e.hired_on, e.dismissed_on or today)
        e.initials = ((e.last_name[:1] + e.first_name[:1]) or "?").upper()
        e.tone = (e.pk or 0) % 5
    if G.get("format") == "xlsx":
        from . import importer
        return _serve(importer.people_bytes(scope.company_of(u).name, rows, today, sees_pay=False), Attachment.TYPES["xlsx"], f"{_('Сотрудники')} {today:%d.%m.%Y}.xlsx", inline=False)
    span = _("за всё время") if not start else f"{start:%d.%m.%Y} – {end:%d.%m.%Y}"
    tiles = [{"label": _("Работают") if current else _("Работали на конец периода"), "n": working.count(), "url": link(show=""), "on": not show, "hint": _("сейчас") if current else f"{end:%d.%m.%Y}"},
             {"label": _("Принято"), "n": scoped.filter(in_hired).count(), "url": link(show="hired"), "on": show == "hired", "hint": span},
             {"label": _("Уволено"), "n": scoped.filter(in_left).count(), "url": link(show="left"), "on": show == "left", "hint": span},
             {"label": _("На испытательном сроке"), "n": scoped.filter(status=S.PROBATION).count(), "url": link(show="probation"), "on": show == "probation", "hint": _("сейчас")}]
    brs = list(Branch.objects.filter(company=scope.company_of(u)).order_by("name"))
    chips = [{"label": _("Все филиалы"), "n": working.count(), "url": link(branch=""), "on": not branch}] + [{"label": b.name, "n": per_branch.get(b.pk, 0), "url": link(branch=str(b.pk)), "on": branch == str(b.pk)} for b in brs]
    def month_link(d):
        return link(period="", **{"from": f"{d.replace(day=1):%d.%m.%Y}", "to": f"{d.replace(day=calendar.monthrange(d.year, d.month)[1]):%d.%m.%Y}"})

    nav = {"from": f"{start:%d.%m.%Y}" if start else "", "to": f"{end:%d.%m.%Y}" if start else "", "all": period == "all", "is_now": is_now, "bad": bad,
           "prev": month_link(start.replace(day=1) - datetime.timedelta(days=1)) if start else "",
           "next": month_link(end.replace(day=calendar.monthrange(end.year, end.month)[1]) + datetime.timedelta(days=1)) if start and end < month_end else "",
           "all_url": link(period="all", **{"from": "", "to": ""}), "now_url": link(period="", **{"from": "", "to": ""})}
    return render(request, "core/employees.html", {"rows": rows, "q": q, "branch": branch, "show": show, "period": period, "cols": cols, "sort": sort, "dir": direction, "tiles": tiles, "chips": chips, "nav": nav,
                                                   "filtered": bool(q or branch or show or not is_now), "xlsx": link(format="xlsx")})


@login_required
def employee(request, pk):
    e = get_object_or_404(scope.employees_for(request.user), pk=pk)
    tab = request.GET.get("tab", "main")
    return render(request, "core/employee.html", {"e": e, "tab": tab if tab in ("main", "hist") else "main", "docs": e.documents.filter(posted=True).select_related("to_unit__position", "to_unit__branch", "from_unit__position", "from_unit__branch")})


@login_required
def employee_photo(request, pk):
    e = get_object_or_404(scope.employees_for(request.user), pk=pk)
    if not e.photo:
        raise Http404
    return _serve(e.photo, e.photo_type or "image/jpeg", f"photo-{e.pk}", inline=True)


@login_required
def employee_edit(request, pk):
    u = request.user
    scope.require_hr(u)
    e = get_object_or_404(scope.employees_for(u), pk=pk)
    form = EmployeeForm(request.POST or None, request.FILES or None, employee=e, initial={"phone": e.phone or "+998 ", "birth_date": e.birth_date, "address": e.address})
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        e.phone, e.birth_date, e.address = d["phone"], d["birth_date"], d["address"]
        if d["photo"]:
            e.photo, e.photo_type = d["photo"].read(), d["photo"].photo_type
        e.save()
        AuditLog.objects.create(company=e.company, user=u, action="edit", target=e.full_name, details=_("Изменены личные данные"))
        messages.success(request, _("Записано"))
        return redirect("employee", pk=e.pk)
    return render(request, "core/form.html", {"form": form, "title": _("Данные сотрудника"), "sub": e.full_name, "ok": _("Записать"), "back": e.pk, "multipart": True})


@login_required
def staff(request):
    """Штатное расписание: филиал → подразделение → должности, с итогами и фамилиями."""
    u = request.user
    units = scope.units_for(u)
    branch = request.GET.get("branch", "")
    if branch.isdigit():
        units = units.filter(branch_id=branch)
    only_vac = bool(request.GET.get("vacant"))
    units = list(units.order_by("branch__name", "department__name", "position__name"))
    people = {}
    for e in scope.employees_for(u).exclude(status=Employee.Status.DISMISSED).order_by("last_name", "first_name"):
        people.setdefault(e.unit_id, []).append(e)
    groups = []
    for x in units:
        ppl = people.get(x.pk, [])
        x.occ, x.vac = len(ppl), max(0, x.units - len(ppl))
        x.all_names = ", ".join(f"{e.last_name} {e.first_name}" for e in ppl)
        x.people = ppl
        x.pct = round(min(x.occ, x.units) / x.units * 100) if x.units else 0
        x.fund = (x.salary or 0) * x.units
        if only_vac and not x.vac:
            continue
        if not groups or groups[-1]["id"] != x.branch_id:
            groups.append({"id": x.branch_id, "name": x.branch.name, "deps": [], "units": 0, "occ": 0, "vac": 0, "fund": 0})
        g = groups[-1]
        if not g["deps"] or g["deps"][-1]["id"] != x.department_id:
            g["deps"].append({"id": x.department_id, "name": x.department.name, "rows": [], "units": 0, "occ": 0, "vac": 0, "fund": 0})
        d = g["deps"][-1]
        d["rows"].append(x)
        for t in (g, d):
            t["units"] += x.units
            t["occ"] += x.occ
            t["vac"] += x.vac
            t["fund"] += x.fund
    tot = lambda k: sum(g[k] for g in groups)
    for g in groups:
        for t in [g] + g["deps"]:
            t["pct"] = round(t["occ"] / t["units"] * 100) if t["units"] else 0
    pay = u.sees_whole_company
    if request.GET.get("format") == "xlsx":
        from django.utils import timezone
        from . import importer
        today = timezone.localdate()
        return _serve(importer.staff_bytes(scope.company_of(u).name, groups, None, pay, today), Attachment.TYPES["xlsx"], f"{_('Штатное расписание')} {today:%d.%m.%Y}.xlsx", inline=False)
    return render(request, "core/staff.html", {"groups": groups, "has_pay": pay and any(x.salary for x in units), "branch": branch, "only_vac": only_vac, "branches": Branch.objects.filter(company=scope.company_of(u)),
                                               "t_units": tot("units"), "t_occ": tot("occ"), "t_vac": tot("vac"), "t_fund": tot("fund"), "pay": u.sees_whole_company, "fill": round(tot("occ") / tot("units") * 100) if tot("units") else 0})


def _lines(text):
    return [x.strip() for x in text.splitlines() if x.strip()]


@login_required
def position(request, pk):
    u = request.user
    unit = get_object_or_404(scope.units_for(u), pk=pk)
    p = unit.position
    subs = sorted({x.position.name for x in scope.units_for(u) if x.reports_to_id == p.pk})
    people = scope.employees_for(u).filter(unit=unit).exclude(status=Employee.Status.DISMISSED)
    return render(request, "core/position.html", {"unit": unit, "p": p, "subs": subs, "people": people, "duties": _lines(p.duties), "reqs": _lines(p.requirements)})


@login_required
def position_edit(request, pk):
    u = request.user
    scope.require_hr(u)
    unit = get_object_or_404(scope.units_for(u), pk=pk)
    p = unit.position
    form = PositionForm(request.POST or None, initial={"purpose": p.purpose, "duties": p.duties, "requirements": p.requirements})
    if request.method == "POST" and form.is_valid():
        p.purpose, p.duties, p.requirements = (form.cleaned_data[k] for k in ("purpose", "duties", "requirements"))
        p.save()
        AuditLog.objects.create(company=p.company, user=u, action="edit", target=p.name, details=_("Изменён профиль должности"))
        messages.success(request, _("Записано"))
        return redirect("position", pk=unit.pk)
    return render(request, "core/form.html", {"form": form, "title": f"{p.name} ({_('Профиль должности')})", "ok": _("Записать и закрыть"), "back_url": reverse("position", args=[unit.pk]), "wide": True})


def _tree(units):
    """Дерево подчинённости: руководитель ищется сначала в том же филиале, затем в любом."""
    def parent(c):
        if not c.reports_to_id:
            return None
        cands = [x for x in units if x.position_id == c.reports_to_id and x.pk != c.pk]
        same = [x for x in cands if x.branch_id == c.branch_id]
        return (same or cands or [None])[0]

    kids, roots = {}, []
    for c in units:
        par = parent(c)
        (kids.setdefault(par.pk, []) if par else roots).append(c)

    def node(u, depth=0):
        ch = [node(c, depth + 1) for c in kids.get(u.pk, [])] if depth < 12 else []
        ch.sort(key=lambda c: (bool(c["kids"]), c["u"].branch.name, c["u"].position.name))
        # Подчинённые одного руководителя всегда стоят в один ряд: так видно, что они равны между собой
        # Если их четверо и больше и ни у кого нет своих подчинённых, ставим в две колонки по обе стороны общей линии
        return {"u": u, "kids": ch, "stack": False, "comb": len(ch) >= 4 and not any(c["kids"] for c in ch)}

    return [node(u) for u in roots]


@login_required
def structure(request):
    u = request.user
    units = list(scope.units_for(u))
    people = {}
    for e in scope.employees_for(u).exclude(status=Employee.Status.DISMISSED).order_by("last_name"):
        people.setdefault(e.unit_id, []).append(e)
    for x in units:
        ppl = people.get(x.pk, [])
        x.occ = len(ppl)
        x.vac = max(0, x.units - x.occ)
        x.names = [f"{e.last_name} {e.first_name}" for e in ppl[:20]]
        x.more = max(0, len(ppl) - 20)
        x.all_names = ", ".join(f"{e.last_name} {e.first_name[:1]}." for e in ppl[:4]) + (" " + _("и ещё") + f" {len(ppl) - 4}" if len(ppl) > 4 else "")
    mode = "list" if request.GET.get("view") == "list" else "chart"
    tree = _tree(units)
    # Список: по филиалам, внутри филиала в порядке подчинённости, с отступом по уровню
    groups, order = {}, []

    def walk(n, depth, boss):
        b = n["u"].branch
        if b.pk not in groups:
            groups[b.pk] = {"name": b.name, "rows": [], "units": 0, "occ": 0, "vac": 0}
            order.append(b.pk)
        g = groups[b.pk]
        g["rows"].append({"u": n["u"], "depth": depth, "boss": boss})
        g["units"] += n["u"].units
        g["occ"] += n["u"].occ
        g["vac"] += n["u"].vac
        for c in n["kids"]:
            walk(c, depth + 1, n["u"])

    for n in tree:
        walk(n, 0, None)
    for g in groups.values():
        base = min(r["depth"] for r in g["rows"])
        for r in g["rows"]:
            r["pad"] = str(8 + 22 * (r["depth"] - base))
            r["sub"] = r["depth"] > base
    return render(request, "core/structure.html", {"tree": tree, "groups": [groups[k] for k in order], "mode": mode, "total": sum(x.units for x in units), "vacant": sum(x.vac for x in units), "occ": sum(x.occ for x in units), "n_pos": len(units)})


def _named(model, company, name):
    obj = model.objects.filter(company=company, name__iexact=name).first()
    return obj or model.objects.create(company=company, name=name)


@login_required
@transaction.atomic
def unit_add(request):
    u = request.user
    scope.require_hr(u)
    company = scope.company_of(u)
    initial = {}
    par = scope.units_for(u).filter(pk=request.GET.get("parent") or 0).first() if (request.GET.get("parent") or "").isdigit() else None
    if par:
        initial = {"reports_to": par.position.name, "branch": par.branch.name, "department": par.department.name}
    form = UnitForm(request.POST or None, initial=initial, company=company)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        pos, br, dep = _named(Position, company, d["position"]), _named(Branch, company, d["branch"]), _named(Department, company, d["department"])
        if StaffUnit.objects.filter(company=company, branch=br, department=dep, position=pos).exists():
            form.add_error("position", _("Такая должность в этом филиале и подразделении уже есть. Откройте её и измените число единиц."))
        else:
            boss = _named(Position, company, d["reports_to"]) if d["reports_to"] else None
            unit = StaffUnit.objects.create(company=company, branch=br, department=dep, position=pos, units=d["units"], reports_to=boss, salary=d["salary"])
            AuditLog.objects.create(company=company, user=u, action="staff", target=str(unit), details=_("Добавлена должность, единиц: %(n)s") % {"n": unit.units})
            messages.success(request, _("Должность добавлена"))
            return redirect("structure")
    return render(request, "core/form.html", {"form": form, "title": _("Новая должность в структуре"), "sub": _("Подчиняется: %(p)s") % {"p": par.position} if par else "", "ok": _("Записать и закрыть"), "back_url": reverse("structure")})


@login_required
@transaction.atomic
def unit_edit(request, pk):
    u = request.user
    scope.require_hr(u)
    unit = get_object_or_404(scope.units_for(u), pk=pk)
    company = unit.company
    form = UnitForm(request.POST or None, company=company, edit=True, own=unit.position.name, initial={"position": unit.position.name, "branch": unit.branch.name, "department": unit.department.name, "units": unit.units, "salary": unit.salary, "reports_to": unit.reports_to.name if unit.reports_to else ""})
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        # Изменение названия = переименование: проверяем, что такого названия ещё нет
        renames = []
        for k, obj in (("position", unit.position), ("branch", unit.branch), ("department", unit.department)):
            if d[k] != obj.name:
                if type(obj).objects.filter(company=company, name__iexact=d[k]).exclude(pk=obj.pk).exists():
                    form.add_error(k, _("Такое название уже есть. Выберите другое."))
                else:
                    renames.append((obj, d[k]))
        if form.errors:
            pass
        elif d["units"] < unit.occupied:
            form.add_error("units", _("Занято %(n)s. Сначала переведите или увольте сотрудников, затем уменьшайте число единиц.") % {"n": unit.occupied})
        else:
            for obj, name in renames:
                AuditLog.objects.create(company=company, user=u, action="staff", target=obj.name, details=_("Переименовано: %(n)s") % {"n": name})
                obj.name = name
                obj.save(update_fields=["name"])
            unit.units, unit.salary = d["units"], d["salary"]
            unit.reports_to = _named(Position, company, d["reports_to"]) if d["reports_to"] else None
            unit.save()
            AuditLog.objects.create(company=company, user=u, action="staff", target=str(unit), details=_("Изменено: единиц %(n)s") % {"n": unit.units})
            messages.success(request, _("Записано"))
            return redirect("structure")
    return render(request, "core/form.html", {"form": form, "title": _("Должность в структуре"), "sub": str(unit), "ok": _("Записать и закрыть"), "back_url": reverse("structure"), "delete_url": reverse("unit_delete", args=[unit.pk])})


@login_required
def unit_delete(request, pk):
    from django.db.models import ProtectedError
    u = request.user
    scope.require_hr(u)
    unit = get_object_or_404(scope.units_for(u), pk=pk)
    if request.method == "POST":
        name = str(unit)
        try:
            with transaction.atomic():
                unit.delete()
        except ProtectedError:
            messages.error(request, _("Удалить нельзя: по этой должности есть сотрудники или кадровые документы. История должна сохраняться."))
            return redirect("unit_edit", pk=pk)
        AuditLog.objects.create(company=u.company, user=u, action="staff", target=name, details=_("Должность удалена из структуры"))
        messages.success(request, _("Должность удалена из структуры"))
        return redirect("structure")
    return render(request, "core/confirm.html", {"title": _("Удалить должность из структуры?"), "text": str(unit), "note": _("Удалить можно только должность, по которой не было ни сотрудников, ни документов."), "back_url": reverse("unit_edit", args=[unit.pk])})


@login_required
@transaction.atomic
def setup(request):
    """Мастер настройки: три вопроса, и готова структура со штатным расписанием."""
    from . import setup_plans as sp
    u = request.user
    scope.require_hr(u)
    company = scope.company_of(u)
    locked = Employee.objects.filter(company=company).exists()
    has = StaffUnit.objects.filter(company=company).exists()
    form = SetupForm(request.POST or None, initial={"company": company.name})
    if request.method == "POST" and not locked and form.is_valid():
        d = form.cleaned_data
        StaffUnit.objects.filter(company=company).delete()
        for m in (Position, Department, Branch):
            m.objects.filter(company=company).delete()
        company.name = d["company"]
        company.save(update_fields=["name"])
        n = 0
        # Названия создаются на языке, который сейчас выбран у пользователя
        for bname, rows in [(_(sp.OFFICE), sp.head_office(d["kind"], d["warehouse"]))] + [(b, sp.branch(d["kind"], d["per_branch"])) for b in d["branches"]]:
            br = _named(Branch, company, bname)
            for dep, pos, units, boss in rows:
                StaffUnit.objects.create(company=company, branch=br, department=_named(Department, company, _(dep)), position=_named(Position, company, _(pos)), units=units, reports_to=_named(Position, company, _(boss)) if boss else None)
                n += units
        AuditLog.objects.create(company=company, user=u, action="setup", target=company.name, details=_("Создана структура: штатных единиц %(n)s") % {"n": n})
        messages.success(request, _("Структура готова: штатных единиц %(n)s. Проверьте схему и поправьте под себя.") % {"n": n})
        return redirect("structure")
    return render(request, "core/setup.html", {"form": form, "locked": locked, "has": has})


def _docs_with_counts(user):
    from django.db.models import Count
    return scope.documents_for(user).annotate(n_files=Count("attachments")).order_by("-date", "-id")


def _typed_period(G, month_default=False):
    """Период, набранный руками: from/to в виде 01.12.2026. Возвращает (начало, конец, ошибка ввода)."""
    import calendar
    import datetime
    from django.utils import timezone

    def day(text):
        text = (text or "").strip()
        for fmt in ("%d.%m.%Y", "%d.%m.%y", "%Y-%m-%d"):
            try:
                return datetime.datetime.strptime(text, fmt).date()
            except ValueError:
                pass
        return None

    raw_from, raw_to = G.get("from", ""), G.get("to", "")
    start, end = day(raw_from), day(raw_to)
    bad = bool((raw_from.strip() and not start) or (raw_to.strip() and not end))
    if start and not end:
        end = start.replace(day=calendar.monthrange(start.year, start.month)[1])
    elif end and not start:
        start = end.replace(day=1)
    elif not start and month_default:
        today = timezone.localdate()
        start, end = today.replace(day=1), today.replace(day=calendar.monthrange(today.year, today.month)[1])
    if start and start > end:
        start, end = end, start
    return start, end, bad


@login_required
def documents(request):
    import calendar
    import datetime
    from django.utils import timezone
    u = request.user
    G = request.GET
    K = HRDocument.Kind
    kind, files, q = G.get("kind", ""), G.get("files", ""), G.get("q", "").strip()
    if kind not in K.values:
        kind = ""
    if files not in ("0", "1"):
        files = ""
    start, end, bad = _typed_period(G)
    today = timezone.localdate()
    month = (today.replace(day=1), today.replace(day=calendar.monthrange(today.year, today.month)[1]))
    qs = _docs_with_counts(u).select_related("from_unit__position", "from_unit__branch")
    if start:
        qs = qs.filter(date__range=(start, end))
    if q:
        qs = qs.filter(Q(employee__last_name__icontains=q) | Q(employee__first_name__icontains=q) | Q(number__icontains=q)
                       | Q(to_unit__position__name__icontains=q) | Q(to_unit__branch__name__icontains=q) | Q(from_unit__position__name__icontains=q) | Q(from_unit__branch__name__icontains=q))
    # Отбор по филиалу и должности: учитываем и прежнее место (ротация, увольнение), и новое
    branch, pos = G.get("branch", ""), G.get("pos", "")
    branch, pos = (branch if branch.isdigit() else ""), (pos if pos.isdigit() else "")
    if branch:
        qs = qs.filter(Q(to_unit__branch_id=branch) | Q(from_unit__branch_id=branch))
    if pos:
        qs = qs.filter(Q(to_unit__position_id=pos) | Q(from_unit__position_id=pos))
    if files == "1":
        qs = qs.filter(n_files__gt=0)
    elif files == "0":
        qs = qs.filter(n_files=0)
    per_kind = {}
    for k in qs.values_list("kind", flat=True):
        per_kind[k] = per_kind.get(k, 0) + 1
    total = sum(per_kind.values())
    if kind:
        qs = qs.filter(kind=kind)
    base = G.copy()
    for k in ("from", "to"):
        base.pop(k, None)
    if start:
        base["from"], base["to"] = f"{start:%d.%m.%Y}", f"{end:%d.%m.%Y}"

    def link(**change):
        p = base.copy()
        for k, v in change.items():
            p.pop(k, None)
            if v:
                p[k] = v
        return "?" + p.urlencode() if p else "?"

    span = f"{start:%d.%m.%Y} – {end:%d.%m.%Y}" if start else _("за всё время")
    tiles = [{"label": _("Все документы"), "n": total, "url": link(kind=""), "on": not kind, "hint": span, "tone": ""},
             {"label": _("Приём на работу"), "n": per_kind.get(K.HIRE, 0), "url": link(kind=K.HIRE), "on": kind == K.HIRE, "hint": span, "tone": "hire"},
             {"label": _("Ротация"), "n": per_kind.get(K.TRANSFER, 0), "url": link(kind=K.TRANSFER), "on": kind == K.TRANSFER, "hint": span, "tone": "transfer"},
             {"label": _("Увольнение"), "n": per_kind.get(K.DISMISSAL, 0), "url": link(kind=K.DISMISSAL), "on": kind == K.DISMISSAL, "hint": span, "tone": "dismissal"}]
    shown = kind and per_kind.get(kind, 0) or (0 if kind else total)
    rows = list(qs[:300])
    names = {K.HIRE: _("Приём на работу"), K.TRANSFER: _("Ротация"), K.DISMISSAL: _("Увольнение")}
    for d in rows:
        d.kind_name = names.get(d.kind, d.get_kind_display())
        d.initials = ((d.employee.last_name[:1] + d.employee.first_name[:1]) or "?").upper()
        d.tone = (d.employee_id or 0) % 5
        cur = d.to_unit if d.kind in (K.HIRE, K.TRANSFER) else d.from_unit
        was = d.from_unit if d.kind == K.TRANSFER else None
        d.pos, d.br = (cur.position.name, cur.branch.name) if cur else ("", "")
        # при ротации показываем прежнее значение только там, где оно действительно изменилось
        d.pos_was = was.position.name if was and was.position_id != cur.position_id else ""
        d.br_was = was.branch.name if was and was.branch_id != cur.branch_id else ""
    is_month = bool(start) and (start, end) == month
    nav = {"from": f"{start:%d.%m.%Y}" if start else "", "to": f"{end:%d.%m.%Y}" if start else "", "bad": bad, "all": not start, "is_now": is_month,
           "now_url": link(**{"from": f"{month[0]:%d.%m.%Y}", "to": f"{month[1]:%d.%m.%Y}"}), "all_url": link(**{"from": "", "to": ""})}
    return render(request, "core/documents.html", {"rows": rows, "kind": kind, "files": files, "q": q, "tiles": tiles, "nav": nav, "shown": shown, "more": shown > len(rows),
                                                   "filtered": bool(kind or files or q or start or branch or pos), "branch": branch, "pos": pos,
                                                   "branches": Branch.objects.filter(company=scope.company_of(u)).order_by("name"),
                                                   "positions": Position.objects.filter(company=scope.company_of(u), units__isnull=False).distinct().order_by("name"),
                                                   "file_chips": [{"label": _("Любые"), "url": link(files=""), "on": not files}, {"label": _("Есть подписанный файл"), "url": link(files="1"), "on": files == "1"},
                                                                  {"label": _("Нет подписанного файла"), "url": link(files="0"), "on": files == "0"}]})


def _attachments_for(user):
    """Файлы видны только через документ или сотрудника, доступного пользователю."""
    company = scope.company_of(user)
    qs = Attachment.objects.filter(company=company).select_related("document", "employee", "position", "uploaded_by").defer("data")
    if user.sees_whole_company:
        return qs
    emps = scope.employees_for(user)
    return qs.filter(Q(document__employee__in=emps) | Q(employee__in=emps)).exclude(hr_only=True)


@login_required
def document(request, pk):
    u = request.user
    d = get_object_or_404(scope.documents_for(u), pk=pk)
    form = UploadForm()
    if request.method == "POST":
        scope.require_hr(u)
        form = UploadForm(request.POST, request.FILES)
        if form.is_valid():
            f = form.cleaned_data["file"]
            a = Attachment.objects.create(company=d.company, document=d, employee=d.employee, title=form.cleaned_data["title"] or f.name, filename=f.name[:200],
                                          content_type=f.safe_type, size=f.size, data=f.read(), uploaded_by=u)
            AuditLog.objects.create(company=d.company, user=u, action="upload", target=str(d), details=a.title)
            messages.success(request, _("Файл приложен"))
            return redirect("document", pk=d.pk)
    return render(request, "core/document.html", {"d": d, "files": _attachments_for(u).filter(document=d), "form": form})


def _order_name(doc):
    return f"{_('Приказ')} {doc.number} {doc.employee.last_name}.docx"


def _order_titles():
    return {"hire": _("Приказ о приёме на работу"), "transfer": _("Приказ о переводе (ротация)"), "dismissal": _("Приказ об увольнении")}


def _save_order(doc, user):
    """Приказ готовится сам при проведении документа и кладётся в его вложения."""
    try:
        data = docfill.order_docx(doc)
    except Exception:
        import logging
        logging.getLogger(__name__).exception("order failed for %s", doc.pk)
        return None
    return Attachment.objects.create(company=doc.company, document=doc, employee=doc.employee, title=f"{_order_titles()[doc.kind]} № {doc.number}", filename=_order_name(doc)[:200],
                                     content_type=Attachment.TYPES["docx"], size=len(data), data=data, uploaded_by=user, hr_only=True)


@login_required
def rotation(request):
    """Ротация: выбрать сотрудника и перейти к переводу; ниже журнал проведённых ротаций."""
    u = request.user
    scope.require_hr(u)
    emps = scope.employees_for(u).filter(status=Employee.Status.ACTIVE).exclude(unit=None).select_related("unit__position", "unit__branch").order_by("last_name", "first_name")
    pk = request.GET.get("employee", "")
    if pk.isdigit() and emps.filter(pk=pk).exists():
        return redirect("move", pk=int(pk))
    rows = _docs_with_counts(u).filter(kind=HRDocument.Kind.TRANSFER).select_related("from_unit__position", "from_unit__branch")[:100]
    return render(request, "core/rotation.html", {"emps": emps, "rows": rows})


@login_required
def dismiss_pick(request):
    """Увольнение из журнала документов: сначала выбрать сотрудника."""
    u = request.user
    scope.require_hr(u)
    emps = scope.employees_for(u).filter(status=Employee.Status.ACTIVE).select_related("unit__position", "unit__branch").order_by("last_name", "first_name")
    pk = request.GET.get("employee", "")
    if pk.isdigit() and emps.filter(pk=pk).exists():
        return redirect("dismiss", pk=int(pk))
    return render(request, "core/pick.html", {"emps": emps, "title": _("Увольнение"), "sub": _("Выберите сотрудника, затем заполните документ."), "label": _("Кого увольняем")})


@login_required
def document_order(request, pk):
    """Свежий приказ из текущих данных и реквизитов (на случай, если реквизиты изменили после проведения)."""
    if not request.user.sees_whole_company:
        raise Http404
    d = get_object_or_404(scope.documents_for(request.user), pk=pk)
    return _serve(docfill.order_docx(d), Attachment.TYPES["docx"], _order_name(d), inline=False)


@login_required
@transaction.atomic
def doc_settings(request):
    from .forms import DocSettingsForm
    u = request.user
    scope.require_hr(u)
    company = scope.company_of(u)
    branches = Branch.objects.filter(company=company).order_by("name")
    titles = _order_titles()
    reset = request.POST.get("reset", "")
    if request.method == "POST" and reset in docfill.ORDERS:
        Template.objects.filter(company=company, code=docfill.ORDERS[reset]["code"]).delete()
        messages.success(request, _("Возвращён встроенный шаблон"))
        return redirect("doc_settings")
    form = DocSettingsForm(request.POST or None, request.FILES or None, branches=branches, initial={"signer_name": company.signer_name})
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        company.signer_name = d["signer_name"].strip()
        company.save(update_fields=["signer_name"])
        for b in form.branches:
            v = d[f"employer_{b.pk}"].strip()
            if v != b.employer:
                b.employer = v
                b.save(update_fields=["employer"])
        for k, o in docfill.ORDERS.items():
            f = d.get(f"template_{k}")
            if f:
                Template.objects.filter(company=company, code=o["code"]).delete()
                Template.objects.create(company=company, code=o["code"], title=titles[k], category=Template.Category.ORDER, filename=f.name[:200],
                                        content_type=Attachment.TYPES["docx"], size=f.size, data=f.read(), uploaded_by=u)
        AuditLog.objects.create(company=company, user=u, action="settings", target=_("Настройка приказов"), details=_("Изменены реквизиты для приказов"))
        messages.success(request, _("Записано"))
        return redirect("doc_settings")
    hints = {"hire": _("готовится при приёме на работу"), "transfer": _("готовится при ротации"), "dismissal": _("готовится при увольнении")}
    orders = [{"kind": k, "title": titles[k], "hint": hints[k], "own": docfill.order_template(company, k)[1], "field": form[f"template_{k}"], "fields": o["fields"]} for k, o in docfill.ORDERS.items()]
    return render(request, "core/doc_settings.html", {"form": form, "orders": orders, "employers": [(b, form[f"employer_{b.pk}"]) for b in form.branches]})


@login_required
def doc_settings_template(request, kind):
    scope.require_hr(request.user)
    if kind not in docfill.ORDERS:
        raise Http404
    return _serve(docfill.order_template(scope.company_of(request.user), kind)[0], Attachment.TYPES["docx"], docfill.ORDERS[kind]["file"], inline=False)


@login_required
def document_print(request, pk, kind):
    d = get_object_or_404(scope.documents_for(request.user), pk=pk)
    if kind not in ("order", "application"):
        raise Http404
    return render(request, "core/print.html", {"d": d, "kind": kind, "e": d.employee})


@login_required
def file_download(request, pk):
    u = request.user
    a = get_object_or_404(_attachments_for(u), pk=pk)
    data = Attachment.objects.only("data").get(pk=a.pk).data
    AuditLog.objects.create(company=a.company, user=u, action="open", target=a.title)
    return _serve(data, a.content_type, a.filename)


def _serve(data, content_type, filename, inline=None):
    from urllib.parse import quote
    r = HttpResponse(bytes(data), content_type=content_type)
    if inline is None:
        inline = content_type in ("application/pdf", "image/jpeg", "image/png")
    r["Content-Disposition"] = f"{'inline' if inline else 'attachment'}; filename*=UTF-8\'\'{quote(filename)}"
    r["X-Content-Type-Options"] = "nosniff"
    r["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data:"
    return r


def _templates_for(user):
    return Template.objects.filter(company=scope.company_of(user)).defer("data")


@login_required
def workplace(request):
    u = request.user
    return render(request, "core/workplace.html", {"docs": _docs_with_counts(u)[:12], "files": _attachments_for(u)[:6], "tpls": _templates_for(u)[:8]})


@login_required
def assistant(request):
    u = request.user
    scope.company_of(u)
    question, reply, error = "", "", ""
    if request.method == "POST":
        question = request.POST.get("q", "").strip()
        if not ai.enabled():
            error = _("AI-помощник ещё не подключён: в настройках сервера не задан ключ доступа.")
        elif question:
            try:
                reply = ai.answer(u, question)
                AuditLog.objects.create(company=u.company, user=u, action="ai", target=_("Вопрос AI-помощнику"), details=question[:200])
            except Exception:
                error = _("AI-помощник сейчас не отвечает. Попробуйте ещё раз через минуту.")
    return render(request, "core/assistant.html", {"question": question, "reply": reply, "error": error, "ai_on": ai.enabled()})


@login_required
def tpls(request):
    qs = _templates_for(request.user)
    q, cat = request.GET.get("q", "").strip(), request.GET.get("cat", "")
    if q:
        qs = qs.filter(title__icontains=q)
    if cat in Template.Category.values:
        qs = qs.filter(category=cat)
    return render(request, "core/tpls.html", {"rows": qs[:300], "q": q, "cat": cat, "cats": Template.Category.choices})


@login_required
def tpl_upload(request):
    u = request.user
    scope.require_hr(u)
    form = TemplateUploadForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        f, d = form.cleaned_data["file"], form.cleaned_data
        t = Template.objects.create(company=scope.company_of(u), title=d["title"], category=d["category"], filename=f.name[:200], content_type=f.safe_type, size=f.size, data=f.read(), uploaded_by=u)
        AuditLog.objects.create(company=t.company, user=u, action="template", target=t.title, details=_("Загружен файл шаблона"))
        messages.success(request, _("Шаблон загружен"))
        return redirect("tpls")
    return render(request, "core/form.html", {"form": form, "title": _("Шаблон: загрузка файла"), "sub": _("PDF и картинки печатаются как есть. В файле DOCX поля в фигурных скобках заполняются данными сотрудника."),
                                              "ok": _("Загрузить"), "back_url": reverse("tpls"), "multipart": True, "fields": docfill.FIELDS})


@login_required
def tpl_text(request, pk=None):
    u = request.user
    scope.require_hr(u)
    t = get_object_or_404(_templates_for(u), pk=pk, filename="") if pk else None
    form = TemplateTextForm(request.POST or None, initial={"title": t.title, "category": t.category, "body": t.body} if t else None)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        if t:
            t.title, t.category, t.body = d["title"], d["category"], d["body"]
            t.save(update_fields=["title", "category", "body", "updated_at"])
        else:
            t = Template.objects.create(company=scope.company_of(u), title=d["title"], category=d["category"], body=d["body"], uploaded_by=u)
        AuditLog.objects.create(company=t.company, user=u, action="template", target=t.title, details=_("Текст шаблона сохранён"))
        messages.success(request, _("Шаблон сохранён"))
        return redirect("tpls")
    return render(request, "core/form.html", {"form": form, "title": _("Шаблон: текст") if t else _("Шаблон: создание"), "sub": _("Строка «# » в начале: заголовок по центру. Строка «> » в начале: блок справа (шапка заявления)."),
                                              "ok": _("Записать и закрыть"), "back_url": reverse("tpls"), "fields": docfill.FIELDS})


@login_required
def tpl_file(request, pk):
    u = request.user
    t = get_object_or_404(_templates_for(u).exclude(filename=""), pk=pk)
    return _serve(Template.objects.only("data").get(pk=t.pk).data, t.content_type, t.filename)


@login_required
def tpl_fill(request, pk):
    """Создать документ из шаблона: подставить данные сотрудника и открыть для печати."""
    u = request.user
    t = get_object_or_404(_templates_for(u), pk=pk)
    if not t.fillable:
        return redirect("tpl_file", pk=t.pk)
    emps = scope.employees_for(u).exclude(status=Employee.Status.DISMISSED).order_by("last_name", "first_name")
    form = FillForm(request.POST if request.method == "POST" else None, employees=emps)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        e = d["employee"]
        vals = docfill.values_for(t.company, e, d["date"], d["number"])
        AuditLog.objects.create(company=t.company, user=u, action="create_doc", target=t.title, details=e.full_name if e else "")
        if t.is_file:
            try:
                out = docfill.fill_docx(bytes(Template.objects.only("data").get(pk=t.pk).data), vals)
            except Exception:
                form.add_error(None, _("Не удалось заполнить файл. Проверьте, что это обычный документ Word (DOCX)."))
            else:
                name = t.filename.rsplit(".", 1)[0] + (f" {e.last_name}" if e else "") + ".docx"
                return _serve(out, t.content_type, name, inline=False)
        else:
            return render(request, "core/tpl_print.html", {"t": t, "blocks": docfill.text_blocks(docfill.fill_text(t.body, vals))})
    return render(request, "core/form.html", {"form": form, "title": _("Создать документ из шаблона"), "sub": t.title, "ok": _("Скачать заполненный DOCX") if t.is_file else _("Создать и открыть для печати"),
                                              "back_url": reverse("tpls"), "newtab": not t.is_file})


@login_required
def tpl_delete(request, pk):
    u = request.user
    scope.require_hr(u)
    t = get_object_or_404(_templates_for(u), pk=pk)
    if request.method == "POST":
        AuditLog.objects.create(company=t.company, user=u, action="template", target=t.title, details=_("Шаблон удалён"))
        t.delete()
        messages.success(request, _("Шаблон удалён"))
        return redirect("tpls")
    return render(request, "core/confirm.html", {"title": _("Удалить шаблон?"), "text": t.title, "note": _("Шаблон удаляется безвозвратно. Уже распечатанные документы и файлы архива не затрагиваются."), "back_url": reverse("tpls")})


@login_required
def archive(request):
    qs = _attachments_for(request.user)
    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(Q(title__icontains=q) | Q(employee__last_name__icontains=q) | Q(document__number__icontains=q))
    return render(request, "core/archive.html", {"rows": qs[:300], "q": q})


def _initial_load_only(company):
    """Компания ещё в состоянии первичной загрузки: у каждого сотрудника только приём, файлов и других документов нет."""
    emps = Employee.objects.filter(company=company)
    if not emps.exists():
        return True
    docs = HRDocument.objects.filter(company=company)
    return (not docs.exclude(kind=HRDocument.Kind.HIRE).exists() and docs.count() == emps.count()
            and not Attachment.objects.filter(company=company).exists() and not emps.filter(status=Employee.Status.DISMISSED).exists())


def _wipe_initial_load(company):
    HRDocument.objects.filter(company=company).delete()
    Employee.objects.filter(company=company).delete()
    StaffUnit.objects.filter(company=company).delete()
    for m in (Position, Department, Branch):
        m.objects.filter(company=company).delete()


def healthz(request):
    """Проверка живости для внешнего наблюдения: приложение отвечает и база доступна."""
    from django.db import connection
    try:
        with connection.cursor() as c:
            c.execute("SELECT 1")
    except Exception:
        return HttpResponse("db", status=503, content_type="text/plain")
    return HttpResponse("ok", content_type="text/plain")


@login_required
def import_backup(request):
    """Полная копия структуры и сотрудников: тот же файл, который принимает «Загрузка из Excel»."""
    from django.utils import timezone
    from . import importer
    u = request.user
    scope.require_hr(u)
    company = scope.company_of(u)
    AuditLog.objects.create(company=company, user=u, action="export", target="Excel", details=_("Скачана копия структуры и сотрудников"))
    return _serve(importer.export_bytes(company), Attachment.TYPES["xlsx"], f"HR Markaz {company.name} {timezone.localdate():%d.%m.%Y}.xlsx", inline=False)


@login_required
def import_template(request):
    from . import importer
    scope.require_hr(request.user)
    return _serve(importer.template_bytes(), Attachment.TYPES["xlsx"], "hr-import.xlsx", inline=False)


@login_required
def data_import(request):
    from . import importer
    u = request.user
    scope.require_hr(u)
    company = scope.company_of(u)
    errors = []
    if request.method == "POST":
        f = request.FILES.get("file")
        if not f or not f.name.lower().endswith(".xlsx"):
            errors = [_("Выберите файл Excel (XLSX).")]
        elif f.size > importer.MAX_SIZE:
            errors = [_("Файл больше 3 МБ. Разделите его на части.")]
        else:
            replace = bool(request.POST.get("replace"))
            if replace and not _initial_load_only(company):
                errors = [_("Заменить нельзя: по сотрудникам уже есть другие документы или файлы. Снимите галочку, и файл добавится к текущей структуре.")]
                return render(request, "core/import.html", {"errors": errors})
            name = " ".join(request.POST.get("company", "").split())[:200]
            try:
                with transaction.atomic():
                    if replace:
                        _wipe_initial_load(company)
                    struct, emps, errors = importer.parse(f.read(), company)
                    if errors:
                        transaction.set_rollback(True)
            except ValidationError as e:
                errors = ["; ".join(e.messages)]
            if not errors:
                try:
                    with transaction.atomic():
                        if replace:
                            _wipe_initial_load(company)
                        if name:
                            company.name = name
                            company.save(update_fields=["name"])
                        made, changed, hired = importer.apply(company, u, struct, emps)
                except ValidationError as e:
                    errors = ["; ".join(e.messages)]
                else:
                    messages.success(request, _("Загружено. Новых должностей: %(a)s, изменено: %(b)s, принято сотрудников: %(c)s.") % {"a": made, "b": changed, "c": hired})
                    return redirect("structure")
    return render(request, "core/import.html", {"errors": errors})


def _candidates(user):
    scope.require_hr(user)
    return Candidate.objects.filter(company=scope.company_of(user)).select_related("position", "branch")


def _cand_filters(request, qs):
    from django.utils import timezone
    g = request.GET
    q, pos, br, gender = g.get("q", "").strip(), g.get("position", ""), g.get("branch", ""), g.get("gender", "")
    if q:
        qs = qs.filter(Q(full_name__icontains=q) | Q(phone__icontains=q))
    if pos.isdigit():
        qs = qs.filter(position_id=pos)
    if br.isdigit():
        qs = qs.filter(branch_id=br)
    if gender in ("f", "m"):
        qs = qs.filter(gender=gender)
    if g.get("overdue"):
        qs = qs.filter(next_contact__lt=timezone.now(), stage__in=Candidate.ACTIVE)
    company = scope.company_of(request.user)
    ctx = {"q": q, "position": pos, "branch": br, "gender": gender, "overdue": bool(g.get("overdue")),
           "positions": Position.objects.filter(company=company, candidates__isnull=False).distinct().order_by("name"),
           "branches": Branch.objects.filter(company=company).order_by("name")}
    return qs, ctx


@login_required
def recruiting(request):
    """Рабочий стол рекрутера: воронка по этапам, кто ждёт ответа, незакрытые вакансии."""
    from django.utils import timezone
    u = request.user
    qs, ctx = _cand_filters(request, _candidates(u))
    today = timezone.localdate()
    cols = []
    for key, label in Candidate.Stage.choices:
        if key == "rejected":
            continue
        col = qs.filter(stage=key)
        cols.append({"key": key, "label": label, "n": col.count(), "rows": list(col[:25])})
    base = _candidates(u)
    vac = sorted([x for x in scope.units_for(u) if x.vacant], key=lambda x: (-x.vacant, x.position.name))
    ctx.update({"cols": cols, "in_work": base.filter(stage__in=Candidate.ACTIVE).count(), "new_today": base.filter(created_at__date=today).count(),
                "interviews": base.filter(stage="interview").count(), "hired_m": base.filter(stage="hired", updated_at__date__gte=today.replace(day=1)).count(),
                "waiting": base.filter(next_contact__lt=timezone.now(), stage__in=Candidate.ACTIVE).count(), "vacancies": vac[:8], "vac_total": sum(x.vacant for x in vac)})
    return render(request, "core/recruiting.html", ctx)


@login_required
def candidates(request):
    qs, ctx = _cand_filters(request, _candidates(request.user))
    stage = request.GET.get("stage", "")
    if stage in Candidate.Stage.values:
        qs = qs.filter(stage=stage)
    ctx.update({"rows": qs[:300], "total": qs.count(), "stage": stage, "stages": Candidate.Stage.choices})
    return render(request, "core/candidates.html", ctx)


def _cand_save(c, d):
    for k in ("full_name", "phone", "gender", "age", "position", "branch", "source"):
        setattr(c, k, d.get(k) if d.get(k) is not None else ("" if k in ("phone", "gender", "source") else None))
    if "note" in d:
        c.note, c.next_contact = d["note"], d["next_contact"]


@login_required
def candidate_edit(request, pk=None):
    u = request.user
    c = get_object_or_404(_candidates(u), pk=pk) if pk else None
    company = scope.company_of(u)
    scope.require_hr(u)
    initial = {k: getattr(c, k) for k in ("full_name", "phone", "gender", "age", "position", "branch", "source", "note", "next_contact")} if c else {"source": _("Добавлен вручную")}
    form = CandidateForm(request.POST or None, company=company, initial=initial)
    if request.method == "POST" and form.is_valid():
        new = c is None
        c = c or Candidate(company=company)
        _cand_save(c, form.cleaned_data)
        c.save()
        CandidateEvent.objects.create(company=company, candidate=c, user=u, text=_("Кандидат добавлен") if new else _("Данные изменены"))
        messages.success(request, _("Записано"))
        return redirect("candidate", pk=c.pk)
    return render(request, "core/form.html", {"form": form, "title": _("Кандидат (создание)") if not c else c.full_name, "ok": _("Записать и закрыть"), "back_url": reverse("candidate", args=[c.pk]) if c else reverse("recruiting")})


@login_required
def candidate(request, pk):
    u = request.user
    c = get_object_or_404(_candidates(u), pk=pk)
    if request.method == "POST":
        stage, text = request.POST.get("stage", ""), " ".join(request.POST.get("comment", "").split())[:480]
        if stage in Candidate.Stage.values and stage != c.stage and stage != "hired":
            old = c.get_stage_display()
            c.stage = stage
            c.save(update_fields=["stage", "updated_at"])
            CandidateEvent.objects.create(company=c.company, candidate=c, user=u, text=f"{old} → {c.get_stage_display()}")
        if text:
            CandidateEvent.objects.create(company=c.company, candidate=c, user=u, text=text)
        return redirect("candidate", pk=c.pk)
    moves = [(k, v) for k, v in Candidate.Stage.choices if k not in (c.stage, "hired")]
    return render(request, "core/candidate.html", {"c": c, "moves": moves, "events": c.events.select_related("user")[:60]})


@login_required
@transaction.atomic
def candidate_accept(request, pk):
    """Приём на работу из карточки кандидата: данные уже подставлены, остаётся выбрать штатную единицу."""
    u = request.user
    c = get_object_or_404(_candidates(u), pk=pk)
    if c.employee_id:
        return redirect("employee", pk=c.employee_id)
    parts = c.full_name.split()
    units = scope.units_for(u)
    pref = units.filter(position=c.position, branch=c.branch).first() if c.position_id and c.branch_id else (units.filter(position=c.position).first() if c.position_id else None)
    form = HireForm(request.POST or None, request.FILES or None, units=units, company=c.company, initial={"last_name": parts[0] if parts else "", "first_name": parts[1] if len(parts) > 1 else "", "middle_name": " ".join(parts[2:]), "phone": c.phone or "+998 ", "unit": pref})
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        sid = transaction.savepoint()
        no = f"Т-{Employee.objects.filter(company=c.company).count() + 1:04d}"
        e = Employee.objects.create(company=c.company, personnel_no=no, last_name=d["last_name"], first_name=d["first_name"], middle_name=d["middle_name"], phone=d["phone"], address=d["address"],
                                    photo=d["photo"].read() if d["photo"] else None, photo_type=d["photo"].photo_type if d["photo"] else "", status=Employee.Status.DISMISSED)
        doc = HRDocument(company=c.company, number=HRDocument.next_number(c.company), kind=HRDocument.Kind.HIRE, date=d["date"], employee=e, to_unit=d["unit"], probation_days=3 if d["probation"] == "3d" else 0, salary=d["salary"], salary_cur=d["salary_cur"] if d["salary"] is not None else "UZS", author=u)
        err = _post(request, doc)
        if not err:
            _save_order(doc, u)
            c.employee, c.stage = e, Candidate.Stage.HIRED
            c.save(update_fields=["employee", "stage", "updated_at"])
            CandidateEvent.objects.create(company=c.company, candidate=c, user=u, text=_("Оформлен приём на работу: %(n)s") % {"n": doc.number})
            return redirect("employee", pk=e.pk)
        transaction.savepoint_rollback(sid)
        form.add_error(None, err)
    return render(request, "core/form.html", {"form": form, "places": _unit_options(units, request.POST.get("unit") or (pref.pk if pref else None)), "title": _("Приём на работу из кандидата"), "sub": c.full_name, "ok": _("Провести и закрыть"), "back_url": reverse("candidate", args=[c.pk]), "multipart": True, "salaries": {str(x.pk): x.salary for x in units if x.salary}})


def apply(request, slug):
    """Открытая анкета кандидата: без входа в систему. Показывает только должности с вакансиями."""
    from .models import Company
    company = get_object_or_404(Company, slug=slug)
    form = CandidateForm(request.POST or None, company=company, public=True)
    open_pos = {x.position_id for x in StaffUnit.objects.filter(company=company).select_related("position") if x.vacant}
    form.fields["position"].queryset = form.fields["position"].queryset.filter(pk__in=open_pos)
    done = False
    if request.method == "POST" and not request.POST.get("website") and form.is_valid():
        c = Candidate(company=company)
        _cand_save(c, form.cleaned_data)
        c.source = c.source or ""
        c.note = ""
        c.save()
        CandidateEvent.objects.create(company=company, candidate=c, user=None, text=_("Анкета с сайта"))
        done = True
    return render(request, "core/apply.html", {"form": form, "company": company, "done": done, "has_vacancies": bool(open_pos)})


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


BIZ_MONTHS = ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"]
BIZ_LOSS = {
    "turnover": ("Текучесть: замена ушедших", "%(n)s чел. × %(one)s сум на одну замену", "Нужны оклады сотрудников"),
    "vacancy": ("Простой вакансий", "%(n)s дн. без сотрудника × %(one)s сум валовой прибыли на место в день", "Нужны выручка и маржа месяца"),
    "unworked": ("Оплаченные, но не отработанные дни", "%(n)s дн. × %(one)s сум (стоимость рабочего места в день)", "Нужны оклады сотрудников"),
    "overtime": ("Переработки и штрафы", "", ""),
}
BIZ_INSIGHT = {
    "early": "%(a)s из %(b)s ушедших проработали меньше 90 дней. Причина чаще в подборе или в первых днях работы: проверьте, кого берём и как вводим в должность.",
    "turnover_up": "Текучесть выросла: %(a)s%% → %(b)s%%. Стоит разобрать причины ухода по каждому случаю.",
    "vacancy": "Штатные места простояли пустыми %(a)s человеко-дней. Каждый такой день — непроданный товар и перегруз остальных.",
    "payroll_up": "Доля расходов на персонал в выручке выросла: %(a)s%% → %(b)s%%. Расходы на людей растут быстрее продаж.",
    "gap": "До штатного расписания не хватает %(a)s чел.",
    "no_revenue": "Выручка месяца не введена: часть потерь и доля расходов на персонал не посчитаны.",
}


def _num(v, top=10 ** 13):
    d = "".join(ch for ch in str(v or "") if ch.isdigit())
    return min(int(d), top) if d else None


@login_required
def boss(request):
    """Панель руководителя: одна страница о том, сколько денег компания теряет из-за кадровых причин и что с этим делать."""
    from django.core.exceptions import PermissionDenied
    from django.utils import timezone
    from decimal import Decimal
    u = request.user
    company = scope.company_of(u)
    if not u.sees_whole_company:
        raise PermissionDenied(_("Раздел доступен руководству и HR."))
    today = timezone.localdate()
    y, m = today.year, today.month
    raw = request.GET.get("m", "")
    if len(raw) == 7 and raw[:4].isdigit() and raw[5:].isdigit() and 1 <= int(raw[5:]) <= 12 and 2000 <= int(raw[:4]) <= 2100:
        y, m = int(raw[:4]), int(raw[5:])
    here = f"{reverse('boss')}?m={y}-{m:02d}"
    if request.method == "POST":
        scope.require_hr(u)
        P = request.POST
        bm, _c = BizMonth.objects.get_or_create(company=company, year=y, month=m)
        bm.revenue = _num(P.get("revenue"))
        mg = _num(P.get("margin_pct"), 100)
        bm.margin_pct = mg if mg else None
        bm.unworked_days = _num(P.get("unworked_days"), 100000) or 0
        bm.overtime_cost = _num(P.get("overtime_cost")) or 0
        plan = []
        for w, when, eff in zip(P.getlist("what"), P.getlist("when"), P.getlist("effect")):
            w = " ".join(w.split())[:200]
            if w:
                plan.append({"what": w, "when": " ".join(when.split())[:60], "effect": _num(eff) or 0})
        bm.plan = plan[:8]
        bm.save()
        st, _c = BizSettings.objects.get_or_create(company=company)
        st.oncost_pct = _num(P.get("oncost_pct"), 300) or 0
        st.work_days = min(max(_num(P.get("work_days"), 31) or 26, 1), 31)
        st.hire_cost = _num(P.get("hire_cost")) or 0
        st.mentor_days = _num(P.get("mentor_days"), 90) or 0
        st.ramp_pct = _num(P.get("ramp_pct"), 100) or 0
        st.offboard_cost = _num(P.get("offboard_cost")) or 0
        st.norm_checks = _num(P.get("norm_checks"), 1000) or 0
        st.norm_sales = _num(P.get("norm_sales")) or 0
        st.norm_avg_check = _num(P.get("norm_avg_check")) or 0
        st.norm_traffic = _num(P.get("norm_traffic"), 1000) or 0
        try:
            st.norm_upt = Decimal((P.get("norm_upt") or "0").replace(",", ".").strip() or "0")
        except (ArithmeticError, ValueError):
            st.norm_upt = 0
        st.save()
        for b in biz.sales_branches(company):
            rev = _num(P.get(f"frev_{b.pk}"))
            bf, _c = BizFilial.objects.get_or_create(company=company, year=y, month=m, branch=b)
            bf.revenue = rev
            bf.profit = _num(P.get(f"fpro_{b.pk}"))
            bf.checks = _num(P.get(f"fchk_{b.pk}"), 10 ** 7)
            bf.save()
        AuditLog.objects.create(company=company, user=u, action="settings", target=_("HR-аналитика"), details=f"{m:02d}.{y}")
        messages.success(request, _("Данные месяца сохранены"))
        return redirect(here)
    r = biz.month_report(company, y, m, today)
    py, pm = biz.shift(y, m, -1)
    ny, nm = biz.shift(y, m, 1)
    prev = biz.month_report(company, py, pm, today)
    for x in r["losses"]:
        title, how, need = BIZ_LOSS[x["key"]]
        x["title"] = _(title)
        x["how"] = _(how) % {"n": x["n"], "one": f"{x['one']:,}".replace(",", " ")} if how and x["one"] is not None and x["n"] else ""
        x["need"] = _(need) if x["sum"] is None else ""
    from django.utils import formats
    loc = lambda v: formats.number_format(v, 1) if isinstance(v, float) else v
    delta = r["total"] - prev["total"] if prev["total"] else None
    tr = biz.trend(company, y, m, 6, today)
    for x in tr:
        x["name"] = _(MONTHS[x["m"] - 1])
        x["short"] = f"{formats.number_format(x['total'] / 1e6, 1)} {_('млн')}" if x["total"] else ""
    rows = list(r["plan"]) + [{"what": "", "when": "", "effect": ""}] * max(0, 4 - len(r["plan"]))
    fr = biz.filial_report(company, y, m, today)
    fvals = {bf.branch_id: bf for bf in BizFilial.objects.filter(company=company, year=y, month=m)}
    sbranches = [{"b": b, "bf": fvals.get(b.pk)} for b in biz.sales_branches(company)]
    return render(request, "core/boss.html", {
        "r": r, "prev": prev, "delta": delta, "delta_abs": abs(delta) if delta else 0, "month_name": _(BIZ_MONTHS[m - 1]), "here": here,
        "prev_url": f"{reverse('boss')}?m={py}-{pm:02d}", "next_url": f"{reverse('boss')}?m={ny}-{nm:02d}" if (ny, nm) <= (today.year, today.month) else "",
        "insights": [_(BIZ_INSIGHT[k]) % {a: loc(b) for a, b in v.items()} for k, v in biz.insights(r, prev)],
        "trend": tr, "loss_text": _("Это %(p)s%% от выручки месяца") % {"p": loc(r["loss_share"])} if r["loss_share"] else "",
        "rows": rows, "can_edit": u.can_edit_hr, "fr": fr, "sbranches": sbranches,
    })


@login_required
def salaries(request):
    """Оклады сотрудников одним списком: у кого оклад отличается от штатного, вписывается здесь."""
    u = request.user
    scope.require_hr(u)
    company = scope.company_of(u)
    emps = list(scope.employees_for(u).exclude(status=Employee.Status.DISMISSED).order_by("unit__branch__name", "unit__department__name", "last_name", "first_name"))
    if request.method == "POST":
        changed = 0
        with transaction.atomic():
            for e in emps:
                raw = request.POST.get(f"s{e.pk}")
                if raw is None:
                    continue
                val = _num(raw, 10 ** 11)
                cur = request.POST.get(f"c{e.pk}", "UZS")
                cur = cur if cur in ("UZS", "USD") else "UZS"
                if val == e.salary and (val is None or cur == e.salary_cur):
                    continue
                old = e.salary_text or "—"
                e.salary, e.salary_cur = val, cur if val is not None else "UZS"
                e.save(update_fields=["salary", "salary_cur"])
                AuditLog.objects.create(company=company, user=u, action="salary", target=e.full_name, details=f"{old} → {e.salary_text or '—'}")
                changed += 1
        messages.success(request, _("Изменено окладов: %(n)s") % {"n": changed})
        return redirect("salaries")
    groups, total, filled = [], 0, 0
    for e in emps:
        b = e.unit.branch.name if e.unit_id else "—"
        if not groups or groups[-1]["name"] != b:
            groups.append({"name": b, "rows": []})
        e.pay = e.salary if e.salary is not None else (e.unit.salary if e.unit_id else None)
        if e.pay and (e.salary is None or e.salary_cur == "UZS"):
            total += e.pay
        filled += 1 if e.pay else 0
        groups[-1]["rows"].append(e)
    return render(request, "core/salaries.html", {"groups": groups, "cnt": len(emps), "filled": filled, "total": total})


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
    return render(request, "core/planned.html", {"title": _(title), "items": [_(x) for x in items]})


def manifest(request):
    return HttpResponse('{"name":"HR Markaz","short_name":"HR Markaz","start_url":"/","display":"standalone","background_color":"#F4FBFB","theme_color":"#0E9AA7","icons":[{"src":"/icon.svg","sizes":"any","type":"image/svg+xml","purpose":"any"}]}', content_type="application/manifest+json")


def icon(request):
    return HttpResponse('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#3FD3DB"/><stop offset="1" stop-color="#0E9AA7"/></linearGradient></defs><rect width="40" height="40" rx="9" fill="url(#g)"/><circle cx="20" cy="15.5" r="4.2" fill="#fff"/><path d="M10.5 27.5c2.200-4.200 5.600-6.200 9.500-6.200s7.300 2 9.500 6.200" fill="none" stroke="#fff" stroke-width="2.6" stroke-linecap="round"/><path d="M8 31.500c3-1.800 6-1.800 9 0s6 1.800 9 0 4.500-1.500 6-.8" fill="none" stroke="#fff" stroke-opacity=".55" stroke-width="1.8" stroke-linecap="round"/></svg>', content_type="image/svg+xml")


def _unit_options(units, keep=None):
    """Места для выбора «филиал → подразделение → должность». Занятые тоже показываем: иначе филиал «пропадает» из списка."""
    busy = {}
    for uid in Employee.objects.filter(unit__in=units).exclude(status=Employee.Status.DISMISSED).values_list("unit_id", flat=True):
        busy[uid] = busy.get(uid, 0) + 1
    out = []
    for x in units:
        free = max(0, x.units - busy.get(x.pk, 0))
        out.append({"id": x.pk, "b": x.branch.name, "d": x.department.name, "p": x.position.name, "free": free, "all": x.units, "pay": x.salary or ""})
    return sorted(out, key=lambda r: (r["b"], r["d"], r["p"]))


@login_required
@transaction.atomic
def hire(request):
    u = request.user
    scope.require_hr(u)
    company = scope.company_of(u)
    form = HireForm(request.POST or None, request.FILES or None, units=scope.units_for(u), company=company)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        sid = transaction.savepoint()
        no = f"Т-{Employee.objects.filter(company=company).count() + 1:04d}"
        e = Employee.objects.create(company=company, personnel_no=no, last_name=d["last_name"], first_name=d["first_name"], middle_name=d["middle_name"], phone=d["phone"], address=d["address"],
                                    photo=d["photo"].read() if d["photo"] else None, photo_type=d["photo"].photo_type if d["photo"] else "", status=Employee.Status.DISMISSED)
        doc = HRDocument(company=company, number=HRDocument.next_number(company), kind=HRDocument.Kind.HIRE, date=d["date"], employee=e, to_unit=d["unit"], probation_days=3 if d["probation"] == "3d" else 0, salary=d["salary"], salary_cur=d["salary_cur"] if d["salary"] is not None else "UZS", author=u)
        err = _post(request, doc)
        if not err:
            _save_order(doc, u)
            return redirect("document", pk=doc.pk)
        transaction.savepoint_rollback(sid)
        form.add_error(None, err)
    return render(request, "core/hire.html", {"form": form, "places": _unit_options(scope.units_for(u), request.POST.get("unit"))})


@login_required
@transaction.atomic
def move(request, pk):
    u = request.user
    scope.require_hr(u)
    e = get_object_or_404(scope.employees_for(u), pk=pk)
    form = MoveForm(request.POST or None, units=scope.units_for(u).exclude(pk=e.unit_id or 0))
    if request.method == "POST" and form.is_valid():
        doc = HRDocument(company=e.company, number=HRDocument.next_number(e.company), kind=HRDocument.Kind.TRANSFER, date=form.cleaned_data["date"], employee=e, to_unit=form.cleaned_data["unit"], reason=form.cleaned_data["reason"], author=u)
        err = _post(request, doc)
        if not err:
            _save_order(doc, u)
            return redirect("document", pk=doc.pk)
        form.add_error(None, err)
    return render(request, "core/form.html", {"form": form, "places": _unit_options(scope.units_for(u).exclude(pk=e.unit_id or 0), request.POST.get("unit")), "title": _("Ротация: перевод сотрудника"), "sub": f"{e.full_name} · {e.unit.position}, {e.unit.branch}" if e.unit_id else e.full_name, "ok": _("Перевести и подготовить приказ"), "back": e.pk})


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
            _save_order(doc, u)
            return redirect("document", pk=doc.pk)
        form.add_error(None, err)
    return render(request, "core/form.html", {"form": form, "title": _("Увольнение"), "sub": f"{e.full_name} · {e.unit.position}, {e.unit.branch}" if e.unit_id else e.full_name, "ok": _("Уволить и подготовить приказ"), "back": e.pk,
                                              "reasons": [_("По собственному желанию"), _("По соглашению сторон"), _("Не прошёл испытательный срок"), _("Истёк срок трудового договора")]})
