"""Who holds each role at this moment."""

from django.utils import timezone

from .models import Department, Deputy, Person, Role, RoleHolder


class Directory:
    """Everyone in one company, read once and kept in memory.

    A page may ask about many requests. Reading everyone first keeps
    the number of database queries the same however many there are.
    """

    def __init__(self, company_id, now=None):
        self.now = now or timezone.now()
        self.company_id = company_id
        self.people = Person.objects.filter(company_id=company_id).in_bulk()
        self.heads = dict(
            Department.objects.filter(company_id=company_id).values_list(
                "pk", "head_id"
            )
        )
        self.holders = dict(
            RoleHolder.objects.filter(company_id=company_id).values_list(
                "role", "person_id"
            )
        )

        today = timezone.localdate(self.now)
        self.deputies = {
            period.person_id: period
            for period in Deputy.objects.filter(
                company_id=company_id,
                cancelled_at__isnull=True,
                starts_on__lte=today,
                ends_on__gte=today,
            )
        }

    def deputy_of(self, person, avoid=()):
        """Whoever stands in today. A deputy cannot pass the job on."""
        period = self.deputies.get(person.pk)
        deputy = period and self.active(period.deputy_id)
        return deputy if deputy and deputy.pk not in avoid else None

    def active(self, person_id):
        person = self.people.get(person_id)
        return person if person and person.is_active else None

    def next_up(self, person, avoid):
        """The next manager who may act, skipping those in `avoid`.

        Above the top there is nobody, so finance takes over there. The
        chief executive's own requests go to the finance director.
        """
        seen = {person.pk}
        above = self.people.get(person.manager_id)
        while above and above.pk not in seen:
            if above.is_active and above.pk not in avoid:
                return above
            seen.add(above.pk)
            above = self.people.get(above.manager_id)
        for role in (Role.FINANCE_DIRECTOR, Role.FINANCE_LEAD):
            holder = self.active(self.holders.get(role))
            if holder and holder.pk not in avoid:
                return holder
        return None

    def holder(self, role, requester, department_id):
        """Who must answer, or nobody if the role is empty.

        Nobody answers their own request: it goes to the next person up.
        """
        if role == Role.MANAGER:
            if requester.manager_id is None:
                return self.next_up(requester, {requester.pk})
            return self.active(requester.manager_id)
        if role == Role.OVER_BUDGET:
            role = Role.FINANCE_DIRECTOR
        if role == Role.DEPARTMENT_HEAD:
            person = self.active(self.heads.get(department_id))
        else:
            person = self.active(self.holders.get(role))
        if person and person.pk == requester.pk:
            return self.next_up(requester, {requester.pk})
        return person
