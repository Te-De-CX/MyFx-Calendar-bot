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

    # Default OFF — new users must opt in during onboarding.
    # Existing rows keep whatever value they have (no migration touches them).
    alert_result: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    session_sydney: Mapped[bool] = mapped_column(Boolean, default=False)
    session_tokyo: Mapped[bool] = mapped_column(Boolean, default=False)
    session_london: Mapped[bool] = mapped_column(Boolean, default=True)
    session_new_york: Mapped[bool] = mapped_column(Boolean, default=True)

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

    subscription_tier: Mapped[str | None] = mapped_column(String(16), index=True)
    trial_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    trial_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), index=True
    )
    paid_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), index=True
    )
    plan_id: Mapped[int | None] = mapped_column()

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
    __tablename__ = "sync_state"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")


class SubscriptionPlan(Base, TimestampMixin):
    __tablename__ = "subscription_plans"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    duration_days: Mapped[int] = mapped_column(nullable=False)
    price_cents: Mapped[int] = mapped_column(nullable=False)
    currency: Mapped[str] = mapped_column(String(8), default="USD", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    display_order: Mapped[int] = mapped_column(default=0, nullable=False)


class Payment(Base, TimestampMixin):
    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(primary_key=True)
    destination_id: Mapped[int] = mapped_column(
        ForeignKey("destinations.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    plan_id: Mapped[int] = mapped_column(
        ForeignKey("subscription_plans.id"), index=True
    )

    amount_cents: Mapped[int] = mapped_column(nullable=False)
    currency: Mapped[str] = mapped_column(String(8), default="USD", nullable=False)
    payment_method: Mapped[str] = mapped_column(String(32), nullable=False)
    external_tx_id: Mapped[str | None] = mapped_column(String(128))

    status: Mapped[str] = mapped_column(String(16), default="pending", index=True, nullable=False)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confirmed_by_admin_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    note: Mapped[str | None] = mapped_column(Text)
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), index=True
    )
    rejection_reason: Mapped[str | None] = mapped_column(Text)


class PlatformSettings(Base, TimestampMixin):
    __tablename__ = "platform_settings"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)

    free_ad_content: Mapped[str | None] = mapped_column(Text)
    free_ad_url: Mapped[str | None] = mapped_column(String(512))
    personal_ad_content: Mapped[str | None] = mapped_column(Text)
    personal_ad_url: Mapped[str | None] = mapped_column(String(512))

    ads_enabled_for_personal: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    ad_on_events: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    ad_on_sessions: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    ad_on_summaries: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class BroadcastJob(Base, TimestampMixin):
    __tablename__ = "broadcast_jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    target_segment: Mapped[str] = mapped_column(String(16), nullable=False)
    message_text: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True, nullable=False)

    total_recipients: Mapped[int] = mapped_column(default=0, nullable=False)
    sent_count: Mapped[int] = mapped_column(default=0, nullable=False)
    failed_count: Mapped[int] = mapped_column(default=0, nullable=False)
    last_processed_user_id: Mapped[int | None] = mapped_column()

    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    error: Mapped[str | None] = mapped_column(Text)