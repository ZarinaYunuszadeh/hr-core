"""AI-помощник: отвечает на любые вопросы, но всегда помечает, откуда взят ответ.

Работает, только если задан ключ ANTHROPIC_API_KEY. В запрос уходят данные,
которые пользователь и так видит по своей роли; телефоны и даты рождения не передаются.
"""
import json
import os
import urllib.request

from . import scope
from .models import Attachment, Employee

SYSTEM = """Ты помощник HR-менеджера внутри кадровой программы. Отвечай по-русски, кратко и по делу, на любой вопрос.
В конце КАЖДОГО ответа отдельной строкой укажи источник одной из трёх меток:
[Из программы] — если ответ взят из блока ДАННЫЕ ПРОГРАММЫ ниже;
[Из документа: название или статья] — если ответ взят из блока ДОКУМЕНТЫ ниже;
[Общий ответ, не проверено] — во всех остальных случаях, включая нормы закона, которых нет в блоке ДОКУМЕНТЫ.
Не выдумывай данные о сотрудниках: если их нет в блоке ДАННЫЕ ПРОГРАММЫ, скажи, что в программе этого нет.
Для юридических вопросов добавляй: «Перед официальным решением сверьте с действующей редакцией на lex.uz».
Ты ничего не меняешь в программе: можешь только подсказать, какой документ оформить."""


def enabled():
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


def build_context(user):
    emps = scope.employees_for(user).exclude(status=Employee.Status.DISMISSED)
    units = list(scope.units_for(user))
    lines = [f"Компания: {user.company.name}. Сотрудников: {emps.count()}. Штатных единиц: {sum(u.units for u in units)}."]
    lines.append("Сотрудники (ФИО; должность; филиал; дата приёма; состояние):")
    for e in emps[:300]:
        lines.append(f"- {e.full_name}; {e.unit.position if e.unit else '—'}; {e.unit.branch if e.unit else '—'}; {e.hired_on:%d.%m.%Y}; {e.get_status_display()}" if e.hired_on else f"- {e.full_name}")
    lines.append("Штатное расписание (филиал; должность; единиц; занято; вакантно):")
    for u in units:
        lines.append(f"- {u.branch}; {u.position}; {u.units}; {u.occupied}; {u.vacant}")
    docs = ["ДОКУМЕНТЫ (профили должностей и названия файлов архива):"]
    seen = set()
    for u in units:
        p = u.position
        if p.pk in seen or not (p.purpose or p.duties or p.requirements):
            continue
        seen.add(p.pk)
        docs.append(f"Профиль должности «{p.name}». Цель: {p.purpose} Задачи: {p.duties} Требования: {p.requirements}")
    for a in Attachment.objects.filter(company=user.company).only("title")[:100]:
        docs.append(f"Файл в архиве: {a.title}")
    return "ДАННЫЕ ПРОГРАММЫ\n" + "\n".join(lines) + "\n\n" + "\n".join(docs)


def call_api(system, question):
    body = json.dumps({"model": os.environ.get("AI_MODEL", "claude-haiku-5-5"), "max_tokens": 900, "system": system,
                       "messages": [{"role": "user", "content": question}]}).encode()
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=body, headers={
        "content-type": "application/json", "x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01"})
    with urllib.request.urlopen(req, timeout=40) as r:
        data = json.loads(r.read())
    return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")


def answer(user, question):
    question = question.strip()[:1000]
    if not question:
        return ""
    return call_api(SYSTEM + "\n\n" + build_context(user), question)
