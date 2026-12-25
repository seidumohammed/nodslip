from datetime import date, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from django.core.cache import cache
from django.db import connections
from django.test import Client, override_settings
from django.utils import timezone

from people.directory import Directory
from people.models import Department, Person, Role, RoleHolder
from people.services import create_company
from rules.services import publish
from rules.starting import STARTING_RULES, TWO_PEOPLE_ABOVE
from spending import purchases, services
from spending.budgets import Quarter, set_budget
from spending.models import SpendRequest
from spending.routes import next_step, route_of

PASSWORD = "a-long-test-password"
BOTH = ["default", "owner"]


def pytest_collection_modifyitems(items):
    """Every test asks for both database users.

    With only the website's user, no test database is made, and the
    tests would quietly use the one for development.
    """
    for item in items:
        mark = item.get_closest_marker("django_db")
        if mark and "databases" not in mark.kwargs:
            both = pytest.mark.django_db(databases=BOTH, **mark.kwargs)
            item.add_marker(both, append=False)


@pytest.fixture(scope="session", autouse=True)
def plain_http():
    """The browser's test server has no HTTPS.

    It starts before the settings for each test, and remembers this one.
    """
    with override_settings(SECURE_SSL_REDIRECT=False):
        yield


@pytest.fixture(autouse=True)
def fast_and_isolated(settings):
    settings.PASSWORD_HASHERS = [
        "django.contrib.auth.hashers.MD5PasswordHasher"
    ]
    settings.STORAGES = settings.STORAGES | {
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
        }
    }
    settings.SESSION_COOKIE_SECURE = settings.CSRF_COOKIE_SECURE = False
    cache.clear()  # Wrong passwords are counted in the cache.
    settings.MAIL_ON = False  # Whatever the .env file says.


@pytest.fixture(scope="session")
def django_db_setup(django_db_setup, django_db_blocker):
    """Let go of the test database, so its owner can remove it."""
    for name in BOTH:
        used = connections[name].settings_dict["NAME"]
        if not used.startswith("test_"):
            pytest.exit(f"These tests would use the database {used}.", 1)
    yield
    with django_db_blocker.unblock():
        connections["default"].close()


@pytest.fixture
def saved(transactional_db):
    """For tests that really save, instead of undoing everything.

    Only the database owner can clear up afterwards, and only after
    saying so.
    """
    owner("RESET nodslip.allow_delete")
    yield
    owner("SET nodslip.allow_delete = 'on'")


def owner(sql, params=None):
    with connections["owner"].cursor() as cursor:
        cursor.execute(sql, params)


def make_company(name="Studio"):
    """One person for each role, a small team and another manager.

    Follows the starting rules, so a small request needs only the
    manager and a larger one needs more people.
    """
    company = create_company(name)
    department = Department.objects.create(company=company, name="Events")

    def person(short, manager=None):
        return Person.objects.create_user(
            f"{short}@{name.lower()}.test",
            PASSWORD,
            company=company,
            department=department,
            manager=manager,
            name=f"{short.title()} of {name}",
            job_title="Tester",
        )

    chief = person("chief")
    head = person("head", chief)
    manager = person("manager", head)
    director = person("director", chief)
    finance = person("finance", director)
    it = person("it", chief)
    admin = person("admin", chief)
    admin.is_admin = True
    admin.save()
    department.head = head
    department.save()
    for role, holder in {
        Role.CHIEF_EXECUTIVE: chief,
        Role.FINANCE_DIRECTOR: director,
        Role.FINANCE_LEAD: finance,
        Role.IT_LEAD: it,
    }.items():
        RoleHolder.objects.create(company=company, role=role, person=holder)
    # Enough for every test that is not about budgets.
    set_budget(director, department, Quarter.of(soon()), 1_000_000_00)
    publish(company, it, STARTING_RULES, "First.", TWO_PEOPLE_ABOVE)
    return SimpleNamespace(
        company=company,
        department=department,
        chief=chief,
        head=head,
        manager=manager,
        director=director,
        finance=finance,
        it=it,
        admin=admin,
        ama=person("ama", manager),
        esi=person("esi", manager),
        other=person("other", chief),
    )


@pytest.fixture
def studio(db):
    return make_company()


def soon() -> date:
    return timezone.localdate() + timedelta(days=7)


def contents(person, **changes):
    return {
        "title": "Cable covers",
        "reason": "People tripped twice.",
        "supplier": services.supplier_named(person.company, "Brightwell"),
        "category": "equipment",
        "amount_pesewas": 420_00,
        "needed_on": soon(),
    } | changes


def draft(person, **changes):
    return services.save_draft(person, uuid4(), contents(person, **changes))


def sent(person, **changes):
    return services.send(person, draft(person, **changes))


def approve_all(request):
    """Everyone on the route says yes. Returns who was asked."""
    asked = []
    while request.status == SpendRequest.Status.WAITING:
        directory = Directory(request.company_id)
        step = next_step(route_of(request, directory))
        asked.append(step.person)
        request = services.decide(
            step.person, request, "approved", step=step.position
        )
    return asked


PNG = b"\x89PNG\r\n\x1a\n" + b"picture"


def bought(person, pesewas=400_00, **changes):
    """Asked, approved and recorded, with one receipt."""
    request = sent(person, **changes)
    approve_all(request)
    today = timezone.localdate()
    request = purchases.record_purchase(person, request, pesewas, today)
    purchases.add_receipt(person, request, "receipt.png", PNG)
    return request


def signed_in(person):
    client = Client()
    client.force_login(person)
    return client


def person_of(client):
    return Person.objects.get(pk=client.session["_auth_user_id"])


def text_of(answer):
    return answer.content.decode()
