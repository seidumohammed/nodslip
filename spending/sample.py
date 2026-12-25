"""A made-up company to look around in.

Every request goes through the same functions the website uses, so the
sample history is real history.
"""

from base64 import b64decode
from datetime import timedelta
from uuid import uuid4

from django.contrib.auth.hashers import make_password
from django.db import transaction
from django.utils import timezone

from people.directory import Directory
from people.models import Department, Person, Role, RoleHolder
from people.services import leave, name_deputy
from rules.matching import Rule
from rules.services import publish
from rules.starting import STARTING_RULES, TWO_PEOPLE_ABOVE
from spending import services
from spending.budgets import Quarter, set_budget
from spending.purchases import (
    add_receipt,
    check_purchase,
    record_purchase,
    version_of,
)
from spending.routes import next_step, route_of

COMPANY = "Larkfield Studio"
# Name, department, job, manager. Everyone is invented.
PEOPLE = [
    ("Nana Adomako", "Operations", "Chief executive", None),
    ("Efua Sarpong", "Operations", "Finance director", "Nana Adomako"),
    ("Yaw Darko", "Events", "Head of Events", "Nana Adomako"),
    ("Abena Frimpong", "Design", "Head of Design", "Nana Adomako"),
    ("Kwame Osei", "Sales", "Head of Sales", "Nana Adomako"),
    ("Kofi Mensah", "Events", "Production manager", "Yaw Darko"),
    ("Ama Owusu", "Events", "Event producer", "Kofi Mensah"),
    ("Esi Boateng", "Events", "Stage technician", "Kofi Mensah"),
    ("Kojo Asante", "Design", "Senior designer", "Abena Frimpong"),
    ("Akua Badu", "Design", "Illustrator", "Kojo Asante"),
    ("Baaba Nyarko", "Sales", "Sales manager", "Kwame Osei"),
    ("Adjoa Tetteh", "Sales", "Account manager", "Baaba Nyarko"),
    ("Selorm Agbeko", "People", "Head of People", "Efua Sarpong"),
    ("Maame Ofori", "Operations", "Finance lead", "Efua Sarpong"),
    ("Kwesi Appiah", "Operations", "IT lead", "Nana Adomako"),
]
ADMIN = "Selorm Agbeko"
HEADS = {
    "Operations": "Nana Adomako",
    "Events": "Yaw Darko",
    "Design": "Abena Frimpong",
    "Sales": "Kwame Osei",
    "People": "Selorm Agbeko",
}
HOLDERS = {
    Role.IT_LEAD: "Kwesi Appiah",
    Role.FINANCE_LEAD: "Maame Ofori",
    Role.FINANCE_DIRECTOR: "Efua Sarpong",
    Role.CHIEF_EXECUTIVE: "Nana Adomako",
}
# Cedis for each quarter. Two requests compete for the Events money.
BUDGETS = {
    "Design": 6000,
    "Events": 10000,
    "Operations": 8000,
    "People": 1000,
    "Sales": 3000,
}
# Days ago, rules, the "two people" limit, note.
VERSIONS = [
    (90, [Rule(Role.MANAGER)], None, "The manager decides."),
    (44, STARTING_RULES, TWO_PEOPLE_ABOVE,
     "Larger amounts, software and new suppliers need more people."),
]  # fmt: skip
# Who, days ago, title, supplier, type, cedis, reason, what happened,
# and the reason given. "waiting 1" means one person has said yes.
REQUESTS = [
    ("Ama Owusu", 70, "Chairs for the winter gala", "Oakline Hire", "venue",
     3200, "We need 160 chairs. The venue has only 40.", "approved", ""),
    ("Akua Badu", 55, "Drawing tablet", "Pixelhouse", "equipment", 2450,
     "My tablet no longer charges and repair costs more than half of this.",
     "approved", "Please record the old one as broken."),
    ("Adjoa Tetteh", 48, "Client dinner for ten", "The Copper Table",
     "venue", 1900, "To thank the Meridian team at the end of the project.",
     "refused", "Lunch for five would be fine. Please ask again."),
    ("Adjoa Tetteh", 46, "Client lunch for five", "The Copper Table",
     "venue", 700, "A smaller thank-you for the Meridian team.", "approved",
     ""),
    ("Esi Boateng", 40, "Radio headsets, set of six", "Brightwell Hire",
     "equipment", 1150, "Phones do not work backstage at the harbour hall.",
     "approved", ""),
    ("Kojo Asante", 33, "Font licence for the Orbit rebrand", "Typeworks",
     "software", 860, "The client chose this typeface.", "approved", ""),
    ("Ama Owusu", 27, "Portable stage", "Brightwell Hire", "equipment", 5400,
     "For the open-air launch.", "withdrawn", ""),
    ("Selorm Agbeko", 21, "First aid course", "Safehands Training",
     "training", 1600, "Two certificates run out next month.", "approved",
     "The office cannot open without a trained first aider."),
    ("Kofi Mensah", 16, "Van hire for the harbour show", "Northway Vans",
     "services", 980, "Two trips to move the lighting desk and cables.",
     "approved", ""),
    ("Akua Badu", 12, "Sample prints on five papers", "Inkwell Press",
     "print", 340, "The client wants to feel the paper before choosing.",
     "refused", "Inkwell sends sample books for free. Ask them first."),
    ("Kojo Asante", 6, "Second monitor", "Pixelhouse", "equipment", 1290,
     "Checking layouts side by side takes too long on one screen.",
     "waiting", ""),
    ("Kofi Mensah", 5, "Sound desk for the spring launch", "Harbour Sound",
     "equipment", 7000, "Ours has only eight channels. The band needs 24.",
     "waiting 1", ""),
    ("Esi Boateng", 4, "Cable covers", "Brightwell Hire", "equipment", 420,
     "People tripped twice at the last show.", "waiting", ""),
    ("Kofi Mensah", 3, "Smoke machine", "Brightwell Hire", "equipment", 2100,
     "The hired one leaked and the client noticed.", "waiting", ""),
    ("Ama Owusu", 2, "Stage lights for the spring launch", "Brightwell Hire",
     "equipment", 7800,
     "Twelve lights and a desk for two days. The hall has no stage lighting"
     " of its own, and the client is filming.", "waiting 2", ""),
    ("Ama Owusu", 1, "Floor tape, twelve rolls", "Brightwell Hire",
     "equipment", 360, "We used the last roll at the harbour show.",
     "waiting", ""),
    ("Ama Owusu", 0, "Printed programmes", "", "print", None, "", "draft",
     ""),
]  # fmt: skip

# Days ago, title, cedis, whether there is a receipt, note, and what
# finance said.
PURCHASES = [
    (43, "Client lunch for five", 640, True, "", "right"),
    (37, "Radio headsets, set of six", 1150, True, "", "right"),
    (12, "Van hire for the harbour show", 910, True, "", ""),
    (9, "First aid course", 1500, False, "", "Please add the invoice."),
]
# The smallest picture there is. Enough to show a file in the list.
RECEIPT = b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQ"
    "DwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


@transaction.atomic
def fill(company, password=None, tag=""):
    """Put people, rules, budgets and requests in an empty company.

    Nobody can sign in with a password unless one is given. The tag
    keeps email addresses different in every copy.
    """
    password = make_password(password)
    departments = {}
    people = {}
    for name, department, job, manager in PEOPLE:
        if department not in departments:
            departments[department] = Department.objects.create(
                company=company, name=department
            )
        people[name] = Person.objects.create(
            company=company,
            department=departments[department],
            manager=people.get(manager),
            email=f"{name.split()[0].lower()}{tag}@example.com",
            name=name,
            job_title=job,
            password=password,
            is_admin=name == ADMIN,
        )
    for name, head in HEADS.items():
        departments[name].head = people[head]
        departments[name].save()
    for role, name in HOLDERS.items():
        RoleHolder.objects.create(
            company=company, role=role, person=people[name]
        )
    now = timezone.now()
    todo = [
        (now - timedelta(days=days), "publish", company, version)
        for days, *version in VERSIONS
    ]
    for name in BUDGETS:
        todo.append((now - timedelta(days=95), "budget", name, now))
    # Baaba left, and Kwame took over. Kofi is away this week.
    todo.append((now - timedelta(days=30), "leave", "Baaba", "Kwame"))
    todo.append((now - timedelta(days=1), "away", "Kofi", "Esi"))
    for days, *bought in PURCHASES:
        todo.append((now - timedelta(days=days), "buy", None, bought))
    # Yaw wants to know more about the smoke machine.
    todo.append((now - timedelta(days=2), "question", "Yaw", "Smoke machine"))
    by_first_name = {name.split()[0]: p for name, p in people.items()}
    for row in REQUESTS:
        sent = now - timedelta(days=row[1], hours=1)
        key = uuid4()
        todo.append((sent, "ask", key, row))
        if row[7] not in ("waiting", "draft"):
            todo.append((sent + timedelta(hours=26), "finish", key, row))
    for at, step, key, row in sorted(todo, key=lambda item: item[0]):
        if step == "publish":
            rules, limit, note = row
            publish(key, people[ADMIN], rules, note, limit, at)
        elif step == "budget":
            set_quarters(
                people[HOLDERS[Role.FINANCE_DIRECTOR]],
                departments[key],
                at,
                row,
            )
        elif step == "leave":
            leave(people[ADMIN], by_first_name[key], by_first_name[row], at)
        elif step == "away":
            first = timezone.localdate(at)
            name_deputy(
                by_first_name[key],
                by_first_name[key],
                by_first_name[row],
                first,
                first + timedelta(days=8),
                at,
            )
        elif step == "question":
            request = services.SpendRequest.objects.get(
                company=company, title=row
            )
            text = "Could we hire one again from someone else?"
            services.ask(by_first_name[key], request, text, at=at)
        elif step == "buy":
            buy(company, people, row, at)
        elif step == "ask":
            ask(people[row[0]], key, row, at)
        else:
            finish(people[row[0]], key, row, at)


def set_quarters(director, department, at, now):
    """The same amount for each quarter from then to the next one."""
    quarter = Quarter.of(timezone.localdate(at))
    last = Quarter.of(timezone.localdate(now)).next
    while quarter <= last:
        amount = BUDGETS[department.name] * 100
        set_budget(director, department, quarter, amount, at=at)
        quarter = quarter.next


def needed_on(ending, at):
    """Waiting requests share a day, so they share a budget."""
    start = timezone.now() if ending.startswith("waiting") else at
    return timezone.localdate(start) + timedelta(days=21)


def ask(person, key, row, at):
    _, _, title, supplier, category, cedis, reason, ending, _ = row
    contents = {
        "title": title,
        "reason": reason,
        "supplier": supplier
        and services.supplier_named(person.company, supplier),
        "category": category,
        "amount_pesewas": cedis and cedis * 100,
        "needed_on": needed_on(ending, at),
    }
    contents["supplier"] = contents["supplier"] or None
    draft = services.save_draft(person, key, contents, at)
    if ending != "draft":
        services.send(person, draft, at)


def buy(company, people, row, at):
    title, cedis, has_receipt, note, answer_ = row
    request = services.SpendRequest.objects.get(company=company, title=title)
    person = request.requester
    record_purchase(
        person, request, cedis * 100, timezone.localdate(at), note, at
    )
    if has_receipt:
        add_receipt(person, request, "receipt.png", RECEIPT, at)
    if answer_:
        why = "" if answer_ == "right" else answer_
        request.refresh_from_db()
        check_purchase(
            people[HOLDERS[Role.FINANCE_LEAD]],
            request,
            version_of(request),
            why,
            at + timedelta(hours=3),
        )


def finish(person, key, row, at):
    request = services.SpendRequest.objects.get(pk=key)
    if row[7] == "withdrawn":
        services.withdraw(person, request, at)
    else:
        answer(request, row[7], row[8], at)


def answer(request, ending, reason, at):
    """Let each person on the route answer in turn, two hours apart.

    The reason belongs to the first answer, or to going over budget.
    """
    word, _, count = ending.partition(" ")
    outcome = "approved" if word == "waiting" else word
    answers = 0
    while request.status == "waiting" and answers != int(count or -1):
        directory = Directory(request.company_id, at)
        route = route_of(request, directory)
        step = next_step(route)
        over = any(each.role == Role.OVER_BUDGET for each in route)
        said = reason if (step.role == Role.OVER_BUDGET) == over else ""
        request = services.decide(
            step.person, request, outcome, said, step.position, at=at
        )
        answers += 1
        reason = "" if said else reason
        at += timedelta(hours=2)
