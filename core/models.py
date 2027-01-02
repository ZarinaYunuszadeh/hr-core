"""Yadro: kompaniya (mijoz), tuzilma, xodim, kadr hujjati, o‘zgarishlar jurnali.

Asosiy qoida: har bir yozuv bitta kompaniyaga tegishli va faqat shu kompaniya
foydalanuvchilariga ko‘rinadi. Xodimning lavozimi qo‘lda o‘zgartirilmaydi:
u faqat o‘tkazilgan kadr hujjati orqali o‘zgaradi.
"""
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone
from .i18n import t_lazy as _


class Company(models.Model):
    name = models.CharField(_("Наименование"), max_length=200)
    slug = models.SlugField(unique=True)
    brand_color = models.CharField(_("Цвет бренда"), max_length=7, default="#1F3A5F")
    default_language = models.CharField(max_length=5, default="ru")
    signer_name = models.CharField(_("Руководитель (подписывает приказы)"), max_length=200, blank=True)
    sms_key = models.CharField(max_length=64, blank=True, db_index=True)  # секрет ссылки, по которой телефон забирает поздравления на сегодня
    sms_test_phone = models.CharField(max_length=30, blank=True)
    sms_test_holiday = models.PositiveIntegerField(null=True, blank=True)  # какой текст отдаёт проверочная ссылка: пусто = служебная проверка
    greeting_sign = models.CharField(max_length=200, blank=True)  # подпись в конце каждого поздравления
    birthday_text = models.TextField(blank=True)  # свой текст поздравления; пусто = текст по умолчанию
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = "companies"

    def __str__(self):
        return self.name


class User(AbstractUser):
    class Role(models.TextChoices):
        OWNER = "owner", _("Владелец компании")
        HR = "hr", _("HR-менеджер")
        DIRECTOR = "director", _("Руководитель")
        FINANCE = "finance", _("Финансы")
        BRANCH_MANAGER = "branch_manager", _("Менеджер филиала")
        EMPLOYEE = "employee", _("Сотрудник")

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
    name = models.CharField(_("Филиал"), max_length=200)
    employer = models.CharField(_("Работодатель (юридическое название)"), max_length=200, blank=True)

    class Meta:
        unique_together = [("company", "name")]
        ordering = ["name"]

    def __str__(self):
        return self.name


class Department(CompanyOwned):
    name = models.CharField(_("Подразделение"), max_length=200)

    class Meta:
        unique_together = [("company", "name")]
        ordering = ["name"]

    def __str__(self):
        return self.name


class Position(CompanyOwned):
    name = models.CharField(_("Должность"), max_length=200)
    purpose = models.TextField(_("Цель должности"), blank=True)
    duties = models.TextField(_("Основные задачи"), blank=True)
    requirements = models.TextField(_("Требования"), blank=True)

    class Meta:
        unique_together = [("company", "name")]
        ordering = ["name"]

    def __str__(self):
        return self.name


class Holiday(CompanyOwned):
    """Праздник компании с готовым текстом общего поздравления (без имени)."""
    name = models.CharField(max_length=120)
    month = models.PositiveSmallIntegerField(null=True, blank=True)
    day = models.PositiveSmallIntegerField(null=True, blank=True)
    year = models.PositiveSmallIntegerField(null=True, blank=True)  # задан: дата только на этот год (переходящие праздники)
    text = models.TextField(blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["month", "day", "name"]

    def __str__(self):
        return self.name

    @property
    def date_text(self):
        if not (self.month and self.day):
            return ""
        return f"{self.day:02d}.{self.month:02d}" + (f".{self.year}" if self.year else "")

    def next_date(self, today):
        import datetime
        if not (self.month and self.day and self.active):
            return None
        for y in ([self.year] if self.year else [today.year, today.year + 1]):
            try:
                d = datetime.date(y, self.month, self.day)
            except ValueError:
                continue
            if d >= today:
                return d
        return None


class GreetingLog(CompanyOwned):
    """Что уже отдано телефону на отправку: чтобы повторный запуск не слал поздравление второй раз."""
    date = models.DateField()
    employee = models.ForeignKey("Employee", on_delete=models.CASCADE, related_name="+")
    kind = models.CharField(max_length=40)  # birthday или holiday:<id>
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("date", "employee", "kind")]


CURRENCIES = [("UZS", "so‘m"), ("USD", "$")]


def pay_text(amount, cur="UZS"):
    """2200000, UZS → «2 200 000 so‘m»; 500, USD → «500 $»."""
    if amount in (None, ""):
        return ""
    return f"{int(amount):,}".replace(",", " ") + " " + dict(CURRENCIES).get(cur or "UZS", "so‘m")


class StaffUnit(CompanyOwned):
    """Shtat jadvali qatori: filial + bo‘lim + lavozim va nechta birlik."""
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="units")
    department = models.ForeignKey(Department, on_delete=models.PROTECT, related_name="units")
    position = models.ForeignKey(Position, on_delete=models.PROTECT, related_name="units")
    units = models.PositiveIntegerField(_("Штатных единиц"), default=1)
    salary = models.PositiveBigIntegerField(_("Оклад"), null=True, blank=True)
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
        PROBATION = "probation", _("Испытательный срок")
        ACTIVE = "active", _("Работает")
        DISMISSED = "dismissed", _("Уволен")

    personnel_no = models.CharField(_("Табельный номер"), max_length=20)
    last_name = models.CharField(_("Фамилия"), max_length=100)
    first_name = models.CharField(_("Имя"), max_length=100)
    middle_name = models.CharField(_("Отчество"), max_length=100, blank=True)
    phone = models.CharField(_("Телефон"), max_length=30, blank=True)
    birth_date = models.DateField(_("Дата рождения"), null=True, blank=True)
    address = models.CharField(_("Адрес проживания"), max_length=300, blank=True)
    salary = models.PositiveBigIntegerField(_("Оклад"), null=True, blank=True)
    salary_cur = models.CharField(max_length=3, choices=CURRENCIES, default="UZS")
    photo = models.BinaryField(null=True, blank=True)
    photo_type = models.CharField(max_length=20, blank=True)
    unit = models.ForeignKey(StaffUnit, null=True, blank=True, on_delete=models.PROTECT, related_name="employees")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    hired_on = models.DateField(_("Дата приёма"), null=True, blank=True)
    dismissed_on = models.DateField(null=True, blank=True)

    class Meta:
        unique_together = [("company", "personnel_no")]
        ordering = ["last_name", "first_name"]

    def __str__(self):
        return self.full_name

    @property
    def salary_text(self):
        return pay_text(self.salary, self.salary_cur) or "—"

    @property
    def full_name(self):
        return " ".join(p for p in (self.last_name, self.first_name, self.middle_name) if p)


class HRDocument(CompanyOwned):
    """Kadr hujjati. Xodim holatini faqat post() o‘zgartiradi."""

    class Kind(models.TextChoices):
        HIRE = "hire", _("Приём на работу")
        TRANSFER = "transfer", _("Ротация")
        DISMISSAL = "dismissal", _("Увольнение")

    number = models.CharField(_("Номер"), max_length=20)
    kind = models.CharField(max_length=20, choices=Kind.choices)
    date = models.DateField(_("Дата"), default=timezone.localdate)
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="documents")
    to_unit = models.ForeignKey(StaffUnit, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    from_unit = models.ForeignKey(StaffUnit, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    probation_months = models.PositiveSmallIntegerField(default=0)
    probation_days = models.PositiveSmallIntegerField(default=0)
    salary = models.PositiveBigIntegerField(null=True, blank=True)
    from_salary = models.PositiveBigIntegerField(null=True, blank=True)
    salary_cur = models.CharField(max_length=3, choices=CURRENCIES, default="UZS")
    from_salary_cur = models.CharField(max_length=3, choices=CURRENCIES, default="UZS")
    reason = models.CharField(_("Основание"), max_length=300, blank=True)
    posted = models.BooleanField(_("Проведён"), default=False)
    author = models.ForeignKey(User, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("company", "number")]
        ordering = ["-date", "-id"]

    def __str__(self):
        return f"{self.number} · {self.get_kind_display()}"

    @property
    def salary_text(self):
        return pay_text(self.salary, self.salary_cur) or "—"

    @property
    def from_salary_text(self):
        return pay_text(self.from_salary, self.from_salary_cur) or "—"

    @property
    def probation_text(self):
        if self.probation_days:
            return f"{self.probation_days} {_('дн.')}"
        return f"{self.probation_months} {_('мес.')}" if self.probation_months else ""

    @property
    def probation_end(self):
        from datetime import timedelta
        if self.probation_days:
            return self.date + timedelta(days=self.probation_days)
        if self.probation_months:
            m = self.date.month - 1 + self.probation_months
            y, m = self.date.year + m // 12, m % 12 + 1
            return self.date.replace(year=y, month=m, day=min(self.date.day, 28))
        return None

    @staticmethod
    def next_number(company):
        return f"КД-{HRDocument.objects.filter(company=company).count() + 1:06d}"

    def clean(self):
        if self.employee_id and self.employee.company_id != self.company_id:
            raise ValidationError(_("Сотрудник принадлежит другой компании."))
        if self.to_unit_id and self.to_unit.company_id != self.company_id:
            raise ValidationError(_("Штатная единица принадлежит другой компании."))
        if self.kind in (self.Kind.HIRE, self.Kind.TRANSFER) and not self.to_unit_id:
            raise ValidationError(_("Выберите штатную единицу."))
        if self.kind == self.Kind.HIRE and (self.probation_months > 3 or self.probation_days > 92):
            raise ValidationError(_("Испытательный срок не может превышать 3 месяцев."))

    @transaction.atomic
    def post(self):
        if self.posted:
            raise ValidationError(_("Документ уже проведён."))
        self.clean()
        emp = Employee.objects.select_for_update().get(pk=self.employee_id)
        if self.kind == self.Kind.TRANSFER:
            # Прежний оклад запоминаем до изменения: он нужен в приказе о переводе
            self.from_salary = emp.salary if emp.salary is not None else (emp.unit.salary if emp.unit_id else None)
            self.from_salary_cur = emp.salary_cur if emp.salary is not None else "UZS"
        if self.kind in (self.Kind.HIRE, self.Kind.TRANSFER):
            unit = StaffUnit.objects.select_for_update().get(pk=self.to_unit_id)
            if unit.vacant < 1:
                raise ValidationError(_("По этой должности нет вакантной штатной единицы."))
            # Оклад берётся из штатного расписания, если в документе не указан другой
            if self.salary is None:
                self.salary, self.salary_cur = unit.salary, "UZS"
            # У новой должности оклад не задан: при ротации сохраняем прежний, а не обнуляем
            if self.salary is None and self.kind == self.Kind.TRANSFER:
                self.salary, self.salary_cur = self.from_salary, self.from_salary_cur
            emp.salary, emp.salary_cur = self.salary, self.salary_cur
        if self.kind == self.Kind.HIRE:
            emp.unit, emp.hired_on, emp.dismissed_on = self.to_unit, self.date, None
            emp.status = Employee.Status.PROBATION if (self.probation_months or self.probation_days) else Employee.Status.ACTIVE
        elif self.kind == self.Kind.TRANSFER:
            if emp.status == Employee.Status.DISMISSED:
                raise ValidationError(_("Уволенного сотрудника нельзя перевести."))
            self.from_unit = emp.unit
            emp.unit = self.to_unit
        else:
            if emp.status == Employee.Status.DISMISSED:
                raise ValidationError(_("Сотрудник уже уволен."))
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


class Attachment(CompanyOwned):
    """Файл, приложенный к кадровому документу, сотруднику или должности.

    Содержимое пока хранится в базе: это работает без отдельного хранилища.
    При росте архива переносится в объектное хранилище без изменения интерфейса.
    """
    MAX_SIZE = 5 * 1024 * 1024
    TYPES = {"pdf": "application/pdf", "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
             "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
             "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}

    hr_only = models.BooleanField(default=False)  # содержит оклад: видно только тем, кто видит всю компанию
    document = models.ForeignKey(HRDocument, null=True, blank=True, on_delete=models.CASCADE, related_name="attachments")
    employee = models.ForeignKey(Employee, null=True, blank=True, on_delete=models.CASCADE, related_name="attachments")
    position = models.ForeignKey(Position, null=True, blank=True, on_delete=models.CASCADE, related_name="attachments")
    title = models.CharField(_("Название"), max_length=200)
    filename = models.CharField(max_length=200)
    content_type = models.CharField(max_length=100)
    size = models.PositiveIntegerField()
    data = models.BinaryField()
    uploaded_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-uploaded_at", "-id"]

    def __str__(self):
        return self.title

    @property
    def ext(self):
        return self.filename.rsplit(".", 1)[-1].upper() if "." in self.filename else ""


class Template(CompanyOwned):
    """Шаблон документа: загруженный файл (бланк) или текст с полями в фигурных скобках."""

    class Category(models.TextChoices):
        ORDER = "order", _("Приказы")
        APPLICATION = "application", _("Заявления")
        CONTRACT = "contract", _("Договоры")
        INSTRUCTION = "instruction", _("Инструкции и положения")
        REFERENCE = "reference", _("Справки и акты")
        OTHER = "other", _("Прочее")

    title = models.CharField(_("Название"), max_length=200)
    category = models.CharField(_("Раздел"), max_length=20, choices=Category.choices, default=Category.OTHER)
    body = models.TextField(_("Текст шаблона"), blank=True)
    code = models.CharField(max_length=30, blank=True, db_index=True)  # служебная метка: шаблон приказа, который программа заполняет сама
    filename = models.CharField(max_length=200, blank=True)
    content_type = models.CharField(max_length=100, blank=True)
    size = models.PositiveIntegerField(default=0)
    data = models.BinaryField(null=True, blank=True)
    uploaded_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["category", "title"]

    def __str__(self):
        return self.title

    @property
    def is_file(self):
        return bool(self.filename)

    @property
    def ext(self):
        return self.filename.rsplit(".", 1)[-1].upper() if "." in self.filename else _("Текст")

    @property
    def fillable(self):
        """Можно ли подставить данные сотрудника: текст и DOCX да, PDF и картинки нет."""
        return not self.is_file or self.filename.lower().endswith(".docx")


class Candidate(CompanyOwned):
    """Кандидат в подборе персонала. При приёме на работу связывается с карточкой сотрудника."""

    class Stage(models.TextChoices):
        NEW = "new", _("Новая заявка")
        CONTACTED = "contacted", _("Связались")
        SCREENING = "screening", _("Отбор")
        INTERVIEW = "interview", _("Собеседование")
        TRIAL = "trial", _("Пробный период")
        HIRED = "hired", _("Принят на работу")
        RESERVE = "reserve", _("Резерв")
        REJECTED = "rejected", _("Отказ")

    class Gender(models.TextChoices):
        FEMALE = "f", _("Женщина")
        MALE = "m", _("Мужчина")
        UNKNOWN = "", _("Не указан")

    ACTIVE = ["new", "contacted", "screening", "interview", "trial"]

    full_name = models.CharField(_("ФИО"), max_length=200)
    phone = models.CharField(_("Телефон"), max_length=40, blank=True)
    gender = models.CharField(_("Пол"), max_length=1, choices=Gender.choices, blank=True)
    age = models.PositiveSmallIntegerField(_("Возраст"), null=True, blank=True)
    position = models.ForeignKey(Position, null=True, blank=True, on_delete=models.SET_NULL, related_name="candidates", verbose_name=_("Должность"))
    branch = models.ForeignKey(Branch, null=True, blank=True, on_delete=models.SET_NULL, related_name="candidates", verbose_name=_("Филиал"))
    stage = models.CharField(_("Этап"), max_length=20, choices=Stage.choices, default=Stage.NEW)
    source = models.CharField(_("Источник"), max_length=100, blank=True)
    note = models.TextField(_("Заметки"), blank=True)
    next_contact = models.DateTimeField(_("Следующий контакт"), null=True, blank=True)
    employee = models.ForeignKey(Employee, null=True, blank=True, on_delete=models.SET_NULL, related_name="candidates")
    external_id = models.CharField(max_length=60, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["company", "stage"])]

    def __str__(self):
        return self.full_name

    @property
    def overdue(self):
        return bool(self.next_contact and self.stage in self.ACTIVE and self.next_contact < timezone.now())


class CandidateEvent(CompanyOwned):
    candidate = models.ForeignKey(Candidate, on_delete=models.CASCADE, related_name="events")
    user = models.ForeignKey(User, null=True, on_delete=models.SET_NULL)
    text = models.CharField(max_length=500)
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-at", "-id"]


class BizSettings(CompanyOwned):
    """Допущения для расчёта потерь в панели руководителя. Одна запись на компанию."""
    oncost_pct = models.PositiveSmallIntegerField(default=30)  # расходы на рабочее место сверх оклада: налоги, питание, форма, аренда
    work_days = models.PositiveSmallIntegerField(default=26)  # рабочих дней в месяце
    hire_cost = models.PositiveBigIntegerField(default=0)  # реклама вакансии и время рекрутера на одного принятого
    mentor_days = models.PositiveSmallIntegerField(default=10)  # дней наставника на обучение новичка
    ramp_pct = models.PositiveSmallIntegerField(default=50)  # на сколько процентов новичок недорабатывает в первый месяц
    offboard_cost = models.PositiveBigIntegerField(default=0)  # расчёт и документы при увольнении
    # Норма продавца в день (стандарт по сильным продавцам); 0 = не задано, блок не показывается
    norm_checks = models.PositiveSmallIntegerField(default=0)  # чеков в день
    norm_sales = models.PositiveBigIntegerField(default=0)  # продажи в день, сум
    norm_avg_check = models.PositiveBigIntegerField(default=0)  # средний чек, сум
    norm_upt = models.DecimalField(max_digits=4, decimal_places=1, default=0)  # единиц в чеке (UPT)
    norm_traffic = models.PositiveSmallIntegerField(default=0)  # посетителей на 1 продавца в день (для конверсии >=40%)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company"], name="uniq_bizsettings_company")]


class BizMonth(CompanyOwned):
    """Данные месяца, которых нет в кадровом учёте: выручка, маржа, неотработанные дни, план действий."""
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()
    revenue = models.PositiveBigIntegerField(null=True, blank=True)
    margin_pct = models.PositiveSmallIntegerField(null=True, blank=True)
    unworked_days = models.PositiveIntegerField(default=0)  # оплаченные, но не отработанные человеко-дни
    overtime_cost = models.PositiveBigIntegerField(default=0)  # переработки и штрафы
    plan = models.JSONField(default=list, blank=True)  # [{what, when, effect}]
    note = models.CharField(max_length=300, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "year", "month"], name="uniq_bizmonth")]


class BizFilial(CompanyOwned):
    """Продажи филиала за месяц — для эффективности в разрезе филиалов (выручка, валовая прибыль, чеки)."""
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()
    branch = models.ForeignKey(Branch, on_delete=models.CASCADE, related_name="biz_months")
    revenue = models.PositiveBigIntegerField(null=True, blank=True)  # чистая выручка (sof savdo)
    profit = models.PositiveBigIntegerField(null=True, blank=True)   # валовая прибыль (foyda)
    checks = models.PositiveIntegerField(null=True, blank=True)      # число чеков (покупок)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "year", "month", "branch"], name="uniq_bizfilial")]
