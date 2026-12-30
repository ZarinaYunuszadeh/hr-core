"""Заполнение шаблонов данными сотрудника.

Поля пишутся в фигурных скобках: {ФИО}, {Должность}. Неизвестные поля не трогаем,
пустые значения заменяем линией для заполнения от руки.
"""
import io
import re
import zipfile
from html import escape, unescape

BLANK = "__________"
FIELDS = ["ФИО", "Фамилия", "Имя", "Отчество", "Должность", "Филиал", "Подразделение", "Табельный номер",
          "Дата приёма", "Телефон", "Дата рождения", "Компания", "Дата", "Номер"]
MAX_UNPACKED = 40 * 1024 * 1024


def _d(v):
    return v.strftime("%d.%m.%Y") if v else ""


def values_for(company, employee=None, date=None, number=""):
    e, u = employee, (employee.unit if employee else None)
    v = {"Компания": company.name, "Дата": _d(date), "Номер": number,
         "ФИО": e.full_name if e else "", "Фамилия": e.last_name if e else "", "Имя": e.first_name if e else "",
         "Отчество": e.middle_name if e else "", "Табельный номер": e.personnel_no if e else "",
         "Дата приёма": _d(e.hired_on) if e else "", "Телефон": e.phone if e else "", "Дата рождения": _d(e.birth_date) if e else "",
         "Должность": str(u.position) if u else "", "Филиал": str(u.branch) if u else "", "Подразделение": str(u.department) if u else ""}
    return {k: (str(x).strip() or BLANK) for k, x in v.items()}


_FIELD = re.compile(r"\{\s*([^{}\n]{1,40}?)\s*\}")


def _norm(k):
    return " ".join(k.lower().replace("ё", "е").split())


def fill_text(text, values):
    low = {_norm(k): x for k, x in values.items()}
    return _FIELD.sub(lambda m: low.get(_norm(m.group(1)), m.group(0)), text)


def text_blocks(text):
    """Простая разметка: «# » заголовок по центру, «> » блок справа (шапка заявления), пустая строка отделяет абзацы."""
    out = []
    for line in text.replace("\r\n", "\n").split("\n"):
        s = line.rstrip()
        if s.startswith("# "):
            out.append(("h", s[2:]))
        elif s.startswith("> "):
            out.append(("r", s[2:]))
        elif not s.strip():
            out.append(("gap", ""))
        else:
            out.append(("p", s))
    return out


_P = re.compile(r"<w:p(?:\s[^>]*)?>.*?</w:p>", re.S)
_T = re.compile(r"(<w:t(?:\s[^>]*)?>)(.*?)(</w:t>)", re.S)


def _fill_paragraph(xml, values):
    parts = _T.findall(xml)
    joined = "".join(unescape(t) for _, t, _ in parts)
    if "{" not in joined:
        return xml
    new = fill_text(joined, values)
    if new == joined:
        return xml
    state = {"first": True}

    def put(m):
        if state["first"]:
            state["first"] = False
            return '<w:t xml:space="preserve">' + escape(new, quote=False) + "</w:t>"
        return m.group(1) + m.group(3)

    return _T.sub(put, xml)


def fill_docx(data, values):
    src = zipfile.ZipFile(io.BytesIO(data))
    if sum(i.file_size for i in src.infolist()) > MAX_UNPACKED:
        raise ValueError("too big")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for i in src.infolist():
            raw = src.read(i.filename)
            if re.fullmatch(r"word/(document|header\d*|footer\d*)\.xml", i.filename):
                raw = _P.sub(lambda m: _fill_paragraph(m.group(0), values), raw.decode("utf-8")).encode("utf-8")
            dst.writestr(i.filename, raw)
    return out.getvalue()


# Приказы, которые программа готовит сама при проведении кадрового документа.
ORDERS = {
    "hire": {"file": "hire_order_uz.docx", "code": "hire_order",
             "fields": ["Kompaniya", "Raqam", "Sana", "F.I.Sh.", "Tabel raqami", "Ish boshlash sanasi", "Filial", "Ish beruvchi", "Bo‘lim", "Lavozim", "Oylik", "Sinov muddati", "Rahbar F.I.Sh."]},
    "transfer": {"file": "transfer_order_uz.docx", "code": "transfer_order",
                 "fields": ["Kompaniya", "Raqam", "Sana", "F.I.Sh.", "Tabel raqami", "Rotatsiya sanasi", "Eski filial", "Yangi filial", "Eski ish beruvchi", "Yangi ish beruvchi",
                            "Eski bo‘lim", "Yangi bo‘lim", "Eski lavozim", "Yangi lavozim", "Eski oylik", "Yangi oylik", "Sabab", "Rahbar F.I.Sh."]},
    "dismissal": {"file": "dismissal_order_uz.docx", "code": "dismissal_order",
                  "fields": ["Kompaniya", "Raqam", "Sana", "F.I.Sh.", "Tabel raqami", "Oxirgi ish kuni", "Filial", "Ish beruvchi", "Bo‘lim", "Lavozim", "Sabab", "Rahbar F.I.Sh."]},
}


def _money(v, cur="UZS"):
    from .models import pay_text
    return pay_text(v, cur) if v else ""


def _unit(u, prefix=""):
    p = (prefix + " ") if prefix else ""
    cap = (lambda x: x) if prefix else (lambda x: x.capitalize())
    return {cap(p + "filial"): u.branch.name if u else "", cap(p + "ish beruvchi"): u.branch.employer if u else "",
            cap(p + "bo‘lim"): u.department.name if u else "", cap(p + "lavozim"): u.position.name if u else ""}


def order_values(doc):
    """Поля приказа по проведённому документу. Варианты написания (YaTT, прямой апостроф) оставлены для своих шаблонов."""
    e, c = doc.employee, doc.company
    v = {"Kompaniya": c.name, "Raqam": doc.number, "Sana": _d(doc.date), "F.I.Sh.": e.full_name, "Tabel raqami": e.personnel_no, "Sabab": doc.reason, "Rahbar F.I.Sh.": c.signer_name}
    if doc.kind == "transfer":
        v.update(_unit(doc.from_unit, "Eski"))
        v.update(_unit(doc.to_unit, "Yangi"))
        v.update({"Rotatsiya sanasi": _d(doc.date), "Eski oylik": _money(doc.from_salary, doc.from_salary_cur), "Yangi oylik": _money(doc.salary, doc.salary_cur)})
        v["Eski YaTT"], v["Yangi YaTT"] = v["Eski ish beruvchi"], v["Yangi ish beruvchi"]
    elif doc.kind == "hire":
        v.update(_unit(doc.to_unit))
        probation = f"{doc.probation_days} kun" if doc.probation_days else (f"{doc.probation_months} oy" if doc.probation_months else "sinovsiz")
        v.update({"Ish boshlash sanasi": _d(doc.date), "Oylik": _money(doc.salary, doc.salary_cur), "Sinov muddati": probation})
    else:
        v.update(_unit(doc.from_unit))
        v["Oxirgi ish kuni"] = _d(doc.date)
    for k in [k for k in v if "‘" in k]:
        v[k.replace("‘", "'")] = v[k]
    return {k: (str(x or "").strip() or BLANK) for k, x in v.items()}


def order_template(company, kind):
    """Свой шаблон компании, если он загружен, иначе встроенный."""
    from pathlib import Path
    from .models import Template
    o = ORDERS[kind]
    t = Template.objects.filter(company=company, code=o["code"]).exclude(filename="").first()
    if t and t.data:
        return bytes(t.data), True
    return (Path(__file__).parent / "doc_templates" / o["file"]).read_bytes(), False


def order_docx(doc):
    return fill_docx(order_template(doc.company, doc.kind)[0], order_values(doc))
