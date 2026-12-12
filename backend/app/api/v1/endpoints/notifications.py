from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.core.database import get_db
from app.models.notification import Notification
from app.services import email_service, notification_service

router = APIRouter(prefix="/notifications", tags=["Notifications"])


class ChannelPreference(BaseModel):
    in_app: bool | None = None
    email: bool | None = None


class PreferencesUpdate(BaseModel):
    preferences: dict[str, ChannelPreference]


def _item(notification: Notification) -> dict:
    return {
        "id": notification.id,
        "type": notification.type,
        "title": notification.title,
        "body": notification.body,
        "link": notification.link,
        "data": notification.data or {},
        "is_read": notification.is_read,
        "created_at": notification.created_at,
    }


def _unread(db: Session, user_id: int) -> int:
    return db.scalar(select(func.count(Notification.id)).where(
        Notification.user_id == user_id, Notification.is_read.is_(False),
    )) or 0


@router.get("/")
def list_notifications(
    unread_only: bool = False,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    query = select(Notification).where(Notification.user_id == user.id)
    if unread_only:
        query = query.where(Notification.is_read.is_(False))
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(query.order_by(Notification.created_at.desc(), Notification.id.desc()).offset(offset).limit(limit)).all()
    return {"items": [_item(row) for row in rows], "total": total, "unread_count": _unread(db, user.id)}


@router.get("/unread-count")
def unread_count(db: Session = Depends(get_db), user=Depends(current_user)):
    return {"unread_count": _unread(db, user.id)}


@router.post("/{notification_id}/read")
def mark_read(notification_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    notification = db.scalar(select(Notification).where(
        Notification.id == notification_id, Notification.user_id == user.id,
    ))
    if notification is None:
        raise HTTPException(status_code=404, detail="Notification not found")
    notification.is_read = True
    db.commit()
    return {"id": notification.id, "is_read": True, "unread_count": _unread(db, user.id)}


@router.post("/read-all")
def mark_all_read(db: Session = Depends(get_db), user=Depends(current_user)):
    db.execute(
        update(Notification)
        .where(Notification.user_id == user.id, Notification.is_read.is_(False))
        .values(is_read=True)
        .execution_options(synchronize_session=False)
    )
    db.commit()
    return {"unread_count": 0}


@router.delete("/{notification_id}", status_code=204)
def delete_notification(notification_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    db.execute(delete(Notification).where(Notification.id == notification_id, Notification.user_id == user.id))
    db.commit()


@router.get("/preferences")
def get_preferences(user=Depends(current_user)):
    return {
        "items": notification_service.preference_catalog(user),
        "email_delivery": "smtp" if email_service.email_configured() else "console",
    }


@router.put("/preferences")
def update_preferences(payload: PreferencesUpdate, db: Session = Depends(get_db), user=Depends(current_user)):
    unknown = [key for key in payload.preferences if key not in notification_service.EVENT_TYPES]
    if unknown:
        raise HTTPException(status_code=422, detail=f"Unknown notification types: {', '.join(unknown)}")
    notification_service.update_preferences(user, {
        key: value.model_dump(exclude_none=True) for key, value in payload.preferences.items()
    })
    db.commit()
    db.refresh(user)
    return get_preferences(user)
