"""Загрузка структуры и сотрудников из Excel. Всё или ничего: при любой ошибке в файле ничего не записывается."""
import io
from datetime import date, datetime

from .i18n import t as _

MAX_ROWS = 3000
MAX_SIZE = 3 * 1024 * 1024
STRUCT = ["Филиал", "Подразделение", "Должность", "Штатных единиц", "Кому подчиняется"]
EMPS = ["Фамилия", "Имя", "Отчество", "Телефон", "Дата рождения", "Филиал", "Подразделение", "Должность", "Дата приёма"]
SHEETS = ["Структура", "Сотрудники", "Как заполнять"]
HELP = ["Лист «Структура»: одна строка — одна должность в одном филиале и подразделении.",
        "«Кому подчиняется» — название должности руководителя. У первого руководителя оставьте пустым.",
        "Лист «Сотрудники» можно не заполнять: тогда загрузится только структура.",
        "Филиал, подразделение и должность сотрудника пишите точно так же, как на листе «Структура».",
        "Даты пишите в виде 31.12.2026.",
        "Если в файле есть ошибка, программа покажет номер строки и ничего не запишет."]


def template_bytes(struct_rows=(), emp_rows=()):
    """Образец для загрузки. С переданными строками это полная копия данных: её можно загрузить обратно."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    wb = Workbook()
    for i, (name, cols) in enumerate(((SHEETS[0], STRUCT), (SHEETS[1], EMPS))):
        ws = wb.active if i == 0 else wb.create_sheet()
        ws.title = str(_(name))[:31]
        for c, h in enumerate(cols, 1):
            cell = ws.cell(1, c, str(_(h)))
            cell.font = Font(name="Arial", bold=True)
            cell.fill = PatternFill("solid", fgColor="DDF6F7")
            ws.column_dimensions[cell.column_letter].width = 24
        ws.freeze_panes = "A2"
        for r, row in enumerate(emp_rows if i else struct_rows, 2):
            for c, v in enumerate(row, 1):
                ws.cell(r, c, v).font = Font(name="Arial")
    ws = wb.create_sheet(str(_(SHEETS[2]))[:31])
    ws.column_dimensions["A"].width = 110
    for r, line in enumerate(HELP, 1):
        ws.cell(r, 1, str(_(line))).font = Font(name="Arial")
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _s(v):
    return " ".join(str(v).split()) if v is not None else ""


def export_bytes(company):
    """Копия структуры и работающих сотрудников в том же виде, что и образец загрузки."""
    from .models import Employee, StaffUnit
    d = lambda x: x.strftime("%d.%m.%Y") if x else ""
    units = StaffUnit.objects.filter(company=company).select_related("branch", "department", "position", "reports_to").order_by("branch__name", "department__name", "position__name")
    struct = [(u.branch.name, u.department.name, u.position.name, u.units, u.reports_to.name if u.reports_to else "") for u in units]
    emps = [(e.last_name, e.first_name, e.middle_name, e.phone, d(e.birth_date), e.unit.branch.name, e.unit.department.name, e.unit.position.name, d(e.hired_on))
            for e in Employee.objects.filter(company=company, unit__isnull=False).exclude(status=Employee.Status.DISMISSED)
            .select_related("unit__branch", "unit__department", "unit__position").order_by("last_name", "first_name")]
    return template_bytes(struct, emps)


def staff_bytes(company_name, groups, totals, pay, today):
    """Штатное расписание в Excel: филиал → подразделение → должности, итоги формулами."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    wb = Workbook()
    ws = wb.active
    ws.title = str(_("Штатное расписание"))[:31]
    cols = [_("Должность"), _("Кому подчиняется"), _("Кто работает"), _("Штатных единиц"), _("Занято"), _("Вакантно")] + ([_("Оклад"), _("Фонд в месяц")] if pay else [])
    n = len(cols)
    thin = Side(style="thin", color="CFE6E8")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    f = lambda **k: Font(name="Arial", **k)
    ws.cell(1, 1, f"{company_name}: {_('Штатное расписание')}").font = f(bold=True, size=14)
    ws.cell(2, 1, f"{_('на')} {today.strftime('%d.%m.%Y')}").font = f(color="6B8B90")
    for c, h in enumerate(cols, 1):
        cell = ws.cell(4, c, str(h))
        cell.font, cell.fill, cell.border = f(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="0E9AA7"), box
        cell.alignment = Alignment(horizontal="center" if c > 3 else "left", vertical="center", wrap_text=True)
    for c, w in enumerate([34, 28, 46, 12, 10, 10, 16, 18][:n], 1):
        ws.column_dimensions[ws.cell(4, c).column_letter].width = w
    r, branch_rows = 5, []

    def line(row, values, fill=None, bold=False):
        for c in range(1, n + 1):
            cell = ws.cell(row, c, values[c - 1] if c <= len(values) else None)
            cell.font, cell.border = f(bold=bold), box
            cell.alignment = Alignment(horizontal="right" if c > 3 else "left", vertical="top", wrap_text=c <= 3)
            if fill:
                cell.fill = PatternFill("solid", fgColor=fill)
            if c > 3 and cell.value not in (None, ""):
                cell.number_format = "#,##0"

    def sums(row, rows):
        for c in [4, 5, 6] + ([8] if pay else []):
            L = ws.cell(row, c).column_letter
            ws.cell(row, c).value = "=" + "+".join(f"{L}{x}" for x in rows) if rows else 0
            ws.cell(row, c).number_format = "#,##0"

    for g in groups:
        g_row, dep_rows = r, []
        line(r, [g["name"]], fill="DDF6F7", bold=True)
        r += 1
        for d in g["deps"]:
            d_row, first = r, r + 1
            line(r, ["  " + d["name"]], fill="F0FAFA", bold=True)
            r += 1
            for u in d["rows"]:
                vals = ["    " + str(u.position), str(u.reports_to or ""), u.all_names, u.units, u.occ, u.vac]
                if pay:
                    vals += [u.salary, None]
                line(r, vals)
                if pay:
                    ws.cell(r, 8).value = f"=G{r}*D{r}" if u.salary else None
                    ws.cell(r, 8).number_format = "#,##0"
                r += 1
            sums(d_row, list(range(first, r)))
            dep_rows.append(d_row)
        sums(g_row, dep_rows)
        branch_rows.append(g_row)
    line(r, [str(_("Итого"))], fill="DDF6F7", bold=True)
    sums(r, branch_rows)
    ws.freeze_panes = "A5"
    ws.page_setup.orientation, ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = "landscape", 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _date(v):
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = _s(v)
    if not s:
        return None
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    raise ValueError(s)


def _rows(ws, width):
    for n, row in enumerate(ws.iter_rows(min_row=2, max_col=width, values_only=True), 2):
        vals = list(row) + [None] * (width - len(row))
        if any(_s(v) for v in vals):
            yield n, vals


def parse(data, company):
    """Возвращает (структура, сотрудники, ошибки). Ошибки — список строк для показа пользователю."""
    from openpyxl import load_workbook
    from .models import StaffUnit
    errors, struct, emps = [], [], []
    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:
        return [], [], [_("Файл не открывается. Загрузите файл Excel (XLSX), скачанный по кнопке «Скачать образец».")]
    sheets = wb.worksheets
    low = lambda *a: tuple(x.lower() for x in a)
    existing = {low(u.branch.name, u.department.name, u.position.name): u for u in StaffUnit.objects.filter(company=company).select_related("branch", "department", "position")}
    known_pos = {u.position.name.lower() for u in existing.values()}
    seen = set()
    s1 = str(_(SHEETS[0]))
    for n, (br, dep, pos, units, boss) in _rows(sheets[0], 5):
        if len(struct) >= MAX_ROWS:
            errors.append(_("Слишком много строк. Разделите файл на части."))
            break
        br, dep, pos, boss = _s(br), _s(dep), _s(pos), _s(boss)
        where = f"{s1}, {_('строка')} {n}: "
        if not (br and dep and pos):
            errors.append(where + _("заполните филиал, подразделение и должность."))
            continue
        try:
            units = int(float(units)) if _s(units) else 1
            if not 1 <= units <= 500:
                raise ValueError
        except (TypeError, ValueError):
            errors.append(where + _("число штатных единиц должно быть от 1 до 500."))
            continue
        key = low(br, dep, pos)
        if key in seen:
            errors.append(where + _("такая должность в этом филиале и подразделении уже есть выше."))
            continue
        seen.add(key)
        struct.append({"row": n, "branch": br, "department": dep, "position": pos, "units": units, "boss": boss})
    all_pos = known_pos | {r["position"].lower() for r in struct}
    for r in struct:
        if r["boss"] and r["boss"].lower() not in all_pos:
            errors.append(f"{s1}, {_('строка')} {r['row']}: " + _("руководитель «%(b)s» не найден среди должностей.") % {"b": r["boss"]})
        if r["boss"] and r["boss"].lower() == r["position"].lower():
            errors.append(f"{s1}, {_('строка')} {r['row']}: " + _("Должность не может подчиняться сама себе."))
    capacity = {k: u.vacant for k, u in existing.items()}
    for r in struct:
        k = low(r["branch"], r["department"], r["position"])
        capacity[k] = r["units"] - (existing[k].occupied if k in existing else 0)
    if len(sheets) > 1:
        s2 = str(_(SHEETS[1]))
        for n, (ln, fn, mn, phone, birth, br, dep, pos, hired) in _rows(sheets[1], 9):
            if len(emps) >= MAX_ROWS:
                errors.append(_("Слишком много строк. Разделите файл на части."))
                break
            where = f"{s2}, {_('строка')} {n}: "
            ln, fn, br, dep, pos = _s(ln), _s(fn), _s(br), _s(dep), _s(pos)
            if not (ln and fn):
                errors.append(where + _("заполните фамилию и имя."))
                continue
            k = low(br, dep, pos)
            if k not in capacity:
                errors.append(where + _("должность «%(p)s» в филиале «%(b)s» не найдена в структуре.") % {"p": pos, "b": br})
                continue
            try:
                hired, birth = _date(hired), _date(birth)
            except ValueError as ex:
                errors.append(where + _("дата «%(d)s» не распознана. Пишите в виде 31.12.2026.") % {"d": ex})
                continue
            if not hired:
                errors.append(where + _("укажите дату приёма."))
                continue
            if capacity[k] <= 0:
                errors.append(where + _("на должности «%(p)s» больше нет свободных единиц. Увеличьте число единиц в структуре.") % {"p": pos})
                continue
            capacity[k] -= 1
            emps.append({"row": n, "last_name": ln[:100], "first_name": fn[:100], "middle_name": _s(mn)[:100], "phone": _s(phone)[:30], "birth": birth, "key": k, "hired": hired})
    if not struct and not emps and not errors:
        errors.append(_("В файле нет данных. Заполните лист «Структура»."))
    return struct, emps, errors[:60]


def apply(company, user, struct, emps):
    from .models import AuditLog, Branch, Department, Employee, HRDocument, Position, StaffUnit

    def named(model, name):
        return model.objects.filter(company=company, name__iexact=name).first() or model.objects.create(company=company, name=name)

    made = changed = 0
    for r in struct:
        br, dep, pos = named(Branch, r["branch"]), named(Department, r["department"]), named(Position, r["position"])
        unit, created = StaffUnit.objects.get_or_create(company=company, branch=br, department=dep, position=pos, defaults={"units": r["units"]})
        if created:
            made += 1
        elif unit.units != r["units"]:
            unit.units = r["units"]
            changed += 1
        r["unit"] = unit
    for r in struct:
        boss = named(Position, r["boss"]) if r["boss"] else None
        if r["unit"].reports_to_id != (boss.pk if boss else None) or r["unit"].units != r["units"]:
            r["unit"].reports_to = boss
        r["unit"].save()
    units = {(u.branch.name.lower(), u.department.name.lower(), u.position.name.lower()): u for u in StaffUnit.objects.filter(company=company).select_related("branch", "department", "position")}
    n = Employee.objects.filter(company=company).count()
    for r in emps:
        n += 1
        e = Employee.objects.create(company=company, personnel_no=f"Т-{n:04d}", last_name=r["last_name"], first_name=r["first_name"], middle_name=r["middle_name"],
                                    phone=r["phone"], birth_date=r["birth"], status=Employee.Status.DISMISSED)
        HRDocument(company=company, number=HRDocument.next_number(company), kind=HRDocument.Kind.HIRE, date=r["hired"], employee=e, to_unit=units[r["key"]], author=user).post()
    AuditLog.objects.create(company=company, user=user, action="import", target="Excel", details=f"+{made} / ~{changed} / {len(emps)}")
    return made, changed, len(emps)


def people_bytes(company_name, rows, today, sees_pay=False):
    """Список сотрудников в Excel: то, что сейчас отобрано на экране."""
    import io
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from .i18n import t as _
    wb = Workbook()
    ws = wb.active
    ws.title = str(_("Сотрудники"))[:31]
    ws["A1"] = f"{company_name}. {_('Сотрудники')}, {today:%d.%m.%Y}"
    ws["A1"].font = Font(name="Arial", size=13, bold=True)
    head = ["№", _("Сотрудник"), _("Табельный номер"), _("Телефон"), _("Должность"), _("Подразделение"), _("Филиал"), _("Дата приёма"), _("Стаж"), _("Состояние")]
    thin = Side(style="thin", color="C9DADB")
    for c, h in enumerate(head, 1):
        x = ws.cell(row=3, column=c, value=str(h))
        x.font = Font(name="Arial", bold=True, color="0C3A41")
        x.fill = PatternFill("solid", fgColor="DDF6F7")
        x.alignment = Alignment(vertical="center", wrap_text=True)
        x.border = Border(top=thin, bottom=thin, left=thin, right=thin)
    for i, e in enumerate(rows, 1):
        u = e.unit
        vals = [i, e.full_name, e.personnel_no, e.phone, u.position.name if u else "", u.department.name if u else "", u.branch.name if u else "", e.hired_on, getattr(e, "tenure", ""), str(e.get_status_display())]
        for c, v in enumerate(vals, 1):
            x = ws.cell(row=3 + i, column=c, value=v)
            x.font = Font(name="Arial")
            x.border = Border(top=thin, bottom=thin, left=thin, right=thin)
            if c == 8 and v:
                x.number_format = "DD.MM.YYYY"
    for c, w in enumerate([5, 32, 12, 18, 28, 26, 22, 13, 12, 18], 1):
        ws.column_dimensions[chr(64 + c)].width = w
    ws.freeze_panes = "A4"
    if rows:
        ws.auto_filter.ref = f"A3:J{3 + len(rows)}"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
