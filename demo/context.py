from collections import Counter

from people.models import Person
from spending.context import my_waiting
from spending.routes import open_question


def demo_bar(request):
    """Who the visitor can be, and who has something to do."""
    demo = getattr(request, "demo", None)
    if demo is None or not request.user.is_authenticated:
        return {}
    to_do = Counter()
    for waiting, step in my_waiting(request):
        if open_question(waiting):
            to_do[waiting.requester_id] += 1
        elif step:
            to_do.update(actor.person.pk for actor in step.actors)
    people = Person.objects.filter(company_id=demo.pk, is_active=True)
    return {
        "demo": demo,
        "demo_people": [
            (person, to_do[person.pk]) for person in people.order_by("name")
        ],
    }
