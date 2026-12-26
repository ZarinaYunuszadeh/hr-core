"""Yadro: kompaniya (mijoz), tuzilma, xodim, kadr hujjati, o‘zgarishlar jurnali.

Asosiy qoida: har bir yozuv bitta kompaniyaga tegishli va faqat shu kompaniya
foydalanuvchilariga ko‘rinadi. Xodimning lavozimi qo‘lda o‘zgartirilmaydi:
u faqat o‘tkazilgan kadr hujjati orqali o‘zgaradi.
"""
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class Company(models.Model):
    name = models.CharField(_("Nomi"), max_length=200)
    slug = models.SlugField(unique=True)
    brand_color = models.CharField(_("Brend rangi"), max_length=7, default="#1F3A5F")
    default_language = models.CharField(max_length=5, default="uz")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = "companies"

    def __str__(self):
        return self.name


class User(AbstractUser):
    class Role(models.TextChoices):
        OWNER = "owner", _("Kompaniya egasi")
        HR = "hr", _("HR menejer")
        DIRECTOR = "director", _("Rahbar")
        FINANCE = "finance", _("Moliya")
        BRANCH_MANAGER = "branch_manager", _("Filial menejeri")
        EMPLOYEE = "employee", _("Xodim")

    company = models.ForeignKey(Company, null=True, blank=True, on_delete=models.CASCADE, related_name="users")
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.EMPLOYEE)
    branch = models.ForeignKey("Branch", null=True, blank=True, on_delete=models.SET_NULL)
    employee = models.OneToOneField("Employee", null=True, blank=True, on_delete=models.SET_NULL, related_name="user")

    @property
    def can_edit_hr(self):
        return self.role in (self.Role.OWNER, self.Role.HR)

    @property
    def sees_whole_company(self):
        return self.role in (self.Role.OWNER, self.Role.HR, self.Role.DIRECTOR, self.Role.FINANCE)


class CompanyOwned(models.Model):
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="%(class)ss")

    class Meta:
        abstract = True


class Branch(CompanyOwned):
    name = models.CharField(_("Filial"), max_length=200)

    class Meta:
        unique_together = [("company", "name")]
        ordering = ["name"]

    def __str__(self):
        return self.name


class Department(CompanyOwned):
    name = models.CharField(_("Bo‘lim"), max_length=200)

    class Meta:
        unique_together = [("company", "name")]
        ordering = ["name"]

    def __str__(self):
        return self.name


class Position(CompanyOwned):
    name = models.CharField(_("Lavozim"), max_length=200)
    purpose = models.TextField(_("Lavozim maqsadi"), blank=True)
    duties = models.TextField(_("Asosiy vazifalar"), blank=True)
    requirements = models.TextField(_("Talablar"), blank=True)

    class Meta:
        unique_together = [("company", "name")]
        ordering = ["name"]

    def __str__(self):
        return self.name


class StaffUnit(CompanyOwned):
    """Shtat jadvali qatori: filial + bo‘lim + lavozim va nechta birlik."""
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="units")
    department = models.ForeignKey(Department, on_delete=models.PROTECT, related_name="units")
    position = models.ForeignKey(Position, on_delete=models.PROTECT, related_name="units")
    units = models.PositiveIntegerField(_("Shtat birligi"), default=1)
    reports_to = models.ForeignKey(Position, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        unique_together = [("company", "branch", "department", "position")]
        ordering = ["branch__name", "department__name", "position__name"]

    def __str__(self):
        return f"{self.branch} · {self.position}"

    @property
    def occupied(self):
        return self.employees.exclude(status=Employee.Status.DISMISSED).count()

    @property
    def vacant(self):
        return max(0, self.units - self.occupied)


class Employee(CompanyOwned):
    class Status(models.TextChoices):
        PROBATION = "probation", _("Sinov muddatida")
        ACTIVE = "active", _("Ishlayapti")
        DISMISSED = "dismissed", _("Bo‘shatilgan")

    personnel_no = models.CharField(_("Tabel raqami"), max_length=20)
    last_name = models.CharField(_("Familiya"), max_length=100)
    first_name = models.CharField(_("Ism"), max_length=100)
    middle_name = models.CharField(_("Otasining ismi"), max_length=100, blank=True)
    phone = models.CharField(_("Telefon"), max_length=30, blank=True)
    birth_date = models.DateField(_("Tug‘ilgan sana"), null=True, blank=True)
    unit = models.ForeignKey(StaffUnit, null=True, blank=True, on_delete=models.PROTECT, related_name="employees")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    hired_on = models.DateField(_("Ishga kirgan sana"), null=True, blank=True)
    dismissed_on = models.DateField(null=True, blank=True)

    class Meta:
        unique_together = [("company", "personnel_no")]
        ordering = ["last_name", "first_name"]

    def __str__(self):
        return self.full_name

    @property
    def full_name(self):
        return " ".join(p for p in (self.last_name, self.first_name, self.middle_name) if p)


class HRDocument(CompanyOwned):
    """Kadr hujjati. Xodim holatini faqat post() o‘zgartiradi."""

    class Kind(models.TextChoices):
        HIRE = "hire", _("Ishga qabul qilish")
        TRANSFER = "transfer", _("Boshqa ishga o‘tkazish")
        DISMISSAL = "dismissal", _("Ishdan bo‘shatish")

    number = models.CharField(_("Raqam"), max_length=20)
    kind = models.CharField(max_length=20, choices=Kind.choices)
    date = models.DateField(_("Sana"), default=timezone.localdate)
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="documents")
    to_unit = models.ForeignKey(StaffUnit, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    from_unit = models.ForeignKey(StaffUnit, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    probation_months = models.PositiveSmallIntegerField(default=0)
    reason = models.CharField(_("Asos"), max_length=300, blank=True)
    posted = models.BooleanField(_("O‘tkazilgan"), default=False)
    author = models.ForeignKey(User, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("company", "number")]
        ordering = ["-date", "-id"]

    def __str__(self):
        return f"{self.number} · {self.get_kind_display()}"

    @staticmethod
    def next_number(company):
        return f"KH-{HRDocument.objects.filter(company=company).count() + 1:06d}"

    def clean(self):
        if self.employee_id and self.employee.company_id != self.company_id:
            raise ValidationError(_("Xodim boshqa kompaniyaga tegishli."))
        if self.to_unit_id and self.to_unit.company_id != self.company_id:
            raise ValidationError(_("Shtat birligi boshqa kompaniyaga tegishli."))
        if self.kind in (self.Kind.HIRE, self.Kind.TRANSFER) and not self.to_unit_id:
            raise ValidationError(_("Shtat birligini tanlang."))
        if self.kind == self.Kind.HIRE and self.probation_months > 3:
            raise ValidationError(_("Sinov muddati 3 oydan oshmaydi."))

    @transaction.atomic
    def post(self):
        if self.posted:
            raise ValidationError(_("Hujjat allaqachon o‘tkazilgan."))
        self.clean()
        emp = Employee.objects.select_for_update().get(pk=self.employee_id)
        if self.kind in (self.Kind.HIRE, self.Kind.TRANSFER):
            unit = StaffUnit.objects.select_for_update().get(pk=self.to_unit_id)
            if unit.vacant < 1:
                raise ValidationError(_("Bu lavozimda vakant shtat birligi yo‘q."))
        if self.kind == self.Kind.HIRE:
            emp.unit, emp.hired_on, emp.dismissed_on = self.to_unit, self.date, None
            emp.status = Employee.Status.PROBATION if self.probation_months else Employee.Status.ACTIVE
        elif self.kind == self.Kind.TRANSFER:
            if emp.status == Employee.Status.DISMISSED:
                raise ValidationError(_("Bo‘shatilgan xodimni o‘tkazib bo‘lmaydi."))
            self.from_unit = emp.unit
            emp.unit = self.to_unit
        else:
            if emp.status == Employee.Status.DISMISSED:
                raise ValidationError(_("Xodim allaqachon bo‘shatilgan."))
            self.from_unit = emp.unit
            emp.status, emp.dismissed_on = Employee.Status.DISMISSED, self.date
        emp.save()
        self.posted = True
        self.save()
        AuditLog.objects.create(company=self.company, user=self.author, action="post", target=str(self), details=emp.full_name)


class AuditLog(CompanyOwned):
    user = models.ForeignKey(User, null=True, on_delete=models.SET_NULL)
    action = models.CharField(max_length=50)
    target = models.CharField(max_length=300)
    details = models.CharField(max_length=500, blank=True)
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-at", "-id"]
