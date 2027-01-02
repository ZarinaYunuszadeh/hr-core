"""Панель руководителя: кадровые события месяца, переведённые в деньги.

Считаем только из того, что уже есть в программе (приёмы, увольнения, штат, оклады),
и из нескольких чисел, которые HR вводит раз в месяц (выручка, маржа, неотработанные дни).
Всё, чего не хватает для расчёта, показываем как «не введено», а не как ноль.
"""
import calendar
from datetime import date

from .models import BizFilial, BizMonth, BizSettings, Branch, Employee, StaffUnit

EARLY_DAYS = 90  # ушёл раньше этого срока после приёма: ранняя текучесть
KONS = ("Konsultant", "Sotuvchi")  # должности продавцов: по ним считаем эффективность «на одного консультанта»
KONS_BONUS_PCT = 1.0  # консультант получает 1% от своих продаж как бонус (правило оплаты INDIGA) — реальная оплата = оклад + бонус


def settings_of(company):
    return BizSettings.objects.filter(company=company).first() or BizSettings(company=company)


def _works(e, d):
    if not e.hired_on or e.hired_on > d:
        return False
    if e.status == Employee.Status.DISMISSED:
        return bool(e.dismissed_on) and e.dismissed_on >= d
    return True


def month_report(company, year, month, today=None):
    today = today or date.today()
    first = date(year, month, 1)
    last = date(year, month, calendar.monthrange(year, month)[1])
    upto = min(last, today)  # текущий месяц считаем по сегодняшний день
    future = first > today
    s = settings_of(company)
    bm = BizMonth.objects.filter(company=company, year=year, month=month).first() or BizMonth(company=company, year=year, month=month)

    emps = list(Employee.objects.filter(company=company, hired_on__isnull=False).select_related("unit__position", "unit__branch").defer("photo"))
    units = list(StaffUnit.objects.filter(company=company).select_related("position", "branch"))

    start_n = sum(1 for e in emps if _works(e, first))
    end_n = 0 if future else sum(1 for e in emps if _works(e, upto))
    avg_n = (start_n + end_n) / 2
    hires = [] if future else [e for e in emps if first <= e.hired_on <= upto]
    leavers = [] if future else [e for e in emps if e.status == Employee.Status.DISMISSED and e.dismissed_on and first <= e.dismissed_on <= upto]
    early = [e for e in leavers if (e.dismissed_on - e.hired_on).days <= EARLY_DAYS]
    turnover = round(len(leavers) / avg_n * 100, 1) if avg_n else None
    plan_units = sum(u.units for u in units)

    # Оклады: только сумы, валютные оклады в расчёт не смешиваем
    pays, other_cur = [], 0
    for e in emps:
        if future or not _works(e, upto):
            continue
        if e.salary is not None and e.salary_cur != "UZS":
            other_cur += 1
            continue
        pay = e.salary if e.salary is not None else (e.unit.salary if e.unit_id else None)
        if pay:
            pays.append(pay)
    avg_pay = sum(pays) / len(pays) if pays else None
    place_month = avg_pay * (1 + s.oncost_pct / 100) if avg_pay else None  # стоимость рабочего места в месяц
    place_day = place_month / s.work_days if place_month and s.work_days else None
    payroll = sum(pays) * (1 + s.oncost_pct / 100) if pays else None

    # Простой вакансий: по дням месяца считаем незанятые штатные единицы
    vac_days, vac_rows = 0, []
    if not future:
        by_unit = {}
        for e in emps:
            if e.unit_id:
                by_unit.setdefault(e.unit_id, []).append(e)
        days = [date(year, month, d) for d in range(1, upto.day + 1)]
        for u in units:
            staff = by_unit.get(u.pk, [])
            n = sum(max(0, u.units - sum(1 for e in staff if _works(e, d))) for d in days)
            if n:
                vac_days += n
                vac_rows.append({"unit": u, "days": n})
        vac_rows.sort(key=lambda r: -r["days"])

    revenue, margin = bm.revenue, bm.margin_pct
    days_n = upto.day if not future else last.day
    profit_day_place = revenue / days_n / plan_units * margin / 100 if revenue and margin and plan_units else None

    one_leave = None
    if place_month:
        one_leave = s.hire_cost + s.mentor_days * place_day + s.ramp_pct / 100 * place_month + s.offboard_cost
    losses = [
        {"key": "turnover", "n": len(leavers), "sum": round(one_leave * len(leavers)) if one_leave is not None else None, "one": round(one_leave) if one_leave else None},
        {"key": "vacancy", "n": vac_days, "sum": round(profit_day_place * vac_days) if profit_day_place is not None else None, "one": round(profit_day_place) if profit_day_place else None},
        {"key": "unworked", "n": bm.unworked_days, "sum": round(place_day * bm.unworked_days) if place_day is not None else None, "one": round(place_day) if place_day else None},
        {"key": "overtime", "n": None, "sum": bm.overtime_cost, "one": None},
    ]
    total = sum(x["sum"] or 0 for x in losses)
    top = max((x["sum"] or 0 for x in losses), default=0)
    for x in losses:
        x["bar"] = round((x["sum"] or 0) / top * 100) if top else 0
        x["share"] = round((x["sum"] or 0) / total * 100) if total else 0

    plan = [p for p in (bm.plan or []) if p.get("what")]
    effect = sum(int(p.get("effect") or 0) for p in plan)
    return {
        "year": year, "month": month, "first": first, "last": last, "upto": upto, "future": future, "partial": upto < last and not future,
        "s": s, "bm": bm,
        "start_n": start_n, "end_n": end_n, "avg_n": avg_n, "plan_units": plan_units, "gap": plan_units - end_n,
        "hires": hires, "leavers": leavers, "early": early, "turnover": turnover,
        "early_pct": round(len(early) / len(leavers) * 100) if leavers else None,
        "avg_pay": round(avg_pay) if avg_pay else None, "place_month": round(place_month) if place_month else None,
        "place_day": round(place_day) if place_day else None, "payroll": round(payroll) if payroll else None, "other_cur": other_cur,
        "revenue": revenue, "margin": margin,
        "payroll_share": round(payroll / revenue * 100, 1) if payroll and revenue else None,
        "rev_per_emp": round(revenue / avg_n) if revenue and avg_n else None,
        "losses": losses, "total": total, "incomplete": any(x["sum"] is None for x in losses), "vac_days": vac_days, "vac_rows": vac_rows[:5],
        "plan": plan, "effect": effect, "effect_year": effect * 12,
        "loss_share": round(total / revenue * 100, 1) if revenue and total else None,
    }


def sales_branches(company):
    """Филиалы, где есть должность «Консультант» — т.е. торговые точки, по которым ведём продажи."""
    ids = StaffUnit.objects.filter(company=company, position__name__in=KONS).values_list("branch_id", flat=True).distinct()
    return list(Branch.objects.filter(company=company, pk__in=list(ids)).order_by("name"))


def filial_report(company, year, month, today=None):
    """Эффективность в разрезе филиалов: общие числа и средние на одного консультанта.

    Продажи (выручка, прибыль, чеки) вводит HR раз в месяц из AZEER, по каждому филиалу.
    Число консультантов и фонд оплаты программа берёт сама из кадрового учёта.
    """
    first = date(year, month, 1)
    last = date(year, month, calendar.monthrange(year, month)[1])
    bfs = list(BizFilial.objects.filter(company=company, year=year, month=month).select_related("branch"))
    if not any(bf.revenue for bf in bfs):
        return None
    emps = list(Employee.objects.filter(company=company, hired_on__isnull=False).select_related("unit__position", "unit__branch").defer("photo"))

    def worked_in_month(e):
        """Работал хотя бы один день месяца — включая тех, кто уволился в течение месяца."""
        if not e.hired_on or e.hired_on > last:
            return False
        if e.status == Employee.Status.DISMISSED:
            return bool(e.dismissed_on) and e.dismissed_on >= first
        return True

    def branch_staff(bid):
        return [e for e in emps if e.unit_id and e.unit.branch_id == bid and worked_in_month(e)]

    def branch_payroll(staff):
        pay = 0
        for e in staff:
            if e.salary is not None and e.salary_cur != "UZS":
                continue
            p = e.salary if e.salary is not None else (e.unit.salary if e.unit_id else None)
            if p:
                pay += p
        return pay

    rows, tot = [], {"revenue": 0, "profit": 0, "checks": 0, "kons": 0, "pay": 0}
    for bf in sorted(bfs, key=lambda b: b.branch.name):
        if not bf.revenue:
            continue
        # эффективность считаем только по продавцам (консультантам), без остального персонала
        konsers = [e for e in branch_staff(bf.branch_id) if e.unit.position and e.unit.position.name in KONS]
        kons = len(konsers)
        fiks = branch_payroll(konsers)  # сумма окладов (фикса) консультантов
        rev, pr, ch = bf.revenue, bf.profit, bf.checks
        real_pay = (fiks + rev * KONS_BONUS_PCT / 100) if fiks else None  # реальная оплата = фикса + 1% бонус от продаж
        rows.append({
            "branch": bf.branch, "revenue": rev, "profit": pr, "checks": ch,
            "margin": round(pr / rev * 100, 1) if rev and pr else None,
            "avg_check": round(rev / ch) if rev and ch else None,
            "kons": kons,
            "chek_per_kons": round(ch / kons) if ch and kons else None,
            "rev_per_kons": round(rev / kons) if rev and kons else None,
            "profit_per_kons": round(pr / kons) if pr and kons else None,
            "pay": round(real_pay) if real_pay else None,
            "rev_per_pay": round(rev / real_pay, 1) if rev and real_pay else None,
        })
        tot["revenue"] += rev or 0
        tot["profit"] += pr or 0
        tot["checks"] += ch or 0
        tot["kons"] += kons
        tot["pay"] += fiks
    if not rows:
        return None
    pay_all = tot["pay"] + tot["revenue"] * KONS_BONUS_PCT / 100
    summary = {
        "revenue": tot["revenue"], "profit": tot["profit"], "checks": tot["checks"], "kons": tot["kons"],
        "margin": round(tot["profit"] / tot["revenue"] * 100, 1) if tot["revenue"] and tot["profit"] else None,
        "avg_check": round(tot["revenue"] / tot["checks"]) if tot["revenue"] and tot["checks"] else None,
        "chek_per_kons": round(tot["checks"] / tot["kons"]) if tot["checks"] and tot["kons"] else None,
        "rev_per_kons": round(tot["revenue"] / tot["kons"]) if tot["revenue"] and tot["kons"] else None,
        "profit_per_kons": round(tot["profit"] / tot["kons"]) if tot["profit"] and tot["kons"] else None,
        "pay": round(pay_all) if pay_all else None,
        "rev_per_pay": round(tot["revenue"] / pay_all, 1) if tot["revenue"] and pay_all else None,
    }
    return {"rows": rows, "summary": summary}


def shift(year, month, k):
    i = year * 12 + month - 1 + k
    return i // 12, i % 12 + 1


def trend(company, year, month, n=6, today=None):
    out = []
    for k in range(-(n - 1), 1):
        y, m = shift(year, month, k)
        r = month_report(company, y, m, today)
        out.append({"y": y, "m": m, "hires": len(r["hires"]), "leavers": len(r["leavers"]), "end_n": r["end_n"], "total": r["total"]})
    top = max((x["total"] for x in out), default=0)
    topn = max((max(x["hires"], x["leavers"]) for x in out), default=0)
    for x in out:
        x["h"] = round(x["total"] / top * 100) if top else 0
        x["hh"] = round(x["hires"] / topn * 100) if topn else 0
        x["lh"] = round(x["leavers"] / topn * 100) if topn else 0
    return out


def insights(r, prev):
    """Два-три вывода простым языком: что в цифрах месяца требует внимания."""
    out = []
    lv = len(r["leavers"])
    # «текучесть выросла» показываем только при реальной базе прошлого месяца (>0), иначе «с 0%» вводит в заблуждение
    if r["turnover"] and prev["turnover"] and r["turnover"] > prev["turnover"] and lv:
        out.append(("turnover_up", {"a": prev["turnover"], "b": r["turnover"]}))
    if r["payroll_share"] is not None and prev["payroll_share"] is not None and r["payroll_share"] > prev["payroll_share"]:
        out.append(("payroll_up", {"a": prev["payroll_share"], "b": r["payroll_share"]}))
    if r["gap"] > 0 and not r["future"]:
        out.append(("gap", {"a": r["gap"]}))
    if not r["revenue"]:
        out.append(("no_revenue", {}))
    return out[:4]
