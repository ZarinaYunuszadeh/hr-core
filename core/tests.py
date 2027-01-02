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
        r = self.client.post(reverse("hire"), {"last_name": "Yangi", "first_name": "X", "unit": self.ub.pk, "date": "2026-12-26", "probation": "0"})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(Employee.objects.filter(last_name="Yangi").exists())

    def test_hire_view_creates_employee(self):
        self.client.force_login(self.hra)
        r = self.client.post(reverse("hire"), {"last_name": "Yangi", "first_name": "X", "unit": self.ua.pk, "date": "2026-12-26", "probation": "3d"})
        e = Employee.objects.get(last_name="Yangi")
        self.assertRedirects(r, reverse("document", args=[e.documents.get().pk]))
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
        for name, args in [("home", []), ("employees", []), ("employee", [e.pk]), ("employee_edit", [e.pk]), ("hire", []), ("move", [e.pk]), ("dismiss", [e.pk]), ("staff", []), ("position", [u.pk]), ("position_edit", [u.pk]), ("structure", []), ("documents", []), ("document", [e.documents.first().pk]), ("document_print", [e.documents.first().pk, "order"]), ("document_print", [e.documents.first().pk, "application"]), ("workplace", []), ("archive", []), ("assistant", []), ("tpls", []), ("tpl_upload", []), ("tpl_new", []), ("unit_add", []), ("setup", []), ("data_import", []), ("recruiting", []), ("candidates", []), ("candidate_new", []), ("reports", []), ("audit", []), ("planned", ["learning"])]:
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
        self.client.post(reverse("employee_edit", args=[e.pk]), {"phone": "+998 90 123 45 67"})
        e.refresh_from_db()
        self.assertEqual(e.phone, "+998 90 123 45 67")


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
            html = self.client.post(reverse("assistant"), {"q": "Salom"}).content.decode()
        self.assertIn("не подключён", html)

    def test_context_is_scoped_and_has_no_phone(self):
        ctx = ai.build_context(self.hra)
        self.assertIn("AlfaXodim", ctx)
        self.assertNotIn("BetaXodim", ctx)
        self.assertNotIn("111 22 33", ctx)

    def test_answer_shown_and_logged(self):
        with mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": "k"}), mock.patch("core.ai.call_api", return_value="Javob [Из программы]") as m:
            html = self.client.post(reverse("assistant"), {"q": "Kim sinovda?"}).content.decode()
        self.assertIn("Javob [Из программы]", html)
        self.assertIn("AlfaXodim", m.call_args[0][0])
        self.assertTrue(AuditLog.objects.filter(action="ai", company=self.a).exists())

    def test_api_failure_is_friendly(self):
        with mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": "k"}), mock.patch("core.ai.call_api", side_effect=OSError("down")):
            r = self.client.post(reverse("assistant"), {"q": "Salom"})
        self.assertEqual(r.status_code, 200)
        self.assertIn("не отвечает", r.content.decode())


import io
import zipfile
from . import docfill
from .models import Template


def make_docx(body_xml):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", '<w:document xmlns:w="x"><w:body>' + body_xml + "</w:body></w:document>")
    return b.getvalue()


class Templates(TestCase):
    def setUp(self):
        self.a, self.ua, self.ua2, self.hra = make_company("alfa", units=3)
        self.b, self.ub, _, self.hrb = make_company("beta", units=3)
        self.ea = hire(self.a, self.ua, self.hra, name="AlfaXodim")
        self.ea2 = hire(self.a, self.ua2, self.hra, name="AlfaIkkinchi")
        self.eb = hire(self.b, self.ub, self.hrb, name="BetaXodim")
        self.client.force_login(self.hra)
        self.t = Template.objects.create(company=self.a, title="Ariza", category="application", body="> от {ФИО}\n# ЗАЯВЛЕНИЕ\nДолжность: {должность}, принят {Дата приема}. Тел: {Телефон}. {Неизвестно}")

    def test_fill_text_fields(self):
        v = docfill.values_for(self.a, self.ea, date(2026, 12, 26), "7")
        out = docfill.fill_text("{ФИО}|{ дата приема }|{Дата}|{Номер}|{Телефон}|{Чужое}", v)
        self.assertEqual(out, f"{self.ea.full_name}|01.12.2026|26.12.2026|7|{docfill.BLANK}|{{Чужое}}")

    def test_create_text_document_for_print(self):
        html = self.client.post(reverse("tpl_fill", args=[self.t.pk]), {"employee": self.ea.pk, "date": "2026-12-26"}).content.decode()
        for part in ("AlfaXodim", "Sotuvchi", "01.12.2026", "<h1>ЗАЯВЛЕНИЕ</h1>", "window.print()", "{Неизвестно}"):
            self.assertIn(part, html)
        self.assertTrue(AuditLog.objects.filter(action="create_doc", company=self.a).exists())
        blank = self.client.post(reverse("tpl_fill", args=[self.t.pk]), {}).content.decode()
        self.assertIn("от " + docfill.BLANK, blank)

    def test_text_template_escapes_html(self):
        self.t.body = "<script>alert(1)</script> {ФИО}"
        self.t.save()
        html = self.client.post(reverse("tpl_fill", args=[self.t.pk]), {"employee": self.ea.pk}).content.decode()
        self.assertNotIn("<script>alert", html)

    def test_docx_filled_even_when_field_split_between_runs(self):
        xml = '<w:p><w:r><w:t>Принять {Ф</w:t></w:r><w:r><w:rPr><w:b/></w:rPr><w:t>ИО} на </w:t></w:r><w:r><w:t xml:space="preserve">{Должность} &amp; Ко</w:t></w:r></w:p><w:p><w:pPr/><w:r><w:t>Без полей</w:t></w:r><w:r><w:tab/></w:r></w:p>'
        r = self.client.post(reverse("tpl_upload"), {"title": "Buyruq", "category": "order", "file": SimpleUploadedFile("buyruq.docx", make_docx(xml))})
        self.assertRedirects(r, reverse("tpls"))
        t = Template.objects.get(title="Buyruq")
        r = self.client.post(reverse("tpl_fill", args=[t.pk]), {"employee": self.ea.pk})
        self.assertIn("attachment", r["Content-Disposition"])
        doc = zipfile.ZipFile(io.BytesIO(r.content)).read("word/document.xml").decode()
        self.assertIn(f"Принять {self.ea.full_name} на Sotuvchi &amp; Ко", doc)
        self.assertIn("<w:t>Без полей</w:t>", doc)
        self.assertIn("<w:tab/>", doc)
        self.assertEqual(zipfile.ZipFile(io.BytesIO(r.content)).read("[Content_Types].xml"), b"<Types/>")

    def test_pdf_template_opens_as_is(self):
        self.client.post(reverse("tpl_upload"), {"title": "Blank", "category": "other", "file": SimpleUploadedFile("blank.pdf", b"%PDF-1.4 x")})
        t = Template.objects.get(title="Blank")
        self.assertRedirects(self.client.get(reverse("tpl_fill", args=[t.pk])), reverse("tpl_file", args=[t.pk]), fetch_redirect_response=False)
        r = self.client.get(reverse("tpl_file", args=[t.pk]))
        self.assertEqual((r.content, r["X-Content-Type-Options"]), (b"%PDF-1.4 x", "nosniff"))
        self.assertIn("inline", r["Content-Disposition"])
        self.assertEqual(self.client.post(reverse("tpl_upload"), {"title": "Bad", "category": "other", "file": SimpleUploadedFile("x.exe", b"MZ")}).status_code, 200)
        self.assertFalse(Template.objects.filter(title="Bad").exists())

    def test_isolation_between_companies(self):
        self.client.force_login(self.hrb)
        self.assertNotIn("Ariza", self.client.get(reverse("tpls")).content.decode())
        for name in ("tpl_fill", "tpl_edit", "tpl_delete"):
            self.assertEqual(self.client.get(reverse(name, args=[self.t.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("tpl_delete", args=[self.t.pk])).status_code, 404)
        self.client.force_login(self.hra)
        r = self.client.post(reverse("tpl_fill", args=[self.t.pk]), {"employee": self.eb.pk})
        self.assertNotIn("BetaXodim", r.content.decode())

    def test_manager_reads_but_cannot_change(self):
        m = User.objects.create_user("m", password="x", company=self.a, role=User.Role.BRANCH_MANAGER, branch=self.ua.branch)
        self.client.force_login(m)
        self.assertIn("Ariza", self.client.get(reverse("tpls")).content.decode())
        self.assertIn("AlfaXodim", self.client.post(reverse("tpl_fill", args=[self.t.pk]), {"employee": self.ea.pk}).content.decode())
        self.assertNotIn("AlfaIkkinchi", self.client.post(reverse("tpl_fill", args=[self.t.pk]), {"employee": self.ea2.pk}).content.decode())
        for name, args in (("tpl_upload", []), ("tpl_new", []), ("tpl_edit", [self.t.pk]), ("tpl_delete", [self.t.pk])):
            self.assertEqual(self.client.get(reverse(name, args=args)).status_code, 403)

    def test_create_edit_delete(self):
        self.client.post(reverse("tpl_new"), {"title": "Yangi", "category": "reference", "body": "Matn {ФИО}"})
        t = Template.objects.get(title="Yangi")
        self.client.post(reverse("tpl_edit", args=[t.pk]), {"title": "Yangi 2", "category": "reference", "body": "Boshqa"})
        t.refresh_from_db()
        self.assertEqual((t.title, t.body), ("Yangi 2", "Boshqa"))
        self.assertEqual(self.client.get(reverse("tpl_delete", args=[t.pk])).status_code, 200)
        self.assertTrue(Template.objects.filter(pk=t.pk).exists())
        self.client.post(reverse("tpl_delete", args=[t.pk]))
        self.assertFalse(Template.objects.filter(pk=t.pk).exists())

    def test_workplace_has_no_ai_and_menu_has_assistant(self):
        html = self.client.get(reverse("workplace")).content.decode()
        self.assertNotIn("Спросить", html)
        self.assertIn("Ariza", html)
        self.assertIn(reverse("assistant"), html)


class OrgAndSetup(TestCase):
    def setUp(self):
        self.a, self.ua, self.ua2, self.hra = make_company("alfa", units=2)
        self.b, self.ub, _, self.hrb = make_company("beta", units=2)
        self.client.force_login(self.hra)

    def test_chart_shows_boxes_and_vacancies(self):
        hire(self.a, self.ua, self.hra, name="AlfaXodim")
        html = self.client.get(reverse("structure")).content.decode()
        self.assertIn('class="org"', html)
        self.assertIn("1 из 2 · вакансий 1", html)
        self.assertIn("AlfaXodim A", html)
        lst = self.client.get(reverse("structure") + "?view=list").content.decode()
        for part in ('class="olist"', "Filial 1", "Кому подчиняется", "AlfaXodim A.", "первый руководитель"):
            self.assertIn(part, lst)

    def test_add_subordinate_and_edit_units(self):
        r = self.client.get(reverse("unit_add") + f"?parent={self.ua.pk}")
        self.assertIn('<option value="Sotuvchi" selected>', r.content.decode())
        r = self.client.post(reverse("unit_add"), {"position": "__new__", "position_new": "Stajyor", "branch": "Filial 1", "department": "Savdo", "units": 3, "reports_to": "Sotuvchi"})
        self.assertRedirects(r, reverse("structure"))
        unit = StaffUnit.objects.get(company=self.a, position__name="Stajyor")
        self.assertEqual((unit.branch, unit.units, unit.reports_to), (self.ua.branch, 3, self.ua.position))
        self.assertEqual(Branch.objects.filter(company=self.a).count(), 2)
        self.assertEqual(self.client.post(reverse("unit_add"), {"position": "__new__", "position_new": "stajyor", "branch": "Filial 1", "department": "Savdo", "units": 1}).status_code, 200)
        e1, e2 = hire(self.a, unit, self.hra, name="B1"), hire(self.a, unit, self.hra, name="B2")
        base = {"position": "Stajyor", "branch": "Filial 1", "department": "Savdo"}
        r = self.client.post(reverse("unit_edit", args=[unit.pk]), {**base, "units": 1, "reports_to": "Sotuvchi"})
        self.assertEqual(r.status_code, 200)
        self.client.post(reverse("unit_edit", args=[unit.pk]), {**base, "units": 5, "reports_to": ""})
        unit.refresh_from_db()
        self.assertEqual((unit.units, unit.reports_to), (5, None))

    def test_delete_only_unused_unit(self):
        hire(self.a, self.ua, self.hra)
        self.client.post(reverse("unit_delete", args=[self.ua.pk]))
        self.assertTrue(StaffUnit.objects.filter(pk=self.ua.pk).exists())
        self.client.post(reverse("unit_delete", args=[self.ua2.pk]))
        self.assertFalse(StaffUnit.objects.filter(pk=self.ua2.pk).exists())

    def test_structure_changes_are_hr_only_and_scoped(self):
        for name, args in (("unit_edit", [self.ub.pk]), ("unit_delete", [self.ub.pk])):
            self.assertEqual(self.client.get(reverse(name, args=args)).status_code, 404)
        m = User.objects.create_user("m", password="x", company=self.a, role=User.Role.BRANCH_MANAGER, branch=self.ua.branch)
        self.client.force_login(m)
        for name, args in (("unit_add", []), ("unit_edit", [self.ua.pk]), ("unit_delete", [self.ua.pk]), ("setup", [])):
            self.assertEqual(self.client.get(reverse(name, args=args)).status_code, 403)

    def test_setup_builds_structure_for_empty_company(self):
        r = self.client.post(reverse("setup"), {"company": "Yangi Do'kon", "kind": "retail", "n_branches": 2, "names": "Markaz\nChorsu\nMarkaz", "per_branch": 10, "warehouse": "on"})
        self.assertRedirects(r, reverse("structure"))
        self.a.refresh_from_db()
        self.assertEqual(self.a.name, "Yangi Do'kon")
        self.assertEqual(sorted(Branch.objects.filter(company=self.a).values_list("name", flat=True)), ["Chorsu", "Markaz", "Главный офис"])
        units = StaffUnit.objects.filter(company=self.a)
        self.assertEqual(sum(u.units for u in units.filter(branch__name="Markaz")), 10)
        self.assertEqual(units.get(branch__name="Chorsu", position__name="Кассир").reports_to.name, "Старший кассир")
        self.assertTrue(units.filter(position__name="Кладовщик").exists())
        self.assertEqual(StaffUnit.objects.filter(company=self.b).count(), 2)
        html = self.client.get(reverse("structure")).content.decode()
        self.assertEqual(html.count("Управляющий магазином</a>"), 2)

    def test_setup_locked_when_employees_exist(self):
        hire(self.a, self.ua, self.hra)
        self.client.post(reverse("setup"), {"company": "X", "kind": "office", "n_branches": 1, "per_branch": 5})
        self.a.refresh_from_db()
        self.assertEqual(self.a.name, "Alfa")
        self.assertTrue(StaffUnit.objects.filter(pk=self.ua.pk).exists())
        self.assertIn("мастер отключён", self.client.get(reverse("setup")).content.decode())

    def test_empty_company_lands_on_setup(self):
        c = Company.objects.create(name="Bo'sh", slug="bosh")
        hr = User.objects.create_user("bosh_hr", password="x", company=c, role=User.Role.HR)
        self.client.force_login(hr)
        self.assertRedirects(self.client.get(reverse("home")), reverse("setup"))
        self.assertEqual(self.client.get(reverse("structure")).status_code, 200)

    def test_many_equal_subordinates_go_in_two_columns(self):
        for i in range(4):
            self.client.post(reverse("unit_add"), {"position": "__new__", "position_new": f"Mutaxassis {i}", "branch": "Filial 1", "department": "Savdo", "units": 1, "reports_to": "Sotuvchi"})
        html = self.client.get(reverse("structure")).content.decode()
        self.assertIn('<ul class="c">', html)

    def test_rename_branch_and_position_everywhere(self):
        base = {"position": "Sotuvchi", "branch": "Filial 1", "department": "Savdo", "units": 2, "reports_to": ""}
        self.assertEqual(self.client.post(reverse("unit_edit", args=[self.ua.pk]), {**base, "branch": "filial 2"}).status_code, 200)
        self.client.post(reverse("unit_edit", args=[self.ua.pk]), {**base, "branch": "Markaziy do'kon", "position": "Sotuvchi-maslahatchi"})
        self.ua.refresh_from_db(); self.ua2.refresh_from_db()
        self.assertEqual((self.ua.branch.name, self.ua2.position.name, self.ua2.branch.name), ("Markaziy do'kon", "Sotuvchi-maslahatchi", "Filial 2"))
        self.assertEqual(Branch.objects.filter(company=self.a).count(), 2)
        self.assertEqual(self.ub.position.name, "Sotuvchi")

    def test_setup_names_branches_itself(self):
        self.client.post(reverse("setup"), {"company": "X", "kind": "horeca", "n_branches": 3, "names": "Markaz", "per_branch": 12})
        self.assertEqual(sorted(Branch.objects.filter(company=self.a).values_list("name", flat=True)), ["Markaz", "Главный офис", "Филиал 1", "Филиал 2"])

    def test_add_form_offers_ready_lists_and_rejects_typos(self):
        html = self.client.get(reverse("unit_add")).content.decode()
        for part in ("Готовые названия", "Руководитель маркетинга", "Создать новую должность", "Уже есть в компании", "первый руководитель"):
            self.assertIn(part, html)
        ok = {"position": "SMM-специалист", "branch": "Filial 1", "department": "Маркетинг", "units": 1, "reports_to": "Sotuvchi"}
        for bad in ({"position": "Sotuvchii"}, {"reports_to": "Yo'q lavozim"}, {"branch": "Filial 9"}, {"position": "__new__", "position_new": " "}):
            self.assertEqual(self.client.post(reverse("unit_add"), {**ok, **bad}).status_code, 200)
        self.assertEqual(StaffUnit.objects.filter(company=self.a).count(), 2)
        self.assertRedirects(self.client.post(reverse("unit_add"), {**ok, "branch": "__new__", "branch_new": "Yangi filial"}), reverse("structure"))
        u = StaffUnit.objects.get(company=self.a, position__name="SMM-специалист")
        self.assertEqual((u.branch.name, u.department.name), ("Yangi filial", "Маркетинг"))


class Languages(TestCase):
    def setUp(self):
        self.a, self.ua, self.ua2, self.hra = make_company("alfa", units=2)
        self.client.force_login(self.hra)

    def test_every_interface_string_has_uz_and_en(self):
        import glob, json, re
        from pathlib import Path
        base = Path(__file__).parent
        found = set()
        for f in glob.glob(str(base / "templates/core/*.html")):
            if f.endswith("print.html") and not f.endswith("tpl_print.html"):
                continue  # тексты приказа и заявления переводятся только после проверки юристом
            found |= set(re.findall(r'\{% t "(.*?)" %\}', Path(f).read_text(encoding="utf-8")))
        for f in glob.glob(str(base / "*.py")):
            if f.endswith("tests.py"):
                continue
            found |= {m for m in re.findall(r'_\(\s*"((?:[^"\\\\]|\\\\.)*)"', Path(f).read_text(encoding="utf-8"))}
        found = {x for x in found if re.search("[А-Яа-яЁё]", x)}
        self.assertGreater(len(found), 300)
        for lang in ("uz", "en"):
            d = json.loads((base / "i18n_data" / f"{lang}.json").read_text(encoding="utf-8"))
            self.assertEqual(sorted(found - set(d)), [], lang)

    def test_switch_language(self):
        self.assertIn("Структура предприятия", self.client.get(reverse("structure")).content.decode())
        self.client.post(reverse("set_language"), {"language": "uz", "next": "/"})
        html = self.client.get(reverse("structure")).content.decode()
        self.assertIn("Korxona tuzilmasi", html)
        self.assertIn('<html lang="uz">', html)
        self.assertIn("Tayyor nomlar", self.client.get(reverse("unit_add")).content.decode())
        self.client.post(reverse("set_language"), {"language": "en", "next": "/"})
        self.assertIn("Org structure", self.client.get(reverse("structure")).content.decode())
        self.client.logout()
        self.client.post(reverse("set_language"), {"language": "en", "next": "/"})
        self.assertIn("Sign in", self.client.get(reverse("login")).content.decode())

    def test_setup_creates_names_in_chosen_language(self):
        self.client.post(reverse("set_language"), {"language": "uz", "next": "/"})
        self.client.post(reverse("setup"), {"company": "X", "kind": "retail", "n_branches": 2, "per_branch": 8})
        self.assertEqual(sorted(Branch.objects.filter(company=self.a).values_list("name", flat=True)), ["Bosh ofis", "Filial 1", "Filial 2"])
        self.assertTrue(StaffUnit.objects.filter(company=self.a, position__name="Sotuvchi-maslahatchi", reports_to__name="Do‘kon boshqaruvchisi").exists())


class ExcelImport(TestCase):
    def setUp(self):
        self.a, self.ua, self.ua2, self.hra = make_company("alfa", units=2)
        self.b, self.ub, _, self.hrb = make_company("beta", units=2)
        self.client.force_login(self.hra)

    def book(self, struct, emps=()):
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.append(["h"] * 5)
        for r in struct:
            ws.append(r)
        ws2 = wb.create_sheet()
        ws2.append(["h"] * 9)
        for r in emps:
            ws2.append(r)
        out = io.BytesIO()
        wb.save(out)
        return SimpleUploadedFile("data.xlsx", out.getvalue())

    def test_template_downloads_and_parses_empty(self):
        r = self.client.get(reverse("import_template"))
        self.assertIn("attachment", r["Content-Disposition"])
        r = self.client.post(reverse("data_import"), {"file": SimpleUploadedFile("t.xlsx", r.content)})
        self.assertIn("В файле нет данных", r.content.decode())

    def test_import_structure_and_employees(self):
        struct = [["Ofis", "Rahbariyat", "Direktor", 1, ""], ["Ofis", "Marketing", "Marketing rahbari", 1, "Direktor"], ["Ofis", "Marketing", "SMM", 2, "Marketing rahbari"], ["Filial 1", "Savdo", "Sotuvchi", 5, "Direktor"]]
        emps = [["Aliyeva", "Nodira", "", "+998 90 000 00 00", date(1995, 5, 1), "Ofis", "Rahbariyat", "Direktor", "01.02.2024"], ["Karimova", "Lola", "", "", None, "ofis", "marketing", "smm", date(2026, 12, 1)]]
        r = self.client.post(reverse("data_import"), {"file": self.book(struct, emps)})
        self.assertRedirects(r, reverse("structure"))
        smm = StaffUnit.objects.get(company=self.a, position__name="SMM")
        self.assertEqual((smm.units, smm.reports_to.name, smm.occupied), (2, "Marketing rahbari", 1))
        self.ua.refresh_from_db()
        self.assertEqual((self.ua.units, self.ua.reports_to.name), (5, "Direktor"))
        e = Employee.objects.get(company=self.a, last_name="Aliyeva")
        self.assertEqual((e.status, e.hired_on, e.birth_date, e.unit.position.name), (Employee.Status.ACTIVE, date(2024, 2, 1), date(1995, 5, 1), "Direktor"))
        self.assertEqual(HRDocument.objects.filter(company=self.a, posted=True).count(), 2)
        self.assertEqual(StaffUnit.objects.filter(company=self.b).count(), 2)
        self.client.post(reverse("data_import"), {"file": self.book(struct)})
        self.assertEqual(StaffUnit.objects.filter(company=self.a, position__name="SMM").count(), 1)

    def test_any_error_saves_nothing(self):
        struct = [["Ofis", "Rahbariyat", "Direktor", 1, ""], ["Ofis", "Marketing", "SMM", 1, "Yo'q rahbar"], ["Ofis", "", "Buxgalter", 1, ""], ["Ofis", "Rahbariyat", "Direktor", 1, ""]]
        emps = [["Aliyeva", "N", "", "", "", "Ofis", "Rahbariyat", "Direktor", "noto'g'ri"], ["A", "B", "", "", "", "Ofis", "X", "Y", "01.01.2026"], ["C", "D", "", "", "", "Ofis", "Rahbariyat", "Direktor", "01.01.2026"], ["E", "F", "", "", "", "Ofis", "Rahbariyat", "Direktor", "01.01.2026"]]
        html = self.client.post(reverse("data_import"), {"file": self.book(struct, emps)}).content.decode()
        for part in ("строка 3", "не найден среди должностей", "строка 4", "уже есть выше", "не распознана", "не найдена в структуре", "больше нет свободных единиц"):
            self.assertIn(part, html)
        self.assertFalse(StaffUnit.objects.filter(company=self.a, position__name="Direktor").exists())
        self.assertEqual(Employee.objects.filter(company=self.a).count(), 0)

    def test_hr_only_and_bad_files(self):
        self.assertIn("XLSX", self.client.post(reverse("data_import"), {"file": SimpleUploadedFile("a.csv", b"x")}).content.decode())
        self.assertIn("не открывается", self.client.post(reverse("data_import"), {"file": SimpleUploadedFile("a.xlsx", b"not a zip")}).content.decode())
        m = User.objects.create_user("m", password="x", company=self.a, role=User.Role.BRANCH_MANAGER, branch=self.ua.branch)
        self.client.force_login(m)
        self.assertEqual(self.client.get(reverse("data_import")).status_code, 403)
        self.assertEqual(self.client.get(reverse("import_template")).status_code, 403)

    def test_replace_structure_and_rename_company(self):
        struct = [["Ofis", "Rahbariyat", "Direktor", 1, ""], ["Ofis", "Savdo", "Menejer", 2, "Direktor"]]
        emps = [["Aliyeva", "Nodira", "", "", "", "Ofis", "Rahbariyat", "Direktor", "01.02.2024"]]
        r = self.client.post(reverse("data_import"), {"file": self.book(struct, emps), "replace": "1", "company": "Yangi nom"})
        self.assertRedirects(r, reverse("structure"))
        self.a.refresh_from_db()
        self.assertEqual(self.a.name, "Yangi nom")
        self.assertEqual(sorted(StaffUnit.objects.filter(company=self.a).values_list("position__name", flat=True)), ["Direktor", "Menejer"])
        self.assertEqual(StaffUnit.objects.filter(company=self.b).count(), 2)
        # повторная замена сразу после загрузки разрешена: меняем и структуру, и сотрудников
        emps2 = [["Yangi", "Rahbar", "", "", "", "Ofis", "Rahbariyat", "Direktor", "01.03.2024"], ["Bir", "Menejer", "", "", "", "Ofis", "Savdo", "Menejer", "01.03.2024"]]
        self.assertRedirects(self.client.post(reverse("data_import"), {"file": self.book(struct, emps2), "replace": "1"}), reverse("structure"))
        self.assertEqual(sorted(Employee.objects.filter(company=self.a).values_list("last_name", flat=True)), ["Bir", "Yangi"])
        self.assertEqual(HRDocument.objects.filter(company=self.a).count(), 2)
        # после любого другого документа замена запрещена
        e = Employee.objects.get(company=self.a, last_name="Bir")
        HRDocument(company=self.a, number=HRDocument.next_number(self.a), kind="dismissal", date=date(2026, 12, 20), employee=e, reason="x", author=self.hra).post()
        html = self.client.post(reverse("data_import"), {"file": self.book(struct), "replace": "1"}).content.decode()
        self.assertIn("Заменить нельзя", html)
        self.assertEqual(Employee.objects.filter(company=self.a).count(), 2)
        self.assertEqual(Employee.objects.filter(company=self.b).count(), 0)

    def test_replace_with_bad_file_keeps_old_structure(self):
        r = self.client.post(reverse("data_import"), {"file": self.book([["Ofis", "", "Direktor", 1, ""]]), "replace": "1"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(StaffUnit.objects.filter(company=self.a).count(), 2)


from .models import Candidate, CandidateEvent


class Recruiting(TestCase):
    def setUp(self):
        self.a, self.ua, self.ua2, self.hra = make_company("alfa", units=2)
        self.b, self.ub, _, self.hrb = make_company("beta", units=2)
        self.client.force_login(self.hra)
        self.c = Candidate.objects.create(company=self.a, full_name="Karimova Lola Anvarovna", phone="+998 90 111 22 33", position=self.ua.position, branch=self.ua.branch, gender="f")
        self.cb = Candidate.objects.create(company=self.b, full_name="BetaNomzod", position=self.ub.position)

    def test_board_and_list_are_scoped(self):
        for name in ("recruiting", "candidates"):
            html = self.client.get(reverse(name)).content.decode()
            self.assertIn("Karimova Lola", html)
            self.assertNotIn("BetaNomzod", html)
        self.assertEqual(self.client.get(reverse("candidate", args=[self.cb.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("candidate", args=[self.cb.pk]), {"stage": "reserve"}).status_code, 404)
        self.assertIn("нужно ещё: 2", self.client.get(reverse("recruiting")).content.decode())

    def test_add_move_comment_and_filters(self):
        r = self.client.post(reverse("candidate_new"), {"full_name": "Yangi Nomzod", "phone": "901234567", "gender": "m", "age": 22, "position": self.ua.position.pk, "branch": self.ua.branch.pk, "source": "hh.uz", "next_contact": "2020-01-01T10:00"})
        n = Candidate.objects.get(full_name="Yangi Nomzod")
        self.assertRedirects(r, reverse("candidate", args=[n.pk]))
        self.assertTrue(n.overdue)
        self.client.post(reverse("candidate", args=[n.pk]), {"stage": "interview", "comment": "Juma kuni keladi"})
        n.refresh_from_db()
        self.assertEqual((n.stage, n.events.count()), ("interview", 3))
        self.client.post(reverse("candidate", args=[n.pk]), {"stage": "hired"})
        n.refresh_from_db()
        self.assertEqual(n.stage, "interview")
        self.assertIn("Yangi Nomzod", self.client.get(reverse("candidates") + "?overdue=1&gender=m&q=9012").content.decode())
        self.assertNotIn("Yangi Nomzod", self.client.get(reverse("candidates") + "?stage=new").content.decode())

    def test_hire_from_candidate_creates_employee_by_document(self):
        html = self.client.get(reverse("candidate_accept", args=[self.c.pk])).content.decode()
        self.assertIn('value="Karimova"', html)
        r = self.client.post(reverse("candidate_accept", args=[self.c.pk]), {"last_name": "Karimova", "first_name": "Lola", "middle_name": "Anvarovna", "phone": self.c.phone, "unit": self.ua.pk, "date": "2026-12-26", "probation": "3d"})
        self.c.refresh_from_db()
        e = self.c.employee
        self.assertRedirects(r, reverse("employee", args=[e.pk]))
        self.assertEqual((self.c.stage, e.status, e.unit, e.documents.count()), ("hired", Employee.Status.PROBATION, self.ua, 1))
        self.assertRedirects(self.client.get(reverse("candidate_accept", args=[self.c.pk])), reverse("employee", args=[e.pk]))

    def test_recruiting_is_hr_only(self):
        m = User.objects.create_user("m", password="x", company=self.a, role=User.Role.BRANCH_MANAGER, branch=self.ua.branch)
        self.client.force_login(m)
        for name, args in (("recruiting", []), ("candidates", []), ("candidate", [self.c.pk]), ("candidate_new", []), ("candidate_accept", [self.c.pk])):
            self.assertEqual(self.client.get(reverse(name, args=args)).status_code, 403)

    def test_public_application_form(self):
        self.client.logout()
        url = reverse("apply", args=["alfa"])
        html = self.client.get(url).content.decode()
        self.assertIn("Sotuvchi", html)
        self.assertNotIn("Karimova", html)
        ok = {"full_name": "Sayt Nomzodi", "phone": "+998901112233", "position": self.ua.position.pk}
        self.assertIn("Анкета отправлена", self.client.post(url, ok).content.decode())
        c = Candidate.objects.get(full_name="Sayt Nomzodi")
        self.assertEqual((c.company, c.stage, c.note), (self.a, "new", ""))
        self.client.post(url, {**ok, "full_name": "Bot", "website": "http://spam"})
        self.client.post(url, {"full_name": "Telefonsiz", "position": self.ua.position.pk})
        self.client.post(url, {**ok, "full_name": "Begona lavozim", "position": self.ub.position.pk})
        self.assertEqual(Candidate.objects.filter(company=self.a).count(), 2)
        self.assertEqual(self.client.get(reverse("apply", args=["yoq"])).status_code, 404)
        hire(self.a, self.ua, self.hra, name="A1"); hire(self.a, self.ua, self.hra, name="A2"); hire(self.a, self.ua2, self.hra, name="A3")
        self.assertIn("открытых вакансий нет", self.client.get(url).content.decode())


class StaffTable(TestCase):
    def test_grouped_with_names_totals_and_vacancy_filter(self):
        a, ua, ua2, hra = make_company("alfa", units=2)
        hire(a, ua, hra, name="AlfaXodim")
        self.client.force_login(hra)
        html = self.client.get(reverse("staff")).content.decode()
        for part in ("Filial 1", "Savdo", "AlfaXodim A", "<b>1</b> / 2 занято", "вакантно: 1", "<b>33%</b>", reverse("unit_edit", args=[ua.pk])):
            self.assertIn(part, html)
        hire(a, ua, hra, name="Ikkinchi")
        html = self.client.get(reverse("staff") + "?vacant=1").content.decode()
        self.assertNotIn("Filial 1", html.split("<tbody>")[1])
        self.assertIn("Filial 2", html)


class ProbationDays(TestCase):
    def test_three_days_or_none_and_auto_finish(self):
        from datetime import timedelta
        from django.utils import timezone
        a, ua, ua2, hra = make_company("alfa", units=3)
        self.client.force_login(hra)
        html = self.client.get(reverse("hire")).content.decode()
        self.assertIn("3 дня", html)
        self.assertNotIn("3 месяца", html)
        today = timezone.localdate()
        self.client.post(reverse("hire"), {"last_name": "Yangi", "first_name": "X", "unit": ua.pk, "date": today.isoformat(), "probation": "3d"})
        self.client.post(reverse("hire"), {"last_name": "Eski", "first_name": "X", "unit": ua.pk, "date": (today - timedelta(days=5)).isoformat(), "probation": "3d"})
        self.client.post(reverse("hire"), {"last_name": "Sinovsiz", "first_name": "X", "unit": ua.pk, "date": today.isoformat(), "probation": "0"})
        get = lambda n: Employee.objects.get(company=a, last_name=n)
        self.assertEqual([get(n).status for n in ("Yangi", "Eski", "Sinovsiz")], ["probation", "probation", "active"])
        d = get("Yangi").documents.first()
        self.assertEqual((d.probation_days, d.probation_end, d.probation_text), (3, today + timedelta(days=3), "3 дн."))
        self.client.get(reverse("home"))
        self.assertEqual([get(n).status for n in ("Yangi", "Eski")], ["probation", "active"])
        self.assertIn("с испытательным сроком 3 дн.", self.client.get(reverse("document_print", args=[d.pk, "order"])).content.decode())


class HireCard(TestCase):
    PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 40

    def setUp(self):
        self.a, self.ua, self.ua2, self.hra = make_company("alfa", units=5)
        self.b, self.ub, _, self.hrb = make_company("beta", units=5)
        self.client.force_login(self.hra)
        self.ok = {"last_name": "Karimova", "first_name": "Lola", "unit": self.ua.pk, "date": "2026-12-26", "probation": "0"}

    def test_phone_prefix_address_photo(self):
        self.assertIn('value="+998 "', self.client.get(reverse("hire")).content.decode())
        r = self.client.post(reverse("hire"), {**self.ok, "phone": "901234567", "address": "Buxoro, Navoiy 5", "photo": SimpleUploadedFile("a.png", self.PNG)})
        e = Employee.objects.get(company=self.a, last_name="Karimova")
        self.assertRedirects(r, reverse("document", args=[e.documents.get().pk]))
        self.assertEqual((e.phone, e.address, e.photo_type), ("+998 90 123 45 67", "Buxoro, Navoiy 5", "image/png"))
        html = self.client.get(reverse("employee", args=[e.pk])).content.decode()
        self.assertIn("Buxoro, Navoiy 5", html)
        self.assertIn(reverse("employee_photo", args=[e.pk]), html)
        r = self.client.get(reverse("employee_photo", args=[e.pk]))
        self.assertEqual((r.content, r["Content-Type"], r["X-Content-Type-Options"]), (self.PNG, "image/png", "nosniff"))
        self.client.force_login(self.hrb)
        self.assertEqual(self.client.get(reverse("employee_photo", args=[e.pk])).status_code, 404)

    def test_same_person_or_same_phone_is_refused(self):
        self.client.post(reverse("hire"), {**self.ok, "phone": "+998 90 123 45 67"})
        html = self.client.post(reverse("hire"), {**self.ok, "last_name": "karimova ", "first_name": " LOLA", "phone": "+998 91 000 00 00"}).content.decode()
        self.assertIn("Такой сотрудник уже есть", html)
        self.client.post(reverse("hire"), {**self.ok, "last_name": "Каримова", "first_name": "Лола"})
        self.assertIn("Такой сотрудник уже есть", self.client.post(reverse("hire"), {**self.ok, "last_name": "каримова", "first_name": "ЛОЛА"}).content.decode())
        html = self.client.post(reverse("hire"), {**self.ok, "last_name": "Boshqa", "phone": "998901234567"}).content.decode()
        self.assertIn("Этот номер уже записан", html)
        self.assertEqual(Employee.objects.filter(company=self.a).count(), 2)
        self.assertEqual(HRDocument.objects.filter(company=self.a).count(), 2)
        # другая компания не мешает, пустой телефон не считается повтором, уволенного можно принять снова
        self.client.post(reverse("hire"), {**self.ok, "last_name": "Uchinchi", "phone": "+998 "})
        self.client.post(reverse("hire"), {**self.ok, "last_name": "Tortinchi", "phone": ""})
        self.assertEqual(Employee.objects.filter(company=self.a).count(), 4)
        e = Employee.objects.get(company=self.a, last_name="Karimova")
        self.client.post(reverse("dismiss", args=[e.pk]), {"date": "2026-12-27", "reason": "x"})
        self.client.post(reverse("hire"), {**self.ok, "phone": "+998 90 123 45 67"})
        self.assertEqual(Employee.objects.filter(company=self.a, last_name="Karimova").count(), 2)
        self.client.force_login(self.hrb)
        self.client.post(reverse("hire"), {**self.ok, "unit": self.ub.pk, "phone": "+998 90 123 45 67"})
        self.assertEqual(Employee.objects.filter(company=self.b).count(), 1)

    def test_bad_phone_and_bad_photo(self):
        self.assertIn("+998 90 123 45 67", self.client.post(reverse("hire"), {**self.ok, "phone": "12345"}).content.decode())
        html = self.client.post(reverse("hire"), {**self.ok, "photo": SimpleUploadedFile("a.png", b"<script>alert(1)</script>")}).content.decode()
        self.assertIn("JPG или PNG", html)
        self.assertEqual(Employee.objects.filter(company=self.a).count(), 0)

    def test_edit_card_checks_phone_of_others(self):
        e1, e2 = hire(self.a, self.ua, self.hra, name="Bir"), hire(self.a, self.ua, self.hra, name="Ikki")
        self.client.post(reverse("employee_edit", args=[e1.pk]), {"phone": "+998901112233", "address": "Kogon"})
        e1.refresh_from_db()
        self.assertEqual((e1.phone, e1.address), ("+998 90 111 22 33", "Kogon"))
        self.assertIn("уже записан", self.client.post(reverse("employee_edit", args=[e2.pk]), {"phone": "90 111 22 33"}).content.decode())
        self.assertRedirects(self.client.post(reverse("employee_edit", args=[e1.pk]), {"phone": "+998 90 111 22 33"}), reverse("employee", args=[e1.pk]))


class PositionSalary(TestCase):
    def setUp(self):
        self.a, self.ua, self.ua2, self.hra = make_company("alfa", units=5)
        self.client.force_login(self.hra)

    def test_salary_set_on_position_flows_to_hire_and_transfer(self):
        self.client.post(reverse("unit_edit", args=[self.ua.pk]), {"position": "Sotuvchi", "branch": "Filial 1", "department": "Savdo", "units": 5, "salary": 2200000, "reports_to": ""})
        self.ua.refresh_from_db()
        self.assertEqual(self.ua.salary, 2200000)
        page = self.client.get(reverse("hire")).content.decode()
        self.assertIn('"id": %d, "b": "Filial 1", "d": "Savdo", "p": "Sotuvchi", "free": 5, "all": 5, "pay": 2200000' % self.ua.pk, page)
        base = {"first_name": "X", "unit": self.ua.pk, "date": "2026-12-26", "probation": "0"}
        self.client.post(reverse("hire"), {**base, "last_name": "Odatiy"})
        self.client.post(reverse("hire"), {**base, "last_name": "Alohida", "salary": 3000000})
        e1, e2 = Employee.objects.get(last_name="Odatiy"), Employee.objects.get(last_name="Alohida")
        self.assertEqual((e1.salary, e2.salary, e1.documents.first().salary), (2200000, 3000000, 2200000))
        self.client.post(reverse("move", args=[e2.pk]), {"unit": self.ua2.pk, "date": "2026-12-27", "reason": "Filial ehtiyoji"})
        e2.refresh_from_db()
        # у новой должности оклад не задан: при ротации прежний оклад сохраняется
        self.assertEqual(e2.salary, 3000000)
        html = self.client.get(reverse("staff")).content.decode()
        for part in ("2 200 000", "11 000 000"):
            self.assertIn(part, html)
        self.assertIn("2 200 000", self.client.get(reverse("employee", args=[e1.pk])).content.decode())

    def test_branch_manager_does_not_see_salaries(self):
        self.ua.salary = 2200000
        self.ua.save()
        e = hire(self.a, self.ua, self.hra)
        m = User.objects.create_user("m", password="x", company=self.a, role=User.Role.BRANCH_MANAGER, branch=self.ua.branch)
        self.client.force_login(m)
        for url in (reverse("staff"), reverse("employee", args=[e.pk])):
            self.assertNotIn("2 200 000", self.client.get(url).content.decode())


class ExportsAndHealth(TestCase):
    def setUp(self):
        self.a, self.ua, self.ua2, self.hra = make_company("alfa", units=3)
        self.ua.salary = 2000000
        self.ua.save()
        hire(self.a, self.ua, self.hra, name="Birinchi")
        hire(self.a, self.ua, self.hra, name="Ikkinchi")
        self.client.force_login(self.hra)

    def book(self, r):
        import io
        from openpyxl import load_workbook
        self.assertEqual(r.status_code, 200)
        self.assertIn("attachment", r["Content-Disposition"])
        return load_workbook(io.BytesIO(r.content))

    def test_staff_excel_has_rows_formulas_and_respects_roles(self):
        ws = self.book(self.client.get(reverse("staff") + "?format=xlsx")).active
        cells = [[c.value for c in row] for row in ws.iter_rows(min_row=4)]
        flat = [str(v) for row in cells for v in row if v is not None]
        for part in ("Filial 1", "  Savdo", "    Sotuvchi", "Birinchi A, Ikkinchi A", "2000000", "=G7*D7", "Итого"):
            self.assertIn(part, flat)
        self.assertEqual(len(cells[0]), 8)
        self.assertIn("Скачать в Excel", self.client.get(reverse("staff")).content.decode())
        ws = self.book(self.client.get(reverse("staff") + "?format=xlsx&vacant=1&branch=%d" % self.ua2.branch_id)).active
        self.assertNotIn("Filial 1", [c.value for row in ws.iter_rows() for c in row])
        m = User.objects.create_user("m", password="x", company=self.a, role=User.Role.BRANCH_MANAGER, branch=self.ua.branch)
        self.client.force_login(m)
        ws = self.book(self.client.get(reverse("staff") + "?format=xlsx")).active
        vals = [c.value for row in ws.iter_rows() for c in row]
        self.assertNotIn(2000000, vals)
        self.assertNotIn("Filial 2", vals)
        self.assertEqual(ws.max_column, 6)

    def test_backup_loads_back_into_an_empty_company(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        r = self.client.get(reverse("import_backup"))
        wb = self.book(r)
        self.assertEqual([ws.max_row for ws in wb.worksheets[:2]], [3, 3])
        self.assertTrue(AuditLog.objects.filter(company=self.a, action="export").exists())
        b = Company.objects.create(name="Beta", slug="beta")
        hrb = User.objects.create_user("beta_hr", password="x", company=b, role=User.Role.HR)
        self.client.force_login(hrb)
        self.assertEqual(self.client.post(reverse("data_import"), {"file": SimpleUploadedFile("b.xlsx", r.content)}).status_code, 302)
        self.assertEqual((StaffUnit.objects.filter(company=b).count(), Employee.objects.filter(company=b).exclude(status=Employee.Status.DISMISSED).count()), (2, 2))
        m = User.objects.create_user("m2", password="x", company=self.a, role=User.Role.BRANCH_MANAGER, branch=self.ua.branch)
        self.client.force_login(m)
        self.assertEqual(self.client.get(reverse("import_backup")).status_code, 403)

    def test_health_and_error_pages(self):
        self.client.logout()
        r = self.client.get(reverse("healthz"))
        self.assertEqual((r.status_code, r.content), (200, b"ok"))
        r = self.client.get("/yoq-sahifa/")
        self.assertEqual(r.status_code, 404)
        self.assertIn("Sahifa topilmadi", r.content.decode())


class RotationOrder(TestCase):
    def setUp(self):
        self.a, self.ua, self.ua2, self.hra = make_company("alfa", units=2)
        self.ua.salary, self.ua2.salary = 2200000, 2500000
        self.ua.save(); self.ua2.save()
        self.e = hire(self.a, self.ua, self.hra, name="Karimova")
        self.client.force_login(self.hra)

    def text(self, data):
        import io, re, zipfile
        xml = zipfile.ZipFile(io.BytesIO(data)).read("word/document.xml").decode()
        return re.sub(r"<[^>]+>", " ", xml)

    def test_settings_then_transfer_makes_filled_order(self):
        b1, b2 = self.ua.branch, self.ua2.branch
        r = self.client.post(reverse("doc_settings"), {"signer_name": "Kamolov Sh.", f"employer_{b1.pk}": "YaTT Birinchi", f"employer_{b2.pk}": "YaTT Ikkinchi"})
        self.assertEqual(r.status_code, 302)
        b1.refresh_from_db()
        self.assertEqual((b1.employer, Company.objects.get(pk=self.a.pk).signer_name), ("YaTT Birinchi", "Kamolov Sh."))
        self.assertIn("обязательное", self.client.post(reverse("move", args=[self.e.pk]), {"unit": self.ua2.pk, "date": "2026-12-30"}).content.decode().lower())
        r = self.client.post(reverse("move", args=[self.e.pk]), {"unit": self.ua2.pk, "date": "2026-12-30", "reason": "Filial ehtiyoji"})
        doc = HRDocument.objects.get(kind="transfer")
        self.assertRedirects(r, reverse("document", args=[doc.pk]))
        self.assertEqual((doc.from_salary, doc.salary, doc.reason), (2200000, 2500000, "Filial ehtiyoji"))
        att = doc.attachments.get()
        self.assertTrue(att.filename.endswith(".docx"))
        t = self.text(bytes(att.data))
        for part in ("Alfa", doc.number, "30.12.2026", "Karimova A", "Filial 1", "Filial 2", "YaTT Birinchi", "YaTT Ikkinchi", "Sotuvchi", "2 200 000 so‘m", "2 500 000 so‘m", "Filial ehtiyoji", "Kamolov Sh."):
            self.assertIn(part, t)
        self.assertNotIn("{", t)
        html = self.client.get(reverse("document", args=[doc.pk])).content.decode()
        self.assertIn(reverse("document_order", args=[doc.pk]), html)
        r = self.client.get(reverse("document_order", args=[doc.pk]))
        self.assertIn("Karimova A", self.text(r.content))
        page = self.client.get(reverse("rotation")).content.decode()
        self.assertIn("Karimova", page)
        self.assertIn(doc.number, page)
        self.assertRedirects(self.client.get(reverse("rotation"), {"employee": self.e.pk}), reverse("move", args=[self.e.pk]))
        journal = self.client.get(reverse("documents")).content.decode()
        for name in ("hire", "rotation", "dismiss_pick"):
            self.assertIn(f'href="{reverse(name)}"', journal)
        self.assertIn("Karimova", self.client.get(reverse("dismiss_pick")).content.decode())
        self.assertRedirects(self.client.get(reverse("dismiss_pick"), {"employee": self.e.pk}), reverse("dismiss", args=[self.e.pk]))
        hire_doc = HRDocument.objects.get(kind="hire")
        self.assertIn("Karimova", self.text(self.client.get(reverse("document_order", args=[hire_doc.pk])).content))

    def test_empty_details_leave_lines_and_own_template_is_used_and_isolated(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from . import docfill
        self.client.post(reverse("move", args=[self.e.pk]), {"unit": self.ua2.pk, "date": "2026-12-30", "reason": "Sabab"})
        doc = HRDocument.objects.get(kind="transfer")
        self.assertIn(docfill.BLANK, self.text(bytes(doc.attachments.get().data)))
        own = docfill.fill_docx(docfill.order_template(self.a, "transfer")[0], {"Kompaniya": "OWN {Kompaniya}"})
        self.assertEqual(self.client.post(reverse("doc_settings"), {"signer_name": "", "template_transfer": SimpleUploadedFile("my.docx", own)}).status_code, 302)
        self.assertIn("OWN Alfa", self.text(self.client.get(reverse("document_order", args=[doc.pk])).content))
        self.assertIn("DOCX", self.client.post(reverse("doc_settings"), {"template_hire": SimpleUploadedFile("my.pdf", b"x")}).content.decode())
        b, ub, ub2, hrb = make_company("beta")
        self.client.force_login(hrb)
        self.assertEqual(self.client.get(reverse("document_order", args=[doc.pk])).status_code, 404)
        self.assertNotIn("OWN", self.text(self.client.get(reverse("doc_settings_template", args=["transfer"])).content))
        self.client.force_login(self.hra)
        self.client.post(reverse("doc_settings"), {"reset": "transfer"})
        self.assertNotIn("OWN", self.text(self.client.get(reverse("document_order", args=[doc.pk])).content))
        m = User.objects.create_user("m9", password="x", company=self.a, role=User.Role.BRANCH_MANAGER, branch=self.ua2.branch)
        self.client.force_login(m)
        page = self.client.get(reverse("document", args=[doc.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertNotIn("order.docx", page.content.decode())
        self.assertNotIn(reverse("file", args=[doc.attachments.get().pk]), page.content.decode())
        self.assertEqual(self.client.get(reverse("file", args=[doc.attachments.get().pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("document_order", args=[doc.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("doc_settings")).status_code, 403)

    def test_hire_and_dismissal_make_orders_too(self):
        self.client.post(reverse("doc_settings"), {"signer_name": "Kamolov Sh.", f"employer_{self.ua2.branch.pk}": "YaTT Ikkinchi"})
        r = self.client.post(reverse("hire"), {"last_name": "Yangiyeva", "first_name": "Lola", "phone": "+998 90 555 44 33", "unit": self.ua2.pk, "date": "2026-12-30", "probation": "3d", "salary": "2500000"})
        doc = HRDocument.objects.filter(kind="hire").latest("pk")
        self.assertRedirects(r, reverse("document", args=[doc.pk]))
        t = self.text(bytes(doc.attachments.get().data))
        for part in ("Ishga qabul qilish", "Yangiyeva Lola", "30.12.2026", "Filial 2", "YaTT Ikkinchi", "Sotuvchi", "2 500 000 so‘m", "3 kun", "Kamolov Sh."):
            self.assertIn(part, t)
        self.assertNotIn("{", t)
        r = self.client.post(reverse("dismiss", args=[doc.employee_id]), {"date": "2026-12-31", "reason": "O‘z xohishi bilan"})
        out = HRDocument.objects.get(kind="dismissal")
        self.assertRedirects(r, reverse("document", args=[out.pk]))
        t = self.text(bytes(out.attachments.get().data))
        for part in ("bekor qilish", "Yangiyeva Lola", "31.12.2026", "Filial 2", "YaTT Ikkinchi", "Sotuvchi", "O‘z xohishi bilan", "Kamolov Sh."):
            self.assertIn(part, t)
        self.assertNotIn("{", t)
        self.assertNotIn(reverse("rotation") + '"', self.client.get(reverse("employees")).content.decode())


class EmployeeList(TestCase):
    def setUp(self):
        self.a, self.ua, self.ua2, self.hra = make_company("alfa", units=2)
        self.e = hire(self.a, self.ua, self.hra, name="Karimova")
        self.b, self.ub, self.ub2, self.hrb = make_company("beta")
        hire(self.b, self.ub, self.hrb, name="Begona")
        self.client.force_login(self.hra)

    def test_tiles_chips_actions_and_filters(self):
        from django.utils import timezone
        html = self.client.get(reverse("employees")).content.decode()
        self.assertIn("Karimova", html)
        self.assertNotIn("Begona", html)
        self.assertEqual(html.count('<a class="etile'), 4)
        for name in ("move", "dismiss", "employee_edit"):
            self.assertIn(reverse(name, args=[self.e.pk]), html)
        self.assertNotIn("Karimova", self.client.get(reverse("employees"), {"branch": self.ua2.branch.pk}).content.decode())
        import datetime
        today = timezone.localdate()
        first = today.replace(day=1)
        last_month = first - datetime.timedelta(days=1)
        get = lambda **p: self.client.get(reverse("employees"), {k.rstrip("_"): v for k, v in p.items()}).content.decode()
        lm = {"from_": f"{last_month.replace(day=1):%d.%m.%Y}", "to": f"{last_month:%d.%m.%Y}"}
        Employee.objects.filter(pk=self.e.pk).update(hired_on=first)
        self.assertIn("Karimova", get(show="hired"))
        self.assertNotIn("Karimova", get(show="left"))
        # в прошлом месяце её ещё не было: ни в приёме, ни в списке на конец периода
        self.assertNotIn("Karimova", get(show="hired", **lm))
        self.assertNotIn("Karimova", get(**lm))
        Employee.objects.filter(pk=self.e.pk).update(hired_on=last_month.replace(day=1))
        self.assertIn("Karimova", get(show="hired", **lm))
        self.assertNotIn("Karimova", get(show="hired"))
        self.assertIn("Karimova", get(show="hired", period="all"))
        # период набран руками, в том числе наоборот и с одной датой
        self.assertIn("Karimova", get(show="hired", from_=lm["to"], to=lm["from_"]))
        self.assertIn("Karimova", get(show="hired", from_=lm["from_"]))
        self.assertIn("01.12.2026", get(show="hired", from_="45.99.2026"))
        # уволена в этом месяце: на конец прошлого месяца числилась, сейчас нет
        Employee.objects.filter(pk=self.e.pk).update(status="dismissed", dismissed_on=today)
        self.assertIn("Karimova", get(show="left"))
        self.assertNotIn("Karimova", get())
        self.assertIn("Karimova", get(**lm))
        self.assertNotIn("Karimova", get(show="left", **lm))
        self.assertEqual(self.client.get(reverse("employees"), {"show": "x", "sort": "zzz", "from": "x", "to": "31.02.2026"}).status_code, 200)

    def test_excel_and_manager_has_no_actions(self):
        import io
        from openpyxl import load_workbook
        r = self.client.get(reverse("employees"), {"format": "xlsx"})
        ws = load_workbook(io.BytesIO(r.content)).active
        names = [c.value for c in ws["B"] if c.value]
        self.assertTrue(any("Karimova" in n for n in names))
        self.assertFalse(any("Begona" in n for n in names))
        m = User.objects.create_user("m7", password="x", company=self.a, role=User.Role.BRANCH_MANAGER, branch=self.ua.branch)
        self.client.force_login(m)
        html = self.client.get(reverse("employees")).content.decode()
        self.assertIn("Karimova", html)
        self.assertNotIn(reverse("dismiss", args=[self.e.pk]), html)

    def test_tenure_words(self):
        import datetime
        from .views import _tenure
        d = datetime.date
        self.assertEqual(_tenure(d(2024, 9, 30), d(2026, 12, 30)), "2 г. 3 мес.")
        self.assertEqual(_tenure(d(2026, 12, 18), d(2026, 12, 30)), "12 дн.")
        self.assertEqual(_tenure(d(2026, 1, 31), d(2026, 12, 30)), "10 мес.")
        self.assertEqual(_tenure(None, d(2026, 12, 30)), "")


class HirePlaces(TestCase):
    def test_only_free_places_and_typed_date(self):
        a, ua, ua2, hra = make_company("alfa", units=1)
        hire(a, ua, hra, name="Karimova")
        self.client.force_login(hra)
        page = self.client.get(reverse("hire")).content.decode()
        self.assertIn('"id": %d, "b": "Filial 1", "d": "Savdo", "p": "Sotuvchi", "free": 0, "all": 1' % ua.pk, page)
        self.assertIn('"id": %d,' % ua2.pk, page)
        r = self.client.post(reverse("hire"), {"last_name": "Yangiyeva", "first_name": "Lola", "phone": "+998 90 555 44 33", "unit": ua2.pk, "date": "05.01.2027", "probation": "0", "salary": ""})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(str(Employee.objects.get(last_name="Yangiyeva").hired_on), "2027-01-05")
        move_page = self.client.get(reverse("move", args=[Employee.objects.get(last_name="Karimova").pk])).content.decode()
        self.assertIn('id="places"', move_page)

    def test_salary_with_spaces_and_dollars(self):
        a, ua, ua2, hra = make_company("alfa", units=2)
        self.client.force_login(hra)
        post = lambda name, **kw: self.client.post(reverse("hire"), {"last_name": name, "first_name": "Lola", "phone": "", "unit": kw.pop("unit", ua.pk), "date": "05.01.2027", "probation": "0", **kw})
        self.assertEqual(post("Somova", salary="2 200 000", salary_cur="UZS").status_code, 302)
        e = Employee.objects.get(last_name="Somova")
        self.assertEqual((e.salary, e.salary_cur, e.salary_text), (2200000, "UZS", "2 200 000 so‘m"))
        self.assertEqual(post("Dollarova", salary="500", salary_cur="USD").status_code, 302)
        e = Employee.objects.get(last_name="Dollarova")
        self.assertEqual((e.salary, e.salary_cur, e.salary_text), (500, "USD", "500 $"))
        import io, re, zipfile
        doc = e.documents.get()
        text = re.sub(r"<[^>]+>", " ", zipfile.ZipFile(io.BytesIO(bytes(doc.attachments.get().data))).read("word/document.xml").decode())
        self.assertIn("500 $", text)
        self.assertIn("500 $", self.client.get(reverse("employee", args=[e.pk])).content.decode())
        self.assertIn("2 200 000", post("Xatoyeva", salary="ikki million", salary_cur="UZS").content.decode())
        self.assertFalse(Employee.objects.filter(last_name="Xatoyeva").exists())
        # место занято: понятная ошибка, а не сбой, и «пустой» сотрудник не остаётся
        post("Birinchi", unit=ua2.pk, salary="", salary_cur="UZS")
        r = post("Ortiqcha", unit=ua2.pk, salary="", salary_cur="UZS")
        self.assertEqual(r.status_code, 200)
        self.assertIn("нет вакантной", r.content.decode())
        self.assertFalse(Employee.objects.filter(last_name="Ortiqcha").exists())


class DocumentsJournal(TestCase):
    def setUp(self):
        self.a, self.ua, self.ua2, self.hra = make_company("alfa", units=3)
        self.e = hire(self.a, self.ua, self.hra, name="Karimova")
        self.e2 = hire(self.a, self.ua, self.hra, name="Salimova")
        self.client.force_login(self.hra)
        self.client.post(reverse("move", args=[self.e.pk]), {"unit": self.ua2.pk, "date": "2026-12-20", "reason": "Filial ehtiyoji"})
        self.client.post(reverse("dismiss", args=[self.e2.pk]), {"date": "2026-11-10", "reason": "O‘z xohishi"})

    def test_tiles_kinds_period_and_search(self):
        get = lambda **p: self.client.get(reverse("documents"), {k.rstrip("_"): v for k, v in p.items()}).content.decode()
        html = get()
        self.assertEqual(html.count('<a class="etile'), 4)
        tr = HRDocument.objects.get(kind="transfer")
        out = HRDocument.objects.get(kind="dismissal")
        for d in (tr, out):
            self.assertIn(d.number, html)
            self.assertIn(reverse("document_order", args=[d.pk]), html)
        self.assertIn("Filial ehtiyoji", html)
        only = get(kind="transfer")
        self.assertIn(tr.number + "</a>", only)
        self.assertNotIn(out.number + "</a>", only)
        nov = get(from_="01.11.2026", to="30.11.2026")
        self.assertIn(out.number + "</a>", nov)
        self.assertNotIn(tr.number + "</a>", nov)
        found = get(q="salim")
        self.assertIn(out.number + "</a>", found)
        self.assertNotIn(tr.number + "</a>", found)
        self.assertIn("01.12.2026", get(from_="99.99.2026"))
        self.assertEqual(self.client.get(reverse("documents"), {"kind": "x", "files": "7"}).status_code, 200)
        # по филиалу и должности: списком и словом в поиске; ротация видна и по прежнему, и по новому филиалу
        b2 = get(branch=str(self.ua2.branch.pk))
        self.assertIn(tr.number + "</a>", b2)
        self.assertNotIn(out.number + "</a>", b2)
        self.assertIn(tr.number + "</a>", get(branch=str(self.ua.branch.pk)))
        self.assertIn(tr.number + "</a>", get(q="filial 2"))
        self.assertNotIn(out.number + "</a>", get(q="filial 2"))
        self.assertIn(out.number + "</a>", get(q="sotuv"))
        self.assertIn(out.number + "</a>", get(pos=str(self.ua.position.pk)))
        self.assertEqual(self.client.get(reverse("documents"), {"branch": "x", "pos": "y"}).status_code, 200)
        m = User.objects.create_user("m5", password="x", company=self.a, role=User.Role.BRANCH_MANAGER, branch=self.ua2.branch)
        self.client.force_login(m)
        self.assertNotIn("order.docx", get())


class RotationSalary(TestCase):
    def test_rotation_keeps_salary_when_new_position_has_none(self):
        a, ua, ua2, hra = make_company("alfa", units=2)
        self.client.force_login(hra)
        self.client.post(reverse("hire"), {"last_name": "Dollarova", "first_name": "Lola", "phone": "", "unit": ua.pk, "date": "05.01.2027", "probation": "0", "salary": "500", "salary_cur": "USD"})
        e = Employee.objects.get(last_name="Dollarova")
        self.client.post(reverse("move", args=[e.pk]), {"unit": ua2.pk, "date": "10.01.2027", "reason": "Sabab"})
        e.refresh_from_db()
        self.assertEqual((e.unit_id, e.salary, e.salary_cur), (ua2.pk, 500, "USD"))


class HomeBirthdays(TestCase):
    def setUp(self):
        self.a, self.ua, self.ua2, self.hra = make_company("alfa", units=3)
        self.e = hire(self.a, self.ua, self.hra, name="Karimova")
        self.e2 = hire(self.a, self.ua, self.hra, name="Salimova")
        self.client.force_login(self.hra)

    def test_today_soon_priorities_and_template(self):
        import datetime
        from django.utils import timezone
        today = timezone.localdate()
        html = self.client.get(reverse("home")).content.decode()
        self.assertNotIn("Начальная страница", html)
        Employee.objects.filter(pk=self.e.pk).update(birth_date=today.replace(year=1995), phone="+998 90 111 22 33")
        Employee.objects.filter(pk=self.e2.pk).update(birth_date=(today + datetime.timedelta(days=3)).replace(year=1990))
        html = self.client.get(reverse("home")).content.decode()
        self.assertIn("Сегодня день рождения", html)
        self.assertIn("sms:+998901112233", html)
        self.assertIn("Alfa", html[html.index("bcopy"):html.index("bcopy") + 400])
        self.assertIn("Salimova", html)
        self.assertLess(html.index("Поздравьте с днём рождения"), html.index("Карточки без"))
        self.assertIn('class="task2 p1"', html)
        self.client.post(reverse("greeting"), {"text": "Tabrik, {Ism}! {Kompaniya}", "sign": "Alfa HR  bo‘limi"})
        html = self.client.get(reverse("home")).content.decode()
        self.assertIn("Tabrik, " + self.e.first_name + "! Alfa\n\nAlfa HR bo‘limi", html)
        self.assertIn("Alfa%20HR", html)
        self.client.post(reverse("greeting"), {"reset": "1"})
        self.assertEqual(Company.objects.get(pk=self.a.pk).birthday_text, "")
        b, ub, ub2, hrb = make_company("beta")
        self.client.force_login(hrb)
        self.assertNotIn("Karimova", self.client.get(reverse("home")).content.decode())
        m = User.objects.create_user("m3", password="x", company=self.a, role=User.Role.BRANCH_MANAGER, branch=self.ua.branch)
        self.client.force_login(m)
        self.assertEqual(self.client.get(reverse("greeting")).status_code, 403)

    def test_holidays_default_set_edit_and_banner(self):
        from django.utils import timezone
        from .models import Holiday
        today = timezone.localdate()
        page = self.client.get(reverse("greeting")).content.decode()
        self.assertEqual(Holiday.objects.filter(company=self.a).count(), 9)
        self.assertIn("Навруз", page)
        self.assertEqual(Holiday.objects.filter(company=self.a, month=None).count(), 2)
        h = Holiday.objects.get(company=self.a, month=9, day=1)
        data = {"text": ""}
        for x in Holiday.objects.filter(company=self.a):
            data.update({f"h{x.pk}_name": x.name, f"h{x.pk}_date": x.date_text, f"h{x.pk}_text": x.text, f"h{x.pk}_on": "1"})
        data.update({f"h{h.pk}_date": f"{today:%d.%m}", f"h{h.pk}_text": "Umumiy tabrik hammaga", "new_name": "Kompaniya kuni", "new_date": f"{today:%d.%m.%Y}", "new_text": "Tug‘ilgan kunimiz"})
        self.client.post(reverse("greeting"), data)
        self.assertEqual(Holiday.objects.filter(company=self.a).count(), 10)
        self.assertEqual(Holiday.objects.get(name="Kompaniya kuni").year, today.year)
        html = self.client.get(reverse("home")).content.decode()
        self.assertIn("Сегодня праздник:", html)
        self.assertIn("Umumiy tabrik hammaga", html)
        self.assertIn("Поздравьте коллектив с праздником", html)
        data[f"h{h.pk}_date"] = "45.13"
        for k in ("new_name", "new_date", "new_text"):
            data.pop(k)
        self.client.post(reverse("greeting"), data)
        h.refresh_from_db()
        self.assertEqual((h.month, h.day), (today.month, today.day))
        self.client.post(reverse("greeting"), {"delete": str(h.pk)})
        self.assertFalse(Holiday.objects.filter(pk=h.pk).exists())
        b, ub, ub2, hrb = make_company("beta")
        self.client.force_login(hrb)
        self.assertNotIn("Umumiy tabrik", self.client.get(reverse("home")).content.decode())
        self.client.post(reverse("greeting"), {"delete": str(Holiday.objects.filter(company=self.a).first().pk)})
        self.assertEqual(Holiday.objects.filter(company=self.a).count(), 9)
        self.client.force_login(self.hra)
        self.client.post(reverse("greeting"), {"defaults": "1"})
        self.assertEqual(Holiday.objects.filter(company=self.a).count(), 9)
        self.assertFalse(Holiday.objects.filter(name="Kompaniya kuni").exists())

    def test_phone_feed_gives_each_greeting_once_and_only_with_key(self):
        from django.utils import timezone
        from .models import Holiday
        today = timezone.localdate()
        self.assertEqual(self.client.get("/sms/" + "x" * 40 + "/today.json").status_code, 404)
        self.assertEqual(self.client.get("/sms//today.json").status_code, 404)
        self.client.post(reverse("greeting"), {"sms": "new"})
        key = Company.objects.get(pk=self.a.pk).sms_key
        self.assertGreaterEqual(len(key), 40)
        Employee.objects.filter(pk=self.e.pk).update(birth_date=today.replace(year=1995), phone="+998 90 111 22 33")
        Employee.objects.filter(pk=self.e2.pk).update(birth_date=today.replace(year=1990), phone="")
        self.client.post(reverse("greeting"), {"text": "Tabrik, {Ism}!", "sign": "Alfa HR", "sms_test_phone": "+998 90 000 00 01"})
        self.client.logout()
        url = reverse("sms_feed", args=[key])
        first = self.client.get(url).json()["messages"]
        self.assertEqual(first, [{"phone": "+998901112233", "text": "Tabrik, " + self.e.first_name + "!\n\nAlfa HR"}])
        self.assertEqual(self.client.get(url).json()["messages"], [])
        self.assertEqual(self.client.get(reverse("sms_feed_test", args=[key])).json()["messages"][0]["phone"], "+998900000001")
        hol = Holiday.objects.filter(company=self.a, month=1, day=1).first() or Holiday.objects.create(company=self.a, name="Yangi yil", month=1, day=1, text="Yangi yil bilan")
        self.client.force_login(self.hra)
        self.client.post(reverse("greeting"), {"text": "Tabrik, {Ism}!", "sign": "Alfa HR", "sms_test_phone": "+998 90 000 00 01", "sms_test_holiday": str(hol.pk)})
        self.client.logout()
        got = self.client.get(reverse("sms_feed_test", args=[key])).json()["messages"]
        self.assertEqual(got, [{"phone": "+998900000001", "text": hol.text.strip() + "\n\nAlfa HR"}])
        self.assertEqual(self.client.get(url).json()["messages"], [])
        Holiday.objects.create(company=self.a, name="Bugun", month=today.month, day=today.day, text="Hammaga tabrik")
        again = self.client.get(url).json()["messages"]
        self.assertEqual(again, [{"phone": "+998901112233", "text": "Hammaga tabrik\n\nAlfa HR"}])
        self.client.force_login(self.hra)
        self.client.post(reverse("greeting"), {"sms": "off"})
        self.assertEqual(self.client.get(url).status_code, 404)


class BossPanel(TestCase):
    """Панель руководителя: кадровые события месяца в деньгах."""

    def setUp(self):
        from .models import BizMonth, BizSettings
        self.c, self.u, self.u2, self.hr = make_company("boss", units=3)
        self.u.salary = 2_600_000
        self.u.save()
        BizSettings.objects.create(company=self.c, oncost_pct=0, work_days=26, hire_cost=400_000, mentor_days=10, ramp_pct=50, offboard_cost=100_000)
        BizMonth.objects.create(company=self.c, year=2026, month=12, revenue=310_000_000, margin_pct=30, unworked_days=4, overtime_cost=500_000)
        self.a = hire(self.c, self.u, self.hr, "Aliyeva")
        self.b = hire(self.c, self.u, self.hr, "Valiyeva")
        HRDocument(company=self.c, number=HRDocument.next_number(self.c), kind="dismissal", date=date(2026, 12, 20), employee=self.b, reason="x", author=self.hr).post()

    def test_numbers(self):
        from . import biz
        r = biz.month_report(self.c, 2026, 12, today=date(2027, 1, 5))
        self.assertEqual((len(r["hires"]), len(r["leavers"]), len(r["early"])), (2, 1, 1))
        self.assertEqual((r["start_n"], r["end_n"], r["plan_units"]), (2, 1, 4))
        # замена: 400 000 + 10 дней × 100 000 + 50% × 2 600 000 + 100 000
        self.assertEqual(r["losses"][0]["sum"], 2_800_000)
        # пустые места: третья ставка весь месяц (31), вторая с 21 по 31 (11), второй филиал весь месяц (31)
        self.assertEqual(r["vac_days"], 73)
        self.assertEqual(r["losses"][1]["sum"], round(310_000_000 / 31 / 4 * 0.3 * 73))
        self.assertEqual(r["losses"][2]["sum"], 400_000)
        self.assertEqual(r["total"], 2_800_000 + r["losses"][1]["sum"] + 400_000 + 500_000)

    def test_missing_data_is_not_zero(self):
        from . import biz
        from .models import BizMonth
        BizMonth.objects.filter(company=self.c).update(revenue=None)
        r = biz.month_report(self.c, 2026, 12, today=date(2027, 1, 5))
        self.assertIsNone(r["losses"][1]["sum"])
        self.assertIsNone(r["payroll_share"])
        self.assertTrue(r["incomplete"])
        self.client.force_login(self.hr)
        self.assertNotContains(self.client.get(reverse("boss") + "?m=2026-12"), "Потерь по введённым данным нет")

    def test_page_and_access(self):
        self.client.force_login(self.hr)
        resp = self.client.get(reverse("boss") + "?m=2026-12")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "2 800 000")
        emp = User.objects.create_user("boss_emp", password="x", company=self.c, role=User.Role.EMPLOYEE)
        self.client.force_login(emp)
        self.assertEqual(self.client.get(reverse("boss")).status_code, 403)

    def test_save_and_other_company_untouched(self):
        from .models import BizMonth
        c2, _u, _u2, hr2 = make_company("boss2")
        self.client.force_login(hr2)
        self.client.post(reverse("boss") + "?m=2026-12", {"revenue": "120 000 000", "margin_pct": "25", "what": ["Grafikni qayta tuzish", ""], "when": ["yanvar", ""], "effect": ["3 000 000", ""], "work_days": "26"})
        bm = BizMonth.objects.get(company=c2, year=2026, month=12)
        self.assertEqual((bm.revenue, bm.margin_pct, bm.plan), (120_000_000, 25, [{"what": "Grafikni qayta tuzish", "when": "yanvar", "effect": 3_000_000}]))
        self.assertEqual(BizMonth.objects.get(company=self.c, year=2026, month=12).revenue, 310_000_000)
        director = User.objects.create_user("boss_dir", password="x", company=c2, role=User.Role.DIRECTOR)
        self.client.force_login(director)
        self.assertEqual(self.client.get(reverse("boss") + "?m=2026-12").status_code, 200)
        self.assertEqual(self.client.post(reverse("boss") + "?m=2026-12", {"revenue": "1"}).status_code, 403)

    def test_filial_report_per_consultant(self):
        from . import biz
        from .models import BizFilial
        BizFilial.objects.create(company=self.c, year=2026, month=12, branch=self.u.branch, revenue=100_000_000, profit=30_000_000, checks=1000)
        fr = biz.filial_report(self.c, 2026, 12, today=date(2027, 1, 5))
        self.assertEqual(len(fr["rows"]), 1)
        row = fr["rows"][0]
        # оба продавца работали в декабре (второй уволен 20.12) — в числе за месяц они оба
        self.assertEqual((row["kons"], row["avg_check"], row["margin"]), (2, 100_000, 30.0))
        self.assertEqual((row["chek_per_kons"], row["rev_per_kons"], row["profit_per_kons"]), (500, 50_000_000, 15_000_000))
        # реальная оплата = фикса 2×2,6 млн + 1% бонус от выручки (100 млн × 1% = 1 млн)
        self.assertEqual(row["rev_per_pay"], round(100_000_000 / (5_200_000 + 1_000_000), 1))
        self.assertEqual((fr["summary"]["kons"], fr["summary"]["revenue"]), (2, 100_000_000))

    def test_filial_effectiveness_sellers_only(self):
        """В эффективность входят только продавцы: менеджер филиала не считается и его оклад не в ФОТ."""
        from . import biz
        from .models import BizFilial, Position, StaffUnit
        BizFilial.objects.create(company=self.c, year=2026, month=12, branch=self.u.branch, revenue=100_000_000, profit=30_000_000, checks=1000)
        mpos = Position.objects.create(company=self.c, name="Menejer")
        munit = StaffUnit.objects.create(company=self.c, branch=self.u.branch, department=self.u.department, position=mpos, units=1, salary=9_000_000)
        hire(self.c, munit, self.hr, "Rahbarov")
        fr = biz.filial_report(self.c, 2026, 12, today=date(2027, 1, 5))
        row = fr["rows"][0]
        self.assertEqual(row["kons"], 2)  # менеджер не попал в число продавцов (2 консультанта)
        self.assertEqual(row["rev_per_pay"], round(100_000_000 / (5_200_000 + 1_000_000), 1))  # оклад менеджера не в ФОТ консультантов
        self.client.force_login(self.hr)
        self.assertContains(self.client.get(reverse("boss") + "?m=2026-12"), "100 000 000")

    def test_seller_norm_shows_and_saves(self):
        from .models import BizSettings
        self.client.force_login(self.hr)
        # норма не задана — блока нет
        self.assertNotContains(self.client.get(reverse("boss") + "?m=2026-12"), "norm-ok-26")
        BizSettings.objects.update_or_create(company=self.c, defaults={"norm_checks": 26, "norm_sales": 8_000_000, "norm_avg_check": 308_000, "norm_upt": "2.7", "norm_traffic": 26})
        html = self.client.get(reverse("boss") + "?m=2026-12").content.decode()
        self.assertIn("8 000 000", html)   # норма продаж/день отображается
        self.assertIn("2.7", html) if "2.7" in html else self.assertIn("2,7", html)
        # сохранение через форму
        self.client.post(reverse("boss") + "?m=2026-12", {"revenue": "1", "margin_pct": "30", "norm_checks": "30", "norm_upt": "3,1", "norm_traffic": "28"})
        st = BizSettings.objects.get(company=self.c)
        self.assertEqual(st.norm_checks, 30)
        self.assertEqual(str(st.norm_upt), "3.1")
        self.assertEqual(st.norm_traffic, 28)


class SalaryList(TestCase):
    def setUp(self):
        self.c, self.u, self.u2, self.hr = make_company("pay", units=2)
        self.e = hire(self.c, self.u, self.hr)

    def test_hr_sets_personal_salary_and_it_is_logged(self):
        self.client.force_login(self.hr)
        page = self.client.get(reverse("salaries"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "<b>0 / 1</b>")
        self.client.post(reverse("salaries"), {f"s{self.e.pk}": "2 500 000", f"c{self.e.pk}": "UZS"})
        self.e.refresh_from_db()
        self.assertEqual(self.e.salary, 2_500_000)
        self.assertEqual(AuditLog.objects.filter(company=self.c, action="salary").count(), 1)
        self.client.post(reverse("salaries"), {f"s{self.e.pk}": "2 500 000", f"c{self.e.pk}": "UZS"})
        self.assertEqual(AuditLog.objects.filter(company=self.c, action="salary").count(), 1)
        self.client.post(reverse("salaries"), {f"s{self.e.pk}": "", f"c{self.e.pk}": "UZS"})
        self.e.refresh_from_db()
        self.assertIsNone(self.e.salary)

    def test_only_hr_and_only_own_company(self):
        c2, u2, _x, hr2 = make_company("pay2")
        other = hire(c2, u2, hr2, "Boshqa")
        self.client.force_login(self.hr)
        self.client.post(reverse("salaries"), {f"s{other.pk}": "9 000 000"})
        other.refresh_from_db()
        self.assertIsNone(other.salary)
        d = User.objects.create_user("pay_dir", password="x", company=self.c, role=User.Role.DIRECTOR)
        self.client.force_login(d)
        self.assertEqual(self.client.get(reverse("salaries")).status_code, 403)
