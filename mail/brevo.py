"""Sends email through Brevo's web address.

Render's free plan closes the ports that email normally uses, so this
goes over https like any other web request.
"""

import json
import urllib.error
import urllib.request
from email.utils import parseaddr

from django.core.mail.backends.base import BaseEmailBackend

ADDRESS = "https://api.brevo.com/v3/smtp/email"


class RefusedError(Exception):
    """Trying the same email again would not help."""


class Brevo(BaseEmailBackend):
    def __init__(self, *, key, **kwargs):
        super().__init__(**kwargs)
        self.key = key

    def send_messages(self, messages):
        for message in messages:
            self.send_one(message)
        return len(messages)

    def send_one(self, message):
        name, sender = parseaddr(message.from_email)
        body = {
            "sender": {"name": name or "Nodslip", "email": sender},
            "to": [{"email": address} for address in message.to],
            "subject": message.subject,
            "textContent": message.body,
        }
        request = urllib.request.Request(  # noqa: S310
            ADDRESS,
            json.dumps(body).encode(),
            {
                "api-key": self.key,
                "Content-Type": "application/json",
                "Accept": "application/json",
                # Some services turn away Python's usual name.
                "User-Agent": "nodslip",
            },
        )
        try:
            urllib.request.urlopen(request, timeout=15).close()  # noqa: S310
        except urllib.error.HTTPError as error:
            code = reason(error)
            if error.code == 400 and code == "invalid_parameter":
                raise RefusedError(code) from error
            raise OSError(f"Brevo answered {error.code} {code}") from error


def reason(error):
    """Brevo's short code. Its longer text can repeat the address."""
    try:
        return str(json.loads(error.read())["code"])[:60]
    except (ValueError, KeyError, TypeError, OSError):
        return ""
