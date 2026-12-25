"""The pages for questions, changes, deputies and administrators."""

from datetime import timedelta

import pytest
from django.utils import timezone

from people.models import Deputy, RoleHolder
from people.services import leave
from spending import services

from .conftest import BOTH, draft, make_company, sent, signed_in
from .test_pages import filled, page

pytestmark = pytest.mark.django_db(databases=BOTH)


def text_of(answer):
    return answer.content.decode()


def test_asking_and_replying(studio):
    request = sent(studio.ama)
    manager = signed_in(studio.manager)
    empty = manager.post(page(request, "ask"), {"revision": 1})
    assert empty.status_code == 422
    assert "Write your question first" in text_of(empty)
    form = {"revision": 1, "reason": "Why six?"}
    assert manager.post(page(request, "ask"), form).status_code == 302
    ama = signed_in(studio.ama)
    assert "Someone asked you a question" in text_of(ama.get("/"))
    assert "Why six?" in text_of(ama.get(page(request)))
    answer = {"question": request.questions.get().pk, "text": "One each."}
    ama.post(page(request, "reply"), answer)
    assert "asked you a question" not in text_of(ama.get("/"))
    assert "One each." in text_of(manager.get(page(request)))
    assert (
        signed_in(studio.esi).post(page(request, "ask"), form).status_code
        == 404
    )


def test_changing_from_the_form(studio):
    request = sent(studio.ama)
    ama = signed_in(studio.ama)
    shown = text_of(ama.get(page(request, "edit")))
    assert "Change NS-0001" in shown
    assert 'value="420.00"' in shown
    new = filled(send="1", revision=1, amount_pesewas="900")
    seen = text_of(ama.post(page(request, "edit"), new, follow=True))
    assert "was changed and sent again" in seen
    assert "GH₵\u00a0420.00 became GH₵\u00a0900.00" in seen
    request.refresh_from_db()
    assert (request.revision, request.number) == (2, 1)
    stale = ama.post(
        page(request, "edit"),
        filled(send="1", revision=1, amount_pesewas="950"),
    )
    assert stale.status_code == 422
    assert "another window" in text_of(stale)


def test_the_route_does_not_count_the_request_being_changed(studio):
    request = sent(studio.ama)
    answer = signed_in(studio.ama).post(
        "/requests/route", filled(key=request.pk, amount_pesewas="450")
    )
    assert "Head of Studio" not in text_of(answer)


def test_only_the_requester_can_open_the_change_form(studio):
    request = sent(studio.ama)
    manager = signed_in(studio.manager)
    for answer in (
        manager.get(page(request, "edit")),
        manager.post(page(request, "edit"), filled(send="1", revision=1)),
    ):
        assert answer.url == page(request)
    request.refresh_from_db()
    assert request.revision == 1


def test_being_away(studio):
    request = sent(studio.ama)
    today = timezone.localdate().isoformat()
    manager = signed_in(studio.manager)
    form = {"deputy": studio.esi.pk, "starts_on": today, "ends_on": today}
    assert manager.post("/away", {}).status_code == 422
    assert manager.post("/away", form).status_code == 302
    esi = signed_in(studio.esi)
    assert "Manager of Studio, who is away" in text_of(esi.get("/to-decide"))
    assert "Manager of Studio" in text_of(esi.get("/away"))
    assert esi.get(page(request)).status_code == 200
    period = Deputy.objects.get()
    cancel = f"/away/{period.pk}/cancel"
    assert esi.post(cancel).status_code == 404
    assert manager.post(cancel).status_code == 302
    assert esi.get(page(request)).status_code == 404


def test_a_deputy_from_another_company_is_refused(studio):
    rival = make_company("Rival")
    today = timezone.localdate().isoformat()
    form = {"deputy": rival.ama.pk, "starts_on": today, "ends_on": today}
    assert signed_in(studio.manager).post("/away", form).status_code == 422
    assert not Deputy.objects.exists()


def test_people_pages_are_for_administrators(studio):
    addresses = ["/people", f"/people/{studio.esi.pk}", "/posts/role:it_lead"]
    for who, status in [("chief", 404), ("admin", 200)]:
        client = signed_in(getattr(studio, who))
        for address in addresses:
            assert client.get(address).status_code == status, address
    rival = make_company("Rival")
    client = signed_in(rival.admin)
    assert client.get(f"/people/{studio.esi.pk}").status_code == 404
    head = f"/posts/head:{studio.department.pk}"
    assert client.get(head).status_code == 404


def test_a_leaver_is_signed_out_at_once(studio):
    manager = signed_in(studio.manager)
    assert manager.get("/").status_code == 200
    answer = signed_in(studio.admin).post(
        f"/people/{studio.manager.pk}",
        {"leave": "1", "successor": studio.other.pk},
    )
    assert answer.url == "/people"
    assert manager.get("/to-decide").url.startswith("/sign-in")


def test_stuck_requests_are_shown_without_their_contents(studio):
    request = sent(studio.ama, title="Private thing")
    leave(studio.admin, studio.manager)
    admin = signed_in(studio.admin)
    text = text_of(admin.get("/people"))
    assert "NS-0001 from Ama of Studio: waits for a manager" in text
    assert "Private thing" not in text
    assert admin.get(page(request)).status_code == 404
    post = f"/posts/manager:{studio.ama.pk}"
    admin.post(post, {"person": studio.other.pk})
    assert "Stuck" not in text_of(admin.get("/people"))
    assert "Private thing" in text_of(
        signed_in(studio.other).get("/to-decide")
    )


def test_an_administrator_is_not_offered_to_themselves(studio):
    admin = signed_in(studio.admin)
    assert "Admin of Studio, Tester" not in text_of(
        admin.get("/posts/role:it_lead")
    )
    answer = admin.post("/posts/role:it_lead", {"person": studio.admin.pk})
    assert answer.status_code == 422
    assert RoleHolder.objects.get(role="it_lead").person == studio.it


def test_a_late_request_says_why_the_manager_can_answer(studio):
    long_ago = timezone.now() - timedelta(days=10)
    services.send(studio.ama, draft(studio.ama), long_ago)
    text = text_of(signed_in(studio.head).get("/to-decide"))
    assert "has not answered in 3 working days" in text
