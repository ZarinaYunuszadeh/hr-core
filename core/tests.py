from datetime import date
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from .models import AuditLog, Branch, Company, Department, Employee, HRDocument, Position, StaffUnit, User


def make_company(slug, units=1):
    c = Company.objects.create(name=slug.title(), slug=slug)
    b = Branch.objects.create(company=c, name="Filial 1")
    b2 = Branch.objects.create(company=c, name="Filial 2")
    d = Department.objects.create(company=c, name="Savdo")
    p = Position.objects.create(company=c, name="Sotuvchi")
    u = StaffUnit.objects.create(company=c, branch=b, department=d, position=p, units=units)
    u2 = StaffUnit.objects.create(company=c, branch=b2, department=d, position=p, units=1)
    hr = User.objects.create_user(f"{slug}_hr", password="x", company=c, role=User.Role.HR)
    return c, u, u2, hr


def hire(c, unit, hr, name="Aliyeva", months=0):
    e = Employee.objects.create(company=c, personnel_no=f"T-{Employee.objects.filter(company=c).count() + 1}", last_name=name, first_name="A", status=Employee.Status.DISMISSED)
    doc = HRDocument(company=c, number=HRDocument.next_number(c), kind="hire", date=date(2026, 12, 1), employee=e, to_unit=unit, probation_months=months, author=hr)
    doc.post()
    e.refresh_from_db()
    return e


class DocumentRules(TestCase):
    def setUp(self):
        self.c, self.u, self.u2, self.hr = make_company("alfa", units=1)

    def test_hire_fills_unit_and_logs(self):
        e = hire(self.c, self.u, self.hr, months=3)
        self.assertEqual(e.status, Employee.Status.PROBATION)
        self.assertEqual(self.u.vacant, 0)
        self.assertEqual(AuditLog.objects.filter(company=self.c).count(), 1)

    def test_cannot_hire_into_full_unit(self):
        hire(self.c, self.u, self.hr)
        with self.assertRaises(ValidationError):
            hire(self.c, self.u, self.hr, name="Valiyeva")

    def test_probation_limit(self):
        with self.assertRaises(ValidationError):
            hire(self.c, self.u, self.hr, months=4)

    def test_transfer_and_dismiss_free_units(self):
        e = hire(self.c, self.u, self.hr)
        HRDocument(company=self.c, number=HRDocument.next_number(self.c), kind="transfer", employee=e, to_unit=self.u2, author=self.hr).post()
        self.assertEqual((self.u.vacant, self.u2.vacant), (1, 0))
        HRDocument(company=self.c, number=HRDocument.next_number(self.c), kind="dismissal", employee=e, reason="O‘z xohishi", author=self.hr).post()
        self.assertEqual(self.u2.vacant, 1)
        with self.assertRaises(ValidationError):
            HRDocument(company=self.c, number=HRDocument.next_number(self.c), kind="dismissal", employee=e, author=self.hr).post()

    def test_document_cannot_be_posted_twice(self):
        e = hire(self.c, self.u, self.hr)
        with self.assertRaises(ValidationError):
            e.documents.first().post()

    def test_cannot_use_other_company_unit(self):
        c2, u_b, _, hr2 = make_company("beta")
        e = Employee.objects.create(company=self.c, personnel_no="T-9", last_name="X", first_name="Y", status=Employee.Status.DISMISSED)
        with self.assertRaises(ValidationError):
            HRDocument(company=self.c, number="KH-9", kind="hire", employee=e, to_unit=u_b, author=self.hr).post()


class TenantIsolation(TestCase):
    def setUp(self):
        self.a, self.ua, self.ua2, self.hra = make_company("alfa", units=3)
        self.b, self.ub, _, self.hrb = make_company("beta", units=3)
        self.ea = hire(self.a, self.ua, self.hra, name="AlfaXodim")
        self.ea2 = hire(self.a, self.ua2, self.hra, name="AlfaIkkinchi")
        self.eb = hire(self.b, self.ub, self.hrb, name="BetaXodim")

    def test_login_required(self):
        self.assertEqual(self.client.get(reverse("employees")).status_code, 302)

    def test_hr_sees_only_own_company(self):
        self.client.force_login(self.hra)
        html = self.client.get(reverse("employees")).content.decode()
        self.assertIn("AlfaXodim", html)
        self.assertNotIn("BetaXodim", html)
        self.assertEqual(self.client.get(reverse("employee", args=[self.eb.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("dismiss", args=[self.eb.pk])).status_code, 404)
        self.assertNotIn("BetaXodim", self.client.get(reverse("documents")).content.decode())

    def test_hire_form_offers_only_own_units(self):
        self.client.force_login(self.hra)
        r = self.client.post(reverse("hire"), {"last_name": "Yangi", "first_name": "X", "unit": self.ub.pk, "date": "2026-12-26", "probation_months": 0})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(Employee.objects.filter(last_name="Yangi").exists())

    def test_hire_view_creates_employee(self):
        self.client.force_login(self.hra)
        r = self.client.post(reverse("hire"), {"last_name": "Yangi", "first_name": "X", "unit": self.ua.pk, "date": "2026-12-26", "probation_months": 3})
        e = Employee.objects.get(last_name="Yangi")
        self.assertRedirects(r, reverse("employee", args=[e.pk]))
        self.assertEqual((e.company, e.status, e.unit), (self.a, "probation", self.ua))

    def test_branch_manager_sees_only_own_branch(self):
        m = User.objects.create_user("m", password="x", company=self.a, role=User.Role.BRANCH_MANAGER, branch=self.ua.branch)
        self.client.force_login(m)
        html = self.client.get(reverse("employees")).content.decode()
        self.assertIn("AlfaXodim", html)
        self.assertNotIn("AlfaIkkinchi", html)
        self.assertEqual(self.client.get(reverse("hire")).status_code, 403)
        self.assertEqual(self.client.get(reverse("audit")).status_code, 403)

    def test_employee_sees_only_self(self):
        w = User.objects.create_user("w", password="x", company=self.a, role=User.Role.EMPLOYEE, employee=self.ea)
        self.client.force_login(w)
        self.assertRedirects(self.client.get(reverse("home")), reverse("employee", args=[self.ea.pk]))
        self.assertEqual(self.client.get(reverse("employee", args=[self.ea2.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("dismiss", args=[self.ea.pk])).status_code, 403)

    def test_user_without_company_is_refused(self):
        u = User.objects.create_user("nobody", password="x")
        self.client.force_login(u)
        self.assertEqual(self.client.get(reverse("employees")).status_code, 403)


class Pages(TestCase):
    def test_all_pages_open_for_hr(self):
        c, u, u2, hr = make_company("alfa", units=2)
        boss = Position.objects.create(company=c, name="Boshliq")
        top = StaffUnit.objects.create(company=c, branch=u.branch, department=u.department, position=boss, units=1)
        u.reports_to = boss
        u.save()
        e = hire(c, u, hr)
        self.client.force_login(hr)
        for name, args in [("home", []), ("employees", []), ("employee", [e.pk]), ("employee_edit", [e.pk]), ("hire", []), ("move", [e.pk]), ("dismiss", [e.pk]), ("staff", []), ("position", [u.pk]), ("position_edit", [u.pk]), ("structure", []), ("documents", []), ("document", [e.documents.first().pk]), ("document_print", [e.documents.first().pk, "order"]), ("document_print", [e.documents.first().pk, "application"]), ("workplace", []), ("archive", []), ("reports", []), ("audit", []), ("planned", ["learning"])]:
            self.assertEqual(self.client.get(reverse(name, args=args)).status_code, 200, name)
        self.assertEqual(self.client.get(reverse("planned", args=["nope"])).status_code, 404)
        html = self.client.get(reverse("structure")).content.decode()
        self.assertLess(html.index("Boshliq"), html.index("Sotuvchi"))

    def test_edit_is_hr_only_and_scoped(self):
        c, u, u2, hr = make_company("alfa")
        c2, ub, _, hr2 = make_company("beta")
        e = hire(c, u, hr)
        self.client.force_login(hr2)
        self.assertEqual(self.client.post(reverse("employee_edit", args=[e.pk]), {"phone": "1"}).status_code, 404)
        self.client.force_login(hr)
        self.client.post(reverse("employee_edit", args=[e.pk]), {"phone": "+998 90"})
        e.refresh_from_db()
        self.assertEqual(e.phone, "+998 90")


class Login(TestCase):
    def test_login_tolerates_spaces_and_case(self):
        c, u, u2, hr = make_company("alfa")
        hr.set_password("Abc+/=123")
        hr.save()
        for name, pw, ok in [("alfa_hr", "Abc+/=123", True), (" Alfa_HR ", " Abc+/=123\n", True), ("alfa_hr", "wrong", False)]:
            self.client.logout()
            r = self.client.post(reverse("login"), {"username": name, "password": pw})
            self.assertEqual(r.status_code, 302 if ok else 200, name)


class ListsAndProfiles(TestCase):
    def setUp(self):
        self.c, self.u, self.u2, self.hr = make_company("alfa", units=3)
        hire(self.c, self.u, self.hr, name="Yakubova")
        hire(self.c, self.u, self.hr, name="Abdullayeva")
        self.client.force_login(self.hr)

    def test_sorting(self):
        asc = self.client.get(reverse("employees") + "?sort=name&dir=asc").content.decode()
        desc = self.client.get(reverse("employees") + "?sort=name&dir=desc").content.decode()
        self.assertLess(asc.index("Abdullayeva"), asc.index("Yakubova"))
        self.assertLess(desc.index("Yakubova"), desc.index("Abdullayeva"))
        self.assertEqual(self.client.get(reverse("employees") + "?sort=bogus").status_code, 200)

    def test_position_profile_edit_and_isolation(self):
        self.client.post(reverse("position_edit", args=[self.u.pk]), {"purpose": "Maqsad", "duties": "Birinchi\nIkkinchi", "requirements": ""})
        html = self.client.get(reverse("position", args=[self.u.pk])).content.decode()
        self.assertIn("Maqsad", html)
        self.assertIn("<li>Ikkinchi</li>", html)
        c2, ub, _, hr2 = make_company("beta")
        self.assertEqual(self.client.get(reverse("position", args=[ub.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("position_edit", args=[ub.pk]), {"purpose": "x"}).status_code, 404)


from unittest import mock
from django.core.files.uploadedfile import SimpleUploadedFile
from . import ai
from .models import Attachment


class FilesAndPrint(TestCase):
    def setUp(self):
        self.a, self.ua, self.ua2, self.hra = make_company("alfa", units=3)
        self.b, self.ub, _, self.hrb = make_company("beta", units=3)
        self.ea = hire(self.a, self.ua, self.hra, name="AlfaXodim", months=2)
        self.ea2 = hire(self.a, self.ua2, self.hra, name="AlfaIkkinchi")
        self.da = self.ea.documents.first()
        self.client.force_login(self.hra)

    def upload(self, name="buyruq.pdf", body=b"%PDF-1.4 test"):
        return self.client.post(reverse("document", args=[self.da.pk]), {"title": "Imzolangan buyruq", "file": SimpleUploadedFile(name, body)})

    def test_upload_download_and_isolation(self):
        self.assertRedirects(self.upload(), reverse("document", args=[self.da.pk]))
        att = Attachment.objects.get()
        self.assertEqual((att.company, att.content_type, att.employee), (self.a, "application/pdf", self.ea))
        r = self.client.get(reverse("file", args=[att.pk]))
        self.assertEqual((r.status_code, r.content, r["X-Content-Type-Options"]), (200, b"%PDF-1.4 test", "nosniff"))
        self.assertIn("Imzolangan buyruq", self.client.get(reverse("archive")).content.decode())
        self.client.force_login(self.hrb)
        self.assertEqual(self.client.get(reverse("file", args=[att.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("document", args=[self.da.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("document_print", args=[self.da.pk, "order"])).status_code, 404)
        self.assertNotIn("Imzolangan buyruq", self.client.get(reverse("archive")).content.decode())

    def test_bad_type_and_size_rejected(self):
        self.assertEqual(self.upload("virus.exe").status_code, 200)
        self.assertEqual(self.upload("page.html", b"<script>").status_code, 200)
        self.assertEqual(self.upload("big.pdf", b"x" * (Attachment.MAX_SIZE + 1)).status_code, 200)
        self.assertEqual(Attachment.objects.count(), 0)

    def test_only_hr_uploads_and_manager_scope(self):
        m = User.objects.create_user("m", password="x", company=self.a, role=User.Role.BRANCH_MANAGER, branch=self.ua.branch)
        self.upload()
        other = Attachment.objects.create(company=self.a, document=self.ea2.documents.first(), employee=self.ea2, title="Boshqa filial", filename="b.pdf", content_type="application/pdf", size=1, data=b"1")
        mine = Attachment.objects.exclude(pk=other.pk).get()
        self.client.force_login(m)
        self.assertEqual(self.upload().status_code, 403)
        self.assertEqual(self.client.get(reverse("file", args=[mine.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("file", args=[other.pk])).status_code, 404)

    def test_print_forms_filled_from_document(self):
        html = self.client.get(reverse("document_print", args=[self.da.pk, "order"])).content.decode()
        for part in ("AlfaXodim", self.da.number, "Sotuvchi", "2 мес"):
            self.assertIn(part, html)
        self.assertIn("ЗАЯВЛЕНИЕ", self.client.get(reverse("document_print", args=[self.da.pk, "application"])).content.decode())
        self.assertEqual(self.client.get(reverse("document_print", args=[self.da.pk, "other"])).status_code, 404)

    def test_journal_newest_first(self):
        html = self.client.get(reverse("workplace")).content.decode()
        self.assertLess(html.index(self.ea2.documents.first().number), html.index(self.da.number))

    def test_journal_filter_no_file(self):
        self.upload()
        html = self.client.get(reverse("documents") + "?files=0").content.decode()
        self.assertNotIn(self.da.number + "</a>", html)
        self.assertIn(self.ea2.documents.first().number, html)


class Assistant(TestCase):
    def setUp(self):
        self.a, self.ua, self.ua2, self.hra = make_company("alfa", units=3)
        self.b, self.ub, _, self.hrb = make_company("beta", units=3)
        e = hire(self.a, self.ua, self.hra, name="AlfaXodim")
        e.phone = "+998 90 111 22 33"
        e.save()
        hire(self.b, self.ub, self.hrb, name="BetaXodim")
        self.client.force_login(self.hra)

    def test_without_key_says_not_connected(self):
        with mock.patch.dict("os.environ", {}, clear=False):
            import os
            os.environ.pop("ANTHROPIC_API_KEY", None)
            html = self.client.post(reverse("workplace"), {"q": "Salom"}).content.decode()
        self.assertIn("не подключён", html)

    def test_context_is_scoped_and_has_no_phone(self):
        ctx = ai.build_context(self.hra)
        self.assertIn("AlfaXodim", ctx)
        self.assertNotIn("BetaXodim", ctx)
        self.assertNotIn("111 22 33", ctx)

    def test_answer_shown_and_logged(self):
        with mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": "k"}), mock.patch("core.ai.call_api", return_value="Javob [Из программы]") as m:
            html = self.client.post(reverse("workplace"), {"q": "Kim sinovda?"}).content.decode()
        self.assertIn("Javob [Из программы]", html)
        self.assertIn("AlfaXodim", m.call_args[0][0])
        self.assertTrue(AuditLog.objects.filter(action="ai", company=self.a).exists())

    def test_api_failure_is_friendly(self):
        with mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": "k"}), mock.patch("core.ai.call_api", side_effect=OSError("down")):
            r = self.client.post(reverse("workplace"), {"q": "Salom"})
        self.assertEqual(r.status_code, 200)
        self.assertIn("не отвечает", r.content.decode())
