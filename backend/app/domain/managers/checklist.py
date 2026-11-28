"""The lead checklist (ELI-81): Kontaktanfrage · Anruf · E-Mail Vorstellung ·
Profile gesendet · FollowUp.

There is no checklist table. A box is DERIVED from what the record already
holds, so it cannot disagree with the history:

- ``contact_request`` — a note of kind `contact_request` (new in ELI-81).
- ``call`` — a call that REACHED the person: `business_call`, `client_call`
  or `conversation` (any stored spelling, e.g. "BD Call") whose outcome is
  empty or anything but `not_reached`/`voicemail`/`wrong_person`. An
  unanswered call is no Anruf (ELI-80), nor is one that reached somebody else.
- ``intro_email`` — a note of kind `intro_email` (new). Not `message`: a
  LinkedIn message is no introduction mail.
- ``profiles_sent`` — „Anonyme Profile gesendet“ (`profiles_sent`, ELI-61).
- ``follow_up`` — a note of kind `follow_up` (new), or a Wiedervorlage on
  this person marked done.

Each box carries the EARLIEST entry behind it — when the step was first
done, and by whom.

Ticking by hand (`tick`) files one ordinary note of the step's kind through
`service.log_interaction` — the same path as the composer, so the history
shows it, „Letzter Kontakt“ moves and Tracking counts it. A box that is
already done writes nothing. There is no untick: every box is backed by a
real note or Wiedervorlage, and this list never deletes one.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.activity.kpis import NOT_REACHED_OUTCOMES, spellings_for
from app.domain.common.enums import CallOutcome, InteractionType, normalise_interaction_type

STEPS: tuple[str, ...] = ("contact_request", "call", "intro_email", "profiles_sent", "follow_up")
StepKey = Literal["contact_request", "call", "intro_email", "profiles_sent", "follow_up"]

_CALL_KINDS = frozenset(
    {
        InteractionType.BUSINESS_CALL.value,
        InteractionType.CLIENT_CALL.value,
        InteractionType.CONVERSATION.value,
        # Retired before ELI-9, still on older rows.
        InteractionType.CALL.value,
    }
)
#: Outcomes after which the lead was NOT spoken to — no Anruf.
_NO_CALL_OUTCOMES = frozenset({*NOT_REACHED_OUTCOMES, CallOutcome.WRONG_PERSON.value})
_KIND_STEP = {
    InteractionType.CONTACT_REQUEST.value: "contact_request",
    InteractionType.INTRO_EMAIL.value: "intro_email",
    InteractionType.PROFILES_SENT.value: "profiles_sent",
    InteractionType.FOLLOW_UP.value: "follow_up",
}

#: What a hand tick files: the kind, and the note's text. The text is data
#: (it is the note), so it stays German in both languages.
MANUAL: dict[str, tuple[InteractionType, str]] = {
    "contact_request": (InteractionType.CONTACT_REQUEST, "Kontaktanfrage gesendet (Checkliste)"),
    "call": (InteractionType.BUSINESS_CALL, "Anruf (Checkliste)"),
    "intro_email": (InteractionType.INTRO_EMAIL, "E-Mail Vorstellung gesendet (Checkliste)"),
    "profiles_sent": (InteractionType.PROFILES_SENT, "Profile gesendet (Checkliste)"),
    "follow_up": (InteractionType.FOLLOW_UP, "FollowUp (Checkliste)"),
}


def step_of(kind: str | None, outcome: str | None) -> str | None:
    """Which box one note ticks, if any."""
    canonical = normalise_interaction_type(kind)
    if canonical in _CALL_KINDS:
        return None if outcome in _NO_CALL_OUTCOMES else "call"
    return _KIND_STEP.get(canonical)


#: Every stored spelling of a kind that can tick a box — so the page query
#: reads only those rows, not a lead's whole history.
_SPELLINGS = tuple(s.lower() for s in spellings_for(frozenset({*_CALL_KINDS, *_KIND_STEP})))


def _aware(value: dt.datetime | None) -> dt.datetime | None:
    return value.replace(tzinfo=dt.UTC) if value is not None and value.tzinfo is None else value


async def for_managers(
    session: AsyncSession, *, tenant_id: uuid.UUID, manager_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[dict]]:
    """Each manager's five boxes, for a whole page in three queries.

    Only this workspace's managers appear in the result: the ids are checked
    against `managers` under `tenant_id`, and every read filters on it.
    """
    from app.domain.followups.models import DONE, FollowUp
    from app.domain.managers.models import Manager, ManagerInteraction

    if not manager_ids:
        return {}
    held = set(
        (
            await session.execute(
                select(Manager.id).where(Manager.tenant_id == tenant_id, Manager.id.in_(manager_ids))
            )
        ).scalars()
    )
    if not held:
        return {}
    first: dict[uuid.UUID, dict[str, tuple[dt.datetime, str | None]]] = {m: {} for m in held}

    def keep(manager_id: uuid.UUID, step: str, at: dt.datetime | None, by: str | None) -> None:
        at = _aware(at)
        if at is None:
            return
        current = first[manager_id].get(step)
        if current is None or at < current[0]:
            first[manager_id][step] = (at, by)

    notes = await session.execute(
        select(
            ManagerInteraction.manager_id,
            ManagerInteraction.interaction_type,
            ManagerInteraction.outcome,
            ManagerInteraction.occurred_at,
            ManagerInteraction.actor_name,
        ).where(
            ManagerInteraction.tenant_id == tenant_id,
            ManagerInteraction.manager_id.in_(held),
            func.lower(ManagerInteraction.interaction_type).in_(_SPELLINGS),
        )
    )
    for manager_id, kind, outcome, occurred_at, actor in notes:
        step = step_of(kind, outcome)
        if step is not None:
            keep(manager_id, step, occurred_at, actor)
    done = await session.execute(
        select(FollowUp.manager_id, FollowUp.done_at, FollowUp.done_by_name).where(
            FollowUp.tenant_id == tenant_id,
            FollowUp.manager_id.in_(held),
            FollowUp.status == DONE,
        )
    )
    for manager_id, done_at, done_by in done:
        keep(manager_id, "follow_up", done_at, done_by)

    return {
        manager_id: [
            {
                "key": key,
                "done": key in found,
                "at": found[key][0] if key in found else None,
                "by": found[key][1] if key in found else None,
            }
            for key in STEPS
        ]
        for manager_id, found in first.items()
    }


async def tick(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    manager_id: uuid.UUID,
    step: str,
    actor_user_id: str | None,
    actor_name: str | None,
) -> tuple[list[dict], bool] | None:
    """Tick one box by hand. Returns (the boxes, whether a note was written),
    or None when the manager is not in this workspace."""
    from app.domain.managers import service
    from app.domain.managers.models import Manager
    from app.domain.managers.schemas import ManagerInteractionCreate

    # Two tabs ticking the same box: the second waits for the first to
    # commit and then finds the box done (row lock on Postgres; SQLite
    # serialises writers anyway).
    locked = await session.scalar(
        select(Manager.id).where(Manager.id == manager_id, Manager.tenant_id == tenant_id).with_for_update()
    )
    if locked is None:
        return None
    boxes = (await for_managers(session, tenant_id=tenant_id, manager_ids=[manager_id])).get(manager_id)
    if boxes is None:
        return None
    if next(b for b in boxes if b["key"] == step)["done"]:
        return boxes, False
    kind, summary = MANUAL[step]
    row = await service.log_interaction(
        session,
        tenant_id=tenant_id,
        manager_id=manager_id,
        payload=ManagerInteractionCreate(interaction_type=kind, summary=summary),
        actor_user_id=actor_user_id,
        actor_name=actor_name,
    )
    if row is None:
        return None
    boxes = (await for_managers(session, tenant_id=tenant_id, manager_ids=[manager_id]))[manager_id]
    return boxes, True
