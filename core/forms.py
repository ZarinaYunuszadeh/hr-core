from django import forms
from django.contrib.auth.forms import AuthenticationForm
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from .models import StaffUnit


class UnitChoice(forms.ModelChoiceField):
    def label_from_instance(self, u):
        return f"{u.branch} — {u.position} (вакантно: {u.vacant})"


class HireForm(forms.Form):
    last_name = forms.CharField(label=_("Фамилия"), max_length=100)
    first_name = forms.CharField(label=_("Имя"), max_length=100)
    middle_name = forms.CharField(label=_("Отчество"), max_length=100, required=False)
    phone = forms.CharField(label=_("Телефон"), max_length=30, required=False)
    unit = UnitChoice(label=_("Должность (штатная единица)"), queryset=StaffUnit.objects.none())
    date = forms.DateField(label=_("Дата приёма"), initial=timezone.localdate, widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))
    probation_months = forms.TypedChoiceField(label=_("Испытательный срок"), coerce=int, choices=[(0, _("Без испытания")), (1, _("1 месяц")), (2, _("2 месяца")), (3, _("3 месяца"))], initial=3)

    def __init__(self, *a, units, **kw):
        super().__init__(*a, **kw)
        self.fields["unit"].queryset = units


class MoveForm(forms.Form):
    unit = UnitChoice(label=_("Новая должность (штатная единица)"), queryset=StaffUnit.objects.none())
    date = forms.DateField(label=_("Дата перевода"), initial=timezone.localdate, widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))

    def __init__(self, *a, units, **kw):
        super().__init__(*a, **kw)
        self.fields["unit"].queryset = units


class DismissForm(forms.Form):
    date = forms.DateField(label=_("Дата увольнения"), initial=timezone.localdate, widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))
    reason = forms.CharField(label=_("Основание"), max_length=300)


class EmployeeForm(forms.Form):
    phone = forms.CharField(label=_("Телефон"), max_length=30, required=False)
    birth_date = forms.DateField(label=_("Дата рождения"), required=False, widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))


class LoginForm(AuthenticationForm):
    """Вход, устойчивый к мелким ошибкам ввода: пробелы по краям и регистр логина."""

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
    date = forms.DateField(label=_("Дата документа"), initial=timezone.localdate, required=False, widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))
    number = forms.CharField(label=_("Номер документа"), max_length=30, required=False)

    def __init__(self, *a, employees, **kw):
        super().__init__(*a, **kw)
        self.fields["employee"].queryset = employees


class SetupForm(forms.Form):
    company = forms.CharField(label=_("Название компании"), max_length=200)
    kind = forms.ChoiceField(label=_("Вид деятельности"), choices=[])
    n_branches = forms.IntegerField(label=_("Сколько у вас филиалов (магазинов, точек)"), min_value=1, max_value=30, initial=1)
    names = forms.CharField(label=_("Названия филиалов (можно не заполнять)"), required=False, widget=forms.Textarea(attrs={"rows": 3, "placeholder": "Магазин на Навои\nМагазин в Кагане"}),
                            help_text=_("Каждое название с новой строки. Если оставить пустым, будут «Филиал 1», «Филиал 2». Переименовать можно позже."))
    per_branch = forms.IntegerField(label=_("Сколько человек работает в одном филиале (примерно)"), min_value=3, max_value=200, initial=8)
    warehouse = forms.BooleanField(label=_("Есть центральный склад"), required=False)

    def __init__(self, *a, **kw):
        from .setup_plans import TYPES
        super().__init__(*a, **kw)
        self.fields["kind"].choices = TYPES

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
            cand = f"Филиал {i}"
            if cand not in names:
                names.append(cand)
            i += 1
        d["branches"] = names[:30]
        return d


class UnitForm(forms.Form):
    position = forms.CharField(label=_("Должность"), max_length=200, help_text=_("Выберите из списка или впишите новую."))
    RENAME = _("Если изменить название, оно поменяется везде, где встречается.")
    branch = forms.CharField(label=_("Филиал"), max_length=200)
    department = forms.CharField(label=_("Подразделение"), max_length=200)
    units = forms.IntegerField(label=_("Штатных единиц"), min_value=1, max_value=500, initial=1)
    reports_to = forms.CharField(label=_("Кому подчиняется (должность)"), max_length=200, required=False, help_text=_("Оставьте пустым для первого руководителя."))

    def clean(self):
        d = super().clean()
        for k in ("position", "branch", "department", "reports_to"):
            if d.get(k):
                d[k] = " ".join(d[k].split())
        if d.get("position") and d.get("reports_to") and d["position"].lower() == d["reports_to"].lower():
            self.add_error("reports_to", _("Должность не может подчиняться сама себе."))
        return d
