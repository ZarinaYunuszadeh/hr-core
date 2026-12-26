from django import forms
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from .models import StaffUnit


class UnitChoice(forms.ModelChoiceField):
    def label_from_instance(self, u):
        return f"{u.branch} — {u.position} (vakant: {u.vacant})"


class HireForm(forms.Form):
    last_name = forms.CharField(label=_("Familiya"), max_length=100)
    first_name = forms.CharField(label=_("Ism"), max_length=100)
    middle_name = forms.CharField(label=_("Otasining ismi"), max_length=100, required=False)
    phone = forms.CharField(label=_("Telefon"), max_length=30, required=False)
    unit = UnitChoice(label=_("Filial va lavozim (shtat birligi)"), queryset=StaffUnit.objects.none())
    date = forms.DateField(label=_("Ishga kirish sanasi"), initial=timezone.localdate, widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))
    probation_months = forms.TypedChoiceField(label=_("Sinov muddati"), coerce=int, choices=[(0, _("Sinovsiz")), (1, "1 oy"), (2, "2 oy"), (3, "3 oy")], initial=3)

    def __init__(self, *a, units, **kw):
        super().__init__(*a, **kw)
        self.fields["unit"].queryset = units


class MoveForm(forms.Form):
    unit = UnitChoice(label=_("Yangi filial va lavozim"), queryset=StaffUnit.objects.none())
    date = forms.DateField(label=_("Qaysi sanadan"), initial=timezone.localdate, widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))

    def __init__(self, *a, units, **kw):
        super().__init__(*a, **kw)
        self.fields["unit"].queryset = units


class DismissForm(forms.Form):
    date = forms.DateField(label=_("Oxirgi ish kuni"), initial=timezone.localdate, widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))
    reason = forms.CharField(label=_("Asos"), max_length=300)
