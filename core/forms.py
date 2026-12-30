from django import forms
from django.db.models import Q
from django.contrib.auth.forms import AuthenticationForm
from django.utils import timezone
from .i18n import t_lazy as _
from .models import StaffUnit


DATE_FORMATS = ["%d.%m.%Y", "%Y-%m-%d", "%d.%m.%y"]


def typed_date(label, **kw):
    """Дата, которую набирают руками: 05.01.2027. Точки ставятся сами (скрипт в base.html)."""
    return forms.DateField(label=label, input_formats=DATE_FORMATS, widget=forms.DateInput(format="%d.%m.%Y", attrs={"class": "edate", "placeholder": _("дд.мм.гггг"), "inputmode": "numeric", "maxlength": "10", "autocomplete": "off"}), **kw)


class MoneyField(forms.CharField):
    """Сумма с пробелами между разрядами: «2 200 000» → 2200000."""
    def __init__(self, **kw):
        kw.setdefault("max_length", 20)
        kw.setdefault("widget", forms.TextInput(attrs={"inputmode": "numeric", "class": "emoney", "autocomplete": "off", "placeholder": "0"}))
        super().__init__(**kw)
        self.validators = []  # длину проверять нечем: после разбора это число

    def to_python(self, value):
        raw = "".join(str(value or "").split())
        if not raw:
            return None
        if not raw.isdigit() or int(raw) > 10**11:
            raise forms.ValidationError(_("Впишите сумму цифрами, например 2 200 000."))
        return int(raw)

    def prepare_value(self, value):
        return f"{value:,}".replace(",", " ") if isinstance(value, int) else value


class UnitChoice(forms.ModelChoiceField):
    def label_from_instance(self, u):
        return f"{u.branch} — {u.position} ({_('вакантно')}: {u.vacant})"


PHONE_PREFIX = "+998 "


def clean_phone(value):
    """Узбекский номер: +998 и ещё 9 цифр. Пустое поле или один префикс считаем «не указан»."""
    digits = "".join(ch for ch in (value or "") if ch.isdigit())
    if digits in ("", "998"):
        return ""
    if len(digits) == 9:
        digits = "998" + digits
    if len(digits) != 12 or not digits.startswith("998"):
        raise forms.ValidationError(_("Номер должен быть в виде +998 90 123 45 67."))
    return f"+998 {digits[3:5]} {digits[5:8]} {digits[8:10]} {digits[10:12]}"


def clean_photo(f):
    if not f:
        return None
    head = f.read(12)
    f.seek(0)
    kind = "image/jpeg" if head[:3] == b"\xff\xd8\xff" else "image/png" if head[:8] == b"\x89PNG\r\n\x1a\n" else ""
    if not kind:
        raise forms.ValidationError(_("Фото должно быть в формате JPG или PNG."))
    if f.size > 2 * 1024 * 1024:
        raise forms.ValidationError(_("Фото больше 2 МБ. Уменьшите размер."))
    f.photo_type = kind
    return f


class PersonChecks:
    """Общие проверки карточки: телефон, фото и защита от повторного ввода одного и того же человека."""
    company = None
    current = None

    def clean_phone(self):
        from .models import Employee
        phone = clean_phone(self.cleaned_data.get("phone"))
        if phone:
            dup = Employee.objects.filter(company=self.company, phone=phone).exclude(status=Employee.Status.DISMISSED)
            if self.current:
                dup = dup.exclude(pk=self.current.pk)
            if dup.exists():
                raise forms.ValidationError(_("Этот номер уже записан у сотрудника: %(n)s.") % {"n": dup.first().full_name})
        return phone

    def clean_photo(self):
        return clean_photo(self.cleaned_data.get("photo"))


class HireForm(PersonChecks, forms.Form):
    last_name = forms.CharField(label=_("Фамилия"), max_length=100)
    first_name = forms.CharField(label=_("Имя"), max_length=100)
    middle_name = forms.CharField(label=_("Отчество"), max_length=100, required=False)
    phone = forms.CharField(label=_("Телефон"), max_length=30, required=False, initial=PHONE_PREFIX, widget=forms.TextInput(attrs={"inputmode": "tel", "placeholder": "+998 90 123 45 67"}))
    address = forms.CharField(label=_("Адрес проживания"), max_length=300, required=False)
    photo = forms.FileField(label=_("Фото (JPG или PNG, до 2 МБ)"), required=False, widget=forms.FileInput(attrs={"accept": "image/jpeg,image/png"}))
    unit = UnitChoice(label=_("Должность (штатная единица)"), queryset=StaffUnit.objects.none())
    date = typed_date(_("Дата приёма"), initial=timezone.localdate)
    probation = forms.ChoiceField(label=_("Испытательный срок"), choices=[("3d", _("3 дня")), ("0", _("Без испытания"))], initial="3d")
    salary = MoneyField(label=_("Оклад в месяц"), required=False)
    salary_cur = forms.ChoiceField(label=_("Валюта"), choices=[("UZS", "so‘m"), ("USD", "$")], initial="UZS", required=False)

    def clean_salary_cur(self):
        return self.cleaned_data.get("salary_cur") or "UZS"

    def __init__(self, *a, units, company=None, **kw):
        super().__init__(*a, **kw)
        self.fields["unit"].queryset = units
        self.company = company

    def clean(self):
        from .models import Employee
        d = super().clean()
        ln, fn, mn = (" ".join((d.get(k) or "").split()) for k in ("last_name", "first_name", "middle_name"))
        if ln and fn:
            # Сравниваем без учёта регистра в самом коде: так одинаково работает на любой базе и с любым алфавитом
            key = (ln.casefold(), fn.casefold())
            for e in Employee.objects.filter(company=self.company).exclude(status=Employee.Status.DISMISSED).select_related("unit__position"):
                if (e.last_name.casefold(), e.first_name.casefold()) == key and (not mn or not e.middle_name or e.middle_name.casefold() == mn.casefold()):
                    raise forms.ValidationError(_("Такой сотрудник уже есть: %(n)s, %(p)s. Повторно принять нельзя.") % {"n": e.full_name, "p": e.unit.position if e.unit else "—"})
            d["last_name"], d["first_name"], d["middle_name"] = ln, fn, mn
        return d


class MoveForm(forms.Form):
    unit = UnitChoice(label=_("Новая должность (штатная единица)"), queryset=StaffUnit.objects.none())
    date = typed_date(_("Дата перевода"), initial=timezone.localdate)
    reason = forms.CharField(label=_("Причина перевода"), max_length=300, help_text=_("Коротко: почему сотрудник переходит. Попадёт в приказ."))

    def __init__(self, *a, units, **kw):
        super().__init__(*a, **kw)
        self.fields["unit"].queryset = units


class DismissForm(forms.Form):
    date = typed_date(_("Дата увольнения"), initial=timezone.localdate)
    reason = forms.CharField(label=_("Основание"), max_length=300, widget=forms.TextInput(attrs={"list": "reasons", "autocomplete": "off"}), help_text=_("Выберите из подсказок или впишите своё."))


class EmployeeForm(PersonChecks, forms.Form):
    phone = forms.CharField(label=_("Телефон"), max_length=30, required=False, widget=forms.TextInput(attrs={"inputmode": "tel", "placeholder": "+998 90 123 45 67"}))
    birth_date = typed_date(_("Дата рождения"), required=False)
    address = forms.CharField(label=_("Адрес проживания"), max_length=300, required=False)
    photo = forms.FileField(label=_("Фото (JPG или PNG, до 2 МБ)"), required=False, widget=forms.FileInput(attrs={"accept": "image/jpeg,image/png"}))

    def __init__(self, *a, employee, **kw):
        super().__init__(*a, **kw)
        self.company, self.current = employee.company, employee


class LoginForm(AuthenticationForm):
    """Вход, устойчивый к мелким ошибкам ввода: пробелы по краям и регистр логина."""

    error_messages = {**AuthenticationForm.error_messages, "invalid_login": _("Логин или пароль введены неверно. Проверьте раскладку клавиатуры и Caps Lock.")}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.fields["username"].label = _("Логин")
        self.fields["password"].label = _("Пароль")

    def clean(self):
        u = self.cleaned_data.get("username")
        pw = self.cleaned_data.get("password")
        if u:
            self.cleaned_data["username"] = u.strip().lower()
        if pw and pw != pw.strip():
            self.cleaned_data["password"] = pw.strip()
        return super().clean()


class PositionForm(forms.Form):
    purpose = forms.CharField(label=_("Цель должности"), required=False, widget=forms.Textarea(attrs={"rows": 3}))
    duties = forms.CharField(label=_("Основные задачи (каждая с новой строки)"), required=False, widget=forms.Textarea(attrs={"rows": 7}))
    requirements = forms.CharField(label=_("Требования (каждое с новой строки)"), required=False, widget=forms.Textarea(attrs={"rows": 5}))


class UploadForm(forms.Form):
    title = forms.CharField(label=_("Название"), max_length=200, required=False)
    file = forms.FileField(label=_("Файл (PDF, JPG, PNG, DOCX, XLSX; до 5 МБ)"))

    def clean_file(self):
        from .models import Attachment
        f = self.cleaned_data["file"]
        ext = f.name.rsplit(".", 1)[-1].lower() if "." in f.name else ""
        if ext not in Attachment.TYPES:
            raise forms.ValidationError(_("Этот тип файла не принимается. Загрузите PDF, JPG, PNG, DOCX или XLSX."))
        if f.size > Attachment.MAX_SIZE:
            raise forms.ValidationError(_("Файл больше 5 МБ. Уменьшите размер или разделите на части."))
        f.safe_type = Attachment.TYPES[ext]
        return f


class TemplateUploadForm(UploadForm):
    category = forms.ChoiceField(label=_("Раздел"), choices=[])
    field_order = ["title", "category", "file"]

    def __init__(self, *a, **kw):
        from .models import Template
        super().__init__(*a, **kw)
        self.fields["category"].choices = Template.Category.choices
        self.fields["title"].label = _("Название шаблона")
        self.fields["title"].required = True


class TemplateTextForm(forms.Form):
    title = forms.CharField(label=_("Название шаблона"), max_length=200)
    category = forms.ChoiceField(label=_("Раздел"), choices=[])
    body = forms.CharField(label=_("Текст шаблона"), max_length=20000, widget=forms.Textarea(attrs={"rows": 18}))

    def __init__(self, *a, **kw):
        from .models import Template
        super().__init__(*a, **kw)
        self.fields["category"].choices = Template.Category.choices


class EmployeeChoice(forms.ModelChoiceField):
    def label_from_instance(self, e):
        return f"{e.full_name} — {e.unit.position if e.unit else '—'}"


class FillForm(forms.Form):
    employee = EmployeeChoice(label=_("Сотрудник"), queryset=None, required=False, empty_label=_("Без сотрудника (пустой бланк)"))
    date = typed_date(_("Дата документа"), initial=timezone.localdate, required=False)
    number = forms.CharField(label=_("Номер документа"), max_length=30, required=False)

    def __init__(self, *a, employees, **kw):
        super().__init__(*a, **kw)
        self.fields["employee"].queryset = employees


class SetupForm(forms.Form):
    company = forms.CharField(label=_("Название компании"), max_length=200)
    kind = forms.ChoiceField(label=_("Вид деятельности"), choices=[])
    n_branches = forms.IntegerField(label=_("Сколько у вас филиалов (магазинов, точек)"), min_value=1, max_value=30, initial=1)
    names = forms.CharField(label=_("Названия филиалов (можно не заполнять)"), required=False, widget=forms.Textarea(attrs={"rows": 3}),
                            help_text=_("Каждое название с новой строки. Если оставить пустым, будут «Филиал 1», «Филиал 2». Переименовать можно позже."))
    per_branch = forms.IntegerField(label=_("Сколько человек работает в одном филиале (примерно)"), min_value=3, max_value=200, initial=8)
    warehouse = forms.BooleanField(label=_("Есть центральный склад"), required=False)

    def __init__(self, *a, **kw):
        from .setup_plans import TYPES
        super().__init__(*a, **kw)
        self.fields["kind"].choices = [(k, _(v)) for k, v in TYPES]

    def clean(self):
        d = super().clean()
        names = []
        for x in (d.get("names") or "").splitlines():
            x = " ".join(x.split())[:200]
            if x and x not in names:
                names.append(x)
        n = d.get("n_branches") or 1
        i = 1
        while len(names) < n:
            cand = f"{_('Филиал')} {i}"
            if cand not in names:
                names.append(cand)
            i += 1
        d["branches"] = names[:30]
        return d


NEW = "__new__"


class UnitForm(forms.Form):
    """Должность в структуре. При создании всё выбирается из списков; новое название вводится только через «Создать…»."""
    RENAME = _("Если изменить название, оно поменяется везде, где встречается.")
    position = forms.CharField(label=_("Должность"), max_length=200)
    position_new = forms.CharField(label=_("Название новой должности"), max_length=200, required=False)
    branch = forms.CharField(label=_("Филиал"), max_length=200)
    branch_new = forms.CharField(label=_("Название нового филиала"), max_length=200, required=False)
    department = forms.CharField(label=_("Подразделение"), max_length=200)
    department_new = forms.CharField(label=_("Название нового подразделения"), max_length=200, required=False)
    units = forms.IntegerField(label=_("Сколько человек на этой должности"), min_value=1, max_value=500, initial=1)
    salary = MoneyField(label=_("Оклад, сум в месяц"), required=False, help_text=_("Один раз задайте здесь: при приёме на эту должность оклад подставится сам."))
    reports_to = forms.CharField(label=_("Кому подчиняется"), max_length=200, required=False)

    def __init__(self, *a, company, edit=False, own=None, **kw):
        from .models import Branch, Department, Position, StaffUnit
        from . import setup_plans as sp
        super().__init__(*a, **kw)
        self.edit = edit
        names = lambda m: list(m.objects.filter(company=company).order_by("name").values_list("name", flat=True))
        in_use = sorted(set(StaffUnit.objects.filter(company=company).values_list("position__name", flat=True)))
        boss = [("", _("— никому: это первый руководитель —"))] + [(n, n) for n in in_use if n != own]
        self.fields["reports_to"].widget = forms.Select(choices=boss)
        self.allowed = {"reports_to": {n for n, _x in boss}}
        if edit:
            for k in ("position", "branch", "department"):
                self.fields[k].help_text = self.RENAME
                del self.fields[k + "_new"]
            return

        def select(key, have, catalog, new_label):
            low = {x.lower() for x in have}
            extra = [x for x in catalog if x.lower() not in low]
            groups = [("", _("— выберите из списка —"))]
            if have:
                groups.append((_("Уже есть в компании"), [(x, x) for x in have]))
            if extra:
                groups.append((_("Готовые названия"), [(x, x) for x in extra]))
            groups.append((_("Нет в списке"), [(NEW, new_label)]))
            self.fields[key].widget = forms.Select(choices=groups)
            self.allowed[key] = set(have) | set(extra)

        select("position", names(Position), [str(_(x)) for x in sp.POSITIONS], _("➕ Создать новую должность…"))
        select("branch", names(Branch), [], _("➕ Создать новый филиал…"))
        select("department", names(Department), [str(_(x)) for x in sp.DEPARTMENTS], _("➕ Создать новое подразделение…"))

    def clean(self):
        d = super().clean()
        if not self.edit:
            for k in ("position", "branch", "department"):
                v = d.get(k)
                if v == NEW:
                    name = " ".join((d.get(k + "_new") or "").split())
                    if not name:
                        self.add_error(k + "_new", _("Впишите название."))
                    d[k] = name
                elif v and v not in self.allowed[k]:
                    self.add_error(k, _("Выберите значение из списка."))
        for k in ("position", "branch", "department"):
            if d.get(k):
                d[k] = " ".join(d[k].split())
        if d.get("reports_to") and d["reports_to"] not in self.allowed["reports_to"]:
            self.add_error("reports_to", _("Выберите руководителя из списка."))
        if d.get("position") and d.get("reports_to") and d["position"].lower() == d["reports_to"].lower():
            self.add_error("reports_to", _("Должность не может подчиняться сама себе."))
        return d


class CandidateForm(forms.Form):
    full_name = forms.CharField(label=_("ФИО"), max_length=200)
    phone = forms.CharField(label=_("Телефон"), max_length=40, required=False)
    gender = forms.ChoiceField(label=_("Пол"), required=False, choices=[])
    age = forms.IntegerField(label=_("Возраст"), required=False, min_value=14, max_value=80)
    position = forms.ModelChoiceField(label=_("На какую должность"), queryset=None, required=False, empty_label=_("— не указана —"))
    branch = forms.ModelChoiceField(label=_("Филиал"), queryset=None, required=False, empty_label=_("— не указан —"))
    source = forms.CharField(label=_("Откуда узнал(а) о вакансии"), max_length=100, required=False)
    next_contact = forms.DateTimeField(label=_("Когда связаться"), required=False, widget=forms.DateTimeInput(format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local"}), input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"])
    note = forms.CharField(label=_("Заметки"), required=False, max_length=5000, widget=forms.Textarea(attrs={"rows": 4}))

    def __init__(self, *a, company, public=False, **kw):
        from .models import Branch, Position
        super().__init__(*a, **kw)
        self.fields["gender"].choices = [("", _("Не указан")), ("f", _("Женщина")), ("m", _("Мужчина"))]
        pos = Position.objects.filter(company=company, units__isnull=False).distinct().order_by("name")
        self.fields["position"].queryset = pos
        self.fields["branch"].queryset = Branch.objects.filter(company=company).order_by("name")
        if public:
            for k in ("next_contact", "note"):
                del self.fields[k]
            self.fields["phone"].required = True
            self.fields["position"].required = True


class DocSettingsForm(forms.Form):
    """Реквизиты, которые программа сама подставляет в приказы, и свои шаблоны приказов."""
    KINDS = ("hire", "transfer", "dismissal")
    signer_name = forms.CharField(label=_("Кто подписывает приказы"), max_length=200, required=False, widget=forms.TextInput(attrs={"placeholder": _("Фамилия И. О.")}))

    def __init__(self, *a, branches, **kw):
        super().__init__(*a, **kw)
        self.branches = list(branches)
        for b in self.branches:
            self.fields[f"employer_{b.pk}"] = forms.CharField(label=b.name, max_length=200, required=False, initial=b.employer, widget=forms.TextInput(attrs={"placeholder": _("Официальное название работодателя")}))
        for k in self.KINDS:
            self.fields[f"template_{k}"] = forms.FileField(required=False, widget=forms.FileInput(attrs={"accept": ".docx", "class": "tfile"}))

    def clean(self):
        d = super().clean()
        for k in self.KINDS:
            f = d.get(f"template_{k}")
            if f and not f.name.lower().endswith(".docx"):
                self.add_error(f"template_{k}", _("Нужен файл Word в формате DOCX."))
            elif f and f.size > 2 * 1024 * 1024:
                self.add_error(f"template_{k}", _("Файл больше 2 МБ."))
        return d
