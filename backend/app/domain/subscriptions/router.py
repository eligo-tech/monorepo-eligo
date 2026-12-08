"""`GET /billing/subscription` — open to an UNPAID workspace, so the
"subscription required" screen can say why and since when."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Actor, get_current_actor_unpaid
from app.core.database import get_db
from app.domain.subscriptions import service
from app.domain.subscriptions.schemas import SubscriptionRead

router = APIRouter(prefix="/billing", tags=["billing"])


@router.get("/subscription", response_model=SubscriptionRead)
async def my_subscription(
    actor: Actor = Depends(get_current_actor_unpaid),
    db: AsyncSession = Depends(get_db),
) -> SubscriptionRead:
    return await service.read(db, tenant_id=actor.tenant_id)
