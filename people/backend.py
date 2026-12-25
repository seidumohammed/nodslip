from django.contrib.auth.backends import ModelBackend

from .models import Person


class PersonBackend(ModelBackend):
    """Reads the company with the person: every page needs both."""

    def get_user(self, user_id):
        return (
            Person.objects.select_related("company")
            .filter(pk=user_id, is_active=True)
            .first()
        )
