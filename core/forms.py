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
