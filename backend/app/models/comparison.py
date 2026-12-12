from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class Comparison(Base):
    """A finished document comparison, kept so it can be reopened, shared and exported."""

    __tablename__ = "comparisons"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True, index=True
    )
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(600))
    # JSON list of the compared document ids (an uploaded file has none).
    document_ids: Mapped[str] = mapped_column(Text, default="[]")
    mode: Mapped[str] = mapped_column(String(20), default="topics")
    focus: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # Name of a file compared without uploading it, if any.
    upload_filename: Mapped[str | None] = mapped_column(String(500), nullable=True)
    result_json: Mapped[str] = mapped_column(Text, default="{}")
    is_shared: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True
    )
