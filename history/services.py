import hashlib
import json
from datetime import UTC

from django.db import transaction
from django.utils import timezone

from .models import ChainHead, Entry


def fingerprint(entry):
    """A hash of everything in the entry, and of the one before it."""
    contents = {
        "company": entry.company_id,
        "position": entry.position,
        "request": str(entry.request_id),
        "actor": entry.actor_id,
        "action": entry.action,
        "details": entry.details,
        "created_at": entry.created_at.astimezone(UTC).isoformat(),
        "previous": entry.previous,
    }
    text = json.dumps(contents, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def record(request, actor, action, details=None, at=None):
    """Add an entry about a request."""
    return _add(request.company_id, request, actor, action, details, at)


def record_about_company(actor, action, details, at=None):
    """Add an entry about people or budgets, not about a request."""
    return _add(actor.company_id, None, actor, action, details, at)


def _add(company_id, request, actor, action, details, at):
    """Must be in the same transaction as the change.

    The chain is always the last thing to be locked.
    """
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("Save the change and its history together.")
    head = ChainHead.objects.select_for_update(no_key=True).get(
        company_id=company_id
    )
    entry = Entry(
        company_id=company_id,
        position=head.position + 1,
        request=request,
        actor=actor,
        action=action,
        details=details or {},
        created_at=at or timezone.now(),
        previous=head.fingerprint,
    )
    entry.fingerprint = fingerprint(entry)
    entry.save(force_insert=True)
    head.position = entry.position
    head.fingerprint = entry.fingerprint
    head.save()
    return entry


def chain_problems(company):
    """Look for entries that were changed, removed, added or moved."""
    problems = []
    previous = ""
    position = 0
    entries = Entry.objects.filter(company=company).order_by("position")
    for entry in entries.iterator():
        position += 1
        if entry.position != position:
            problems.append(
                f"Entry {position} is missing: found {entry.position} next."
            )
            position = entry.position
        if entry.previous != previous:
            problems.append(
                f"Entry {position} does not follow the one before it."
            )
        if entry.fingerprint != fingerprint(entry):
            problems.append(f"Entry {position} was changed.")
        previous = entry.fingerprint
    head = ChainHead.objects.get(company=company)
    if (head.position, head.fingerprint) != (position, previous):
        problems.append(
            f"The history should end at entry {head.position}, but ends at"
            f" entry {position}."
        )
    return problems
