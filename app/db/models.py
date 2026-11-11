from datetime import datetime

from sqlalchemy import (
    BigInteger, Boolean, DateTime, ForeignKey, Index, String, Text,
    UniqueConstraint, func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class User(Base, TimestampMixin):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True, nullable=False)
    username: Mapped[str | None] = mapped_column(String(64))
    first_name: Mapped[str | None] = mapped_column(String(128))
    language_code: Mapped[str | None] = mapped_column(String(8))
    timezone: Mapped[str] = mapped_column(String(64), default="UTC", nullable=False)

    onboarding_step: Mapped[str] = mapped_column(String(32), default="impact", nullable=False)
    onboarded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_blocked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    preferences: Mapped["UserPreference"] = relationship(
        back_populates="user", uselist=False, cascade="all, delete-orphan", lazy="selectin"
    )
    destinations: Mapped[list["Destination"]] = relationship(
        back_populates="owner", cascade="all, delete-orphan", lazy="selectin"
    )

    @property
    def is_onboarded(self) -> bool:
        return self.onboarded_at is not None


class UserPreference(Base, TimestampMixin):
    __tablename__ = "user_preferences"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False
    )

    filter_type: Mapped[str] = mapped_column(String(16), default="currency", nullable=False)
    currencies: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list, server_default="{}")
    instruments: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list, server_default="{}")

    high_impact: Mapped[bool] = mapped_column(Boolean, default=True)
    medium_impact: Mapped[bool] = mapped_column(Boolean, default=False)
    low_impact: Mapped[bool] = mapped_column(Boolean, default=False)

    alert_1h: Mapped[bool] = mapped_column(Boolean, default=False)
    alert_30m: Mapped[bool] = mapped_column(Boolean, default=True)
    alert_15m: Mapped[bool] = mapped_column(Boolean, default=True)
    alert_5m: Mapped[bool] = mapped_column(Boolean, default=False)
    alert_release: Mapped[bool] = mapped_column(Boolean, default=True)

    session_sydney: Mapped[bool] = mapped_column(Boolean, default=False)
    session_tokyo: Mapped[bool] = mapped_column(Boolean, default=False)
    session_london: Mapped[bool] = mapped_column(Boolean, default=True)
    session_new_york: Mapped[bool] = mapped_column(Boolean, default=True)

    # Daily/weekly summary toggles. Both default TRUE for new and existing
    # users. Users can disable either via Preferences or onboarding.
    daily_summary: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    weekly_summary: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    user: Mapped[User] = relationship(back_populates="preferences")

    @property
    def enabled_timings(self) -> list[str]:
        from app.constants import ALERT_TIMINGS

        return [t.key for t in ALERT_TIMINGS if getattr(self, t.column)]

    @property
    def enabled_sessions(self) -> list[str]:
        from app.constants import TRADING_SESSIONS

        return [s.key for s in TRADING_SESSIONS if getattr(self, s.column)]

    @property
    def enabled_summaries(self) -> list[str]:
        return [
            key for key, attr in (("daily", "daily_summary"), ("weekly", "weekly_summary"))
            if getattr(self, attr)
        ]


class EconomicEvent(Base, TimestampMixin):
    __tablename__ = "economic_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    external_id: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)

    country: Mapped[str | None] = mapped_column(String(64))
    currency: Mapped[str | None] = mapped_column(String(8), index=True)
    event_name: Mapped[str] = mapped_column(String(256), nullable=False)
    impact: Mapped[str] = mapped_column(String(8), index=True, nullable=False)
    event_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True, nullable=False)

    forecast: Mapped[str | None] = mapped_column(String(64))
    previous: Mapped[str | None] = mapped_column(String(64))
    actual: Mapped[str | None] = mapped_column(String(64))
    unit: Mapped[str | None] = mapped_column(String(32))
    source: Mapped[str | None] = mapped_column(String(128))
    symbol: Mapped[str | None] = mapped_column(String(32))

    __table_args__ = (
        Index("ix_events_time_impact", "event_time", "impact"),
    )

    @property
    def has_actual(self) -> bool:
        return bool(self.actual and self.actual.strip())


class Destination(Base, TimestampMixin):
    __tablename__ = "destinations"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)

    telegram_chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    chat_type: Mapped[str] = mapped_column(String(16), nullable=False)
    destination_type: Mapped[str] = mapped_column(String(16), nullable=False)
    chat_title: Mapped[str | None] = mapped_column(String(256))

    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    settings: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")

    owner: Mapped[User] = relationship(back_populates="destinations")

    __table_args__ = (
        UniqueConstraint("owner_id", "telegram_chat_id", name="uq_destination_owner_chat"),
    )


class Notification(Base, TimestampMixin):
    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(primary_key=True)

    dedup_key: Mapped[str] = mapped_column(String(160), unique=True, nullable=False)

    event_id: Mapped[int | None] = mapped_column(
        ForeignKey("economic_events.id", ondelete="CASCADE"), index=True
    )
    destination_id: Mapped[int] = mapped_column(
        ForeignKey("destinations.id", ondelete="CASCADE"), index=True
    )

    notification_type: Mapped[str] = mapped_column(String(32), nullable=False)
    scheduled_for: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True, nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    status: Mapped[str] = mapped_column(String(16), default="pending", index=True, nullable=False)
    error: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(default=0, nullable=False)

    __table_args__ = (
        Index("ix_notifications_dispatch", "status", "scheduled_for"),
    )


class SyncState(Base, TimestampMixin):
    """Small key/value table for cross-restart sync state.

    Used exclusively for the FinanceCalendar /changes cursor. Intentionally
    separate from any application data so it can be reset without side
    effects. Add new keys here rather than growing JSONB blobs elsewhere.
    """
    __tablename__ = "sync_state"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")