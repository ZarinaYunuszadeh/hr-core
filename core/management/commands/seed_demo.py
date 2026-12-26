"""Демо-компания: все имена и цифры вымышлены."""
from datetime import date
from django.core.management.base import BaseCommand
from core.models import Branch, Company, Department, Employee, HRDocument, Position, StaffUnit, User, Template

DIR, MGR, SUP = "Директор", "Управляющий магазином", "Старший продавец"
PLAN = [("Офис", "Руководство", [(DIR, 1, None), ("HR-менеджер", 1, DIR), ("Бухгалтер", 1, DIR)]),
        ("Центральный магазин", "Продажи", [(MGR, 1, DIR), (SUP, 1, MGR), ("Кассир", 2, SUP), ("Продавец-консультант", 6, SUP)]),
        ("Филиал «Город»", "Продажи", [(MGR, 1, DIR), (SUP, 1, MGR), ("Кассир", 1, SUP), ("Продавец-консультант", 4, SUP)]),
        ("Склад", "Склад", [("Заведующий складом", 1, DIR), ("Кладовщик", 2, "Заведующий складом")])]
LAST = ["Рахимова", "Шарипова", "Назарова", "Эргашева", "Хамидова", "Салимова", "Олимова", "Усмонова"]
FIRST = ["Дилноза", "Мадина", "Севара", "Нигора", "Гулноза", "Шахло", "Феруза", "Зилола", "Нодира", "Камола", "Малика", "Умида", "Лайло", "Мохира", "Барно", "Саида", "Ирода", "Юлдуз", "Мунира", "Лола", "Шоира", "Чарос"]
TEMPLATES = [
    ("Заявление о приёме на работу", "application", "> Руководителю {Компания}\n> от {ФИО}\n\n# ЗАЯВЛЕНИЕ\n\nПрошу принять меня на работу на должность «{Должность}», {Филиал}, с {Дата}.\n\n\nДата {Дата}                                        Подпись __________"),
    ("Заявление на отпуск", "application", "> Руководителю {Компания}\n> от {ФИО},\n> {Должность}, {Филиал}\n\n# ЗАЯВЛЕНИЕ\n\nПрошу предоставить мне отпуск с __________ по __________ на __________ календарных дней.\n\n\nДата {Дата}                                        Подпись __________"),
    ("Заявление об увольнении", "application", "> Руководителю {Компания}\n> от {ФИО},\n> {Должность}, {Филиал}\n\n# ЗАЯВЛЕНИЕ\n\nПрошу прекратить трудовой договор со мной. Последний рабочий день: __________.\n\n\nДата {Дата}                                        Подпись __________"),
    ("Объяснительная", "reference", "> Руководителю {Компания}\n> от {ФИО},\n> {Должность}, {Филиал}\n\n# ОБЪЯСНИТЕЛЬНАЯ\n\n____________________________________________________________\n____________________________________________________________\n____________________________________________________________\n\n\nДата {Дата}                                        Подпись __________"),
    ("Справка с места работы", "reference", "{Компания}\n\n# СПРАВКА № {Номер}\n\n{Дата}\n\nДана {ФИО} в том, что он(а) работает в {Компания} в должности «{Должность}», {Филиал}, с {Дата приёма}.\n\nСправка выдана для предъявления по месту требования.\n\n\nРуководитель __________"),
]

PROFILES = {
    "Продавец-консультант": ("Помочь покупателю выбрать товар и проводить его довольным, выполняя план продаж магазина.",
                             ["Встретить покупателя и выяснить потребность", "Рассказать о товаре: выгода, преимущество, характеристика", "Помочь с примеркой и предложить дополнение", "Поддерживать порядок в своей зоне"],
                             ["Вежливость и грамотная речь", "Готовность работать по сменам", "Опыт не обязателен"]),
    "Кассир": ("Быстро и точно рассчитать покупателя и сохранить кассу без расхождений.",
               ["Открытие и закрытие кассы", "Оформление покупки в кассовой системе", "Сверка кассы в конце смены"],
               ["Внимательность и честность", "Уверенный пользователь компьютера"]),
}
VACANT = {"Продавец-консультант": 1, "Кладовщик": 1}


class Command(BaseCommand):
    help = "Создаёт демо-компанию и пользователей"

    def add_arguments(self, p):
        p.add_argument("--slug", default="demo")
        p.add_argument("--name", default="Демо Ритейл")
        p.add_argument("--password", required=True)

    def handle(self, slug, name, password, **kw):
        c, _ = Company.objects.get_or_create(slug=slug, defaults={"name": name})
        hr = User.objects.filter(username=f"{slug}_hr").first() or User.objects.create_user(f"{slug}_hr", password=password, company=c, role=User.Role.HR, first_name="HR", last_name="менеджер")
        i = 0
        for bname, dname, rows in PLAN:
            b, _ = Branch.objects.get_or_create(company=c, name=bname)
            d, _ = Department.objects.get_or_create(company=c, name=dname)
            for pname, n, boss in rows:
                p, _ = Position.objects.get_or_create(company=c, name=pname)
                bp = Position.objects.get_or_create(company=c, name=boss)[0] if boss else None
                u, made = StaffUnit.objects.get_or_create(company=c, branch=b, department=d, position=p, defaults={"units": n, "reports_to": bp})
                if not made:
                    continue
                for k in range(n - VACANT.get(pname, 0)):
                    recent = pname == "Продавец-консультант" and k == 0
                    e = Employee.objects.create(company=c, personnel_no=f"Т-{i + 1:04d}", last_name=LAST[(i * 3) % 8], first_name=FIRST[i % 22], status=Employee.Status.DISMISSED)
                    HRDocument(company=c, number=HRDocument.next_number(c), kind="hire", date=date(2026, 12, 14) if recent else date(2025, 1 + i % 12, 1 + (i * 5) % 27), employee=e, to_unit=u, probation_months=3 if recent else 0, author=hr).post()
                    i += 1
        for pname, (purpose, duties, reqs) in PROFILES.items():
            pos = Position.objects.filter(company=c, name=pname).first()
            if pos and not pos.purpose:
                pos.purpose, pos.duties, pos.requirements = purpose, "\n".join(duties), "\n".join(reqs)
                pos.save()
        if not Template.objects.filter(company=c).exists():
            for title, cat, body in TEMPLATES:
                Template.objects.create(company=c, title=title, category=cat, body=body)
        mb = Branch.objects.get(company=c, name="Филиал «Город»")
        if not User.objects.filter(username=f"{slug}_manager").exists():
            User.objects.create_user(f"{slug}_manager", password=password, company=c, role=User.Role.BRANCH_MANAGER, branch=mb)
        # Пароль при каждом запуске приводится к значению из переменной окружения
        for u in User.objects.filter(username__in=[f"{slug}_hr", f"{slug}_manager"]):
            if not u.check_password(password):  # не меняем без нужды: смена пароля завершает открытые сеансы
                u.set_password(password)
                u.save(update_fields=["password"])
        # Пустая компания для знакомства с мастером «Быстрый старт»
        if slug == "demo":
            c2, _ = Company.objects.get_or_create(slug="start", defaults={"name": "Новая компания"})
            su = User.objects.filter(username="start_hr").first() or User.objects.create_user("start_hr", password=password, company=c2, role=User.Role.HR, first_name="HR", last_name="менеджер")
            if not su.check_password(password):
                su.set_password(password)
                su.save(update_fields=["password"])
            if not Template.objects.filter(company=c2).exists():
                for title, cat, body in TEMPLATES:
                    Template.objects.create(company=c2, title=title, category=cat, body=body)
        self.stdout.write(f"{c.name}: {Employee.objects.filter(company=c).count()} сотрудников; логины: {slug}_hr, {slug}_manager")
