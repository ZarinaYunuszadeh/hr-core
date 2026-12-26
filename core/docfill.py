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
