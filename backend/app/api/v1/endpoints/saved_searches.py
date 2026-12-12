"""Saved searches and new-document alerts."""
from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.core.database import get_db
from app.models.collaboration import SavedSearch

router = APIRouter(prefix="/saved-searches", tags=["Saved searches"])

MAX_SAVED_SEARCHES = 100
LIST_FILTERS = ("file_types", "categories", "tags")
ID_FILTERS = ("workspace_id", "knowledge_base_id")
DATE_FILTERS = ("uploaded_after", "uploaded_before")


def clean_filters(value) -> dict:
    """Keep the filters the search page and the alerts understand, in a stable shape."""
    if not isinstance(value, dict):
        return {}
    result: dict = {}
    for key in LIST_FILTERS:
        items = value.get(key)
        if isinstance(items, str):
            items = [items]
        if isinstance(items, list):
            cleaned = [str(item).strip()[:100] for item in items if str(item).strip()][:50]
            if cleaned:
                result[key] = cleaned
    for key in ID_FILTERS:
        item = value.get(key)
        if item not in (None, "", False):
            try:
                result[key] = int(item)
            except (TypeError, ValueError):
                raise ValueError(f"{key} must be a number") from None
    for key in DATE_FILTERS:
        item = value.get(key)
        if item:
            try:
                result[key] = date.fromisoformat(str(item)[:10]).isoformat()
            except ValueError:
                raise ValueError(f"{key} must be a date (YYYY-MM-DD)") from None
    return result


class SavedSearchCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    query: str = Field(default="", max_length=5000)
    filters: dict = Field(default_factory=dict)
    alert: bool = False

    @field_validator("filters", mode="before")
    @classmethod
    def _filters(cls, value):
        return clean_filters(value or {})


class SavedSearchUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    query: str | None = Field(default=None, max_length=5000)
    filters: dict | None = None
    alert: bool | None = None

    @field_validator("filters", mode="before")
    @classmethod
    def _filters(cls, value):
        return None if value is None else clean_filters(value)


def _response(item: SavedSearch) -> dict:
    return {
        "id": item.id,
        "name": item.name,
        "query": item.query,
        "filters": item.filters or {},
        "alert": item.alert,
        "last_alerted_at": item.last_alerted_at,
        "created_at": item.created_at,
    }


def _own(db: Session, user, search_id: int) -> SavedSearch:
    item = db.scalar(select(SavedSearch).where(SavedSearch.id == search_id, SavedSearch.user_id == user.id))
    if item is None:
        raise HTTPException(status_code=404, detail="Saved search not found")
    return item


@router.get("/")
def list_saved_searches(db: Session = Depends(get_db), user=Depends(current_user)):
    items = db.scalars(select(SavedSearch).where(SavedSearch.user_id == user.id)
                       .order_by(func.lower(SavedSearch.name), SavedSearch.id)).all()
    return [_response(item) for item in items]


@router.post("/", status_code=201)
def create_saved_search(payload: SavedSearchCreate, db: Session = Depends(get_db), user=Depends(current_user)):
    name = payload.name.strip()
    query = payload.query.strip()
    if not name:
        raise HTTPException(status_code=422, detail="Give the search a name")
    if not query and not payload.filters:
        raise HTTPException(status_code=422, detail="Save a search with a query or at least one filter")
    count = db.scalar(select(func.count(SavedSearch.id)).where(SavedSearch.user_id == user.id)) or 0
    if count >= MAX_SAVED_SEARCHES:
        raise HTTPException(status_code=409, detail=f"You can keep at most {MAX_SAVED_SEARCHES} saved searches; delete one first")
    if db.scalar(select(SavedSearch.id).where(SavedSearch.user_id == user.id, func.lower(SavedSearch.name) == name.lower())):
        raise HTTPException(status_code=409, detail=f"You already have a saved search named “{name}”")
    item = SavedSearch(user_id=user.id, name=name, query=query, filters=payload.filters, alert=payload.alert)
    db.add(item)
    db.commit()
    db.refresh(item)
    return _response(item)


@router.patch("/{search_id}")
def update_saved_search(search_id: int, payload: SavedSearchUpdate, db: Session = Depends(get_db), user=Depends(current_user)):
    item = _own(db, user, search_id)
    updates = payload.model_dump(exclude_unset=True)
    if updates.get("name") is not None:
        name = updates["name"].strip()
        if not name:
            raise HTTPException(status_code=422, detail="Give the search a name")
        duplicate = db.scalar(select(SavedSearch.id).where(
            SavedSearch.user_id == user.id, func.lower(SavedSearch.name) == name.lower(), SavedSearch.id != item.id,
        ))
        if duplicate:
            raise HTTPException(status_code=409, detail=f"You already have a saved search named “{name}”")
        item.name = name
    if updates.get("query") is not None:
        item.query = updates["query"].strip()
    if updates.get("filters") is not None:
        item.filters = updates["filters"]
    if updates.get("alert") is not None:
        item.alert = bool(updates["alert"])
    if not item.query and not item.filters:
        raise HTTPException(status_code=422, detail="A saved search needs a query or at least one filter")
    db.commit()
    db.refresh(item)
    return _response(item)


@router.delete("/{search_id}", status_code=204)
def delete_saved_search(search_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    item = _own(db, user, search_id)
    db.delete(item)
    db.commit()
