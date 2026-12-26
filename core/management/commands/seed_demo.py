"""Namuna kompaniya: hamma ism va raqam o‘ylab topilgan."""
from datetime import date
from django.core.management.base import BaseCommand
from core.models import Branch, Company, Department, Employee, HRDocument, Position, StaffUnit, User

PLAN = [("Markaziy do‘kon", "Savdo", [("Do‘kon menejeri", 1, None), ("Kassir", 2, "Do‘kon menejeri"), ("Sotuvchi", 6, "Do‘kon menejeri")]),
        ("Shahar filiali", "Savdo", [("Do‘kon menejeri", 1, None), ("Kassir", 1, "Do‘kon menejeri"), ("Sotuvchi", 4, "Do‘kon menejeri")]),
        ("Ofis", "Boshqaruv", [("Direktor", 1, None), ("HR menejer", 1, "Direktor"), ("Buxgalter", 1, "Direktor")])]
LAST = ["Rahimova", "Sharipova", "Nazarova", "Ergasheva", "Hamidova", "Salimova", "Olimova", "Usmonova"]
FIRST = ["Dilnoza", "Madina", "Sevara", "Nigora", "Gulnoza", "Shahlo", "Feruza", "Zilola", "Nodira", "Kamola", "Malika", "Umida", "Laylo", "Mohira", "Barno", "Saida"]


class Command(BaseCommand):
    help = "Namuna kompaniya va foydalanuvchilarni yaratadi"

    def add_arguments(self, p):
        p.add_argument("--slug", default="namuna")
        p.add_argument("--name", default="Namuna Savdo")
        p.add_argument("--color", default="#1F3A5F")
        p.add_argument("--password", required=True)

    def handle(self, slug, name, color, password, **kw):
        c, _ = Company.objects.get_or_create(slug=slug, defaults={"name": name, "brand_color": color})
        hr = User.objects.filter(username=f"{slug}_hr").first() or User.objects.create_user(f"{slug}_hr", password=password, company=c, role=User.Role.HR, first_name="HR", last_name="menejer")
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
                for k in range(n - (1 if pname in ("Sotuvchi", "Kassir") and n > 1 else 0)):
                    e = Employee.objects.create(company=c, personnel_no=f"T-{i + 1:04d}", last_name=LAST[(i * 3) % 8], first_name=FIRST[i % 16], status=Employee.Status.DISMISSED)
                    HRDocument(company=c, number=HRDocument.next_number(c), kind="hire", date=date(2025, 1 + i % 12, 1 + (i * 5) % 27), employee=e, to_unit=u, author=hr).post()
                    i += 1
        mgr_branch = Branch.objects.get(company=c, name="Shahar filiali")
        if not User.objects.filter(username=f"{slug}_menejer").exists():
            User.objects.create_user(f"{slug}_menejer", password=password, company=c, role=User.Role.BRANCH_MANAGER, branch=mgr_branch)
        # Parol har ishga tushirishda muhit o‘zgaruvchisidagi qiymatga tenglashtiriladi
        for u in User.objects.filter(username__in=[f"{slug}_hr", f"{slug}_menejer"]):
            u.set_password(password)
            u.save(update_fields=["password"])
        self.stdout.write(f"{c.name}: {Employee.objects.filter(company=c).count()} xodim; loginlar: {slug}_hr, {slug}_menejer")
