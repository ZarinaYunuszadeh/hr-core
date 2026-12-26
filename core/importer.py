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


def template_bytes():
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    wb = Workbook()
    for i, (name, cols) in enumerate(((SHEETS[0], STRUCT), (SHEETS[1], EMPS))):
        ws = wb.active if i == 0 else wb.create_sheet()
        ws.title = str(_(name))[:31]
        for c, h in enumerate(cols, 1):
            cell = ws.cell(1, c, str(_(h)))
            cell.font = Font(name="Arial", bold=True)
            cell.fill = PatternFill("solid", fgColor="FFDB4D")
            ws.column_dimensions[cell.column_letter].width = 24
        ws.freeze_panes = "A2"
    ws = wb.create_sheet(str(_(SHEETS[2]))[:31])
    ws.column_dimensions["A"].width = 110
    for r, line in enumerate(HELP, 1):
        ws.cell(r, 1, str(_(line))).font = Font(name="Arial")
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _s(v):
    return " ".join(str(v).split()) if v is not None else ""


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
