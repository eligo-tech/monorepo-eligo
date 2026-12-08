from __future__ import annotations

import datetime as dt

from pydantic import BaseModel


class SubscriptionRead(BaseModel):
    """What the workspace may know about its own subscription."""

    paid: bool
    plan: str | None
    paid_until: dt.date | None
