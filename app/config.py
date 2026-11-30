from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    bot_token: str
    database_url: str

    # -------------------------------------------------------- FinanceCalendar
    financecalendar_base_url: str = "https://www.financecalendar.com/wp-json/fc/v1"
    financecalendar_api_key: str = ""
    financecalendar_daily_limit: int = 250
    financecalendar_reserved_requests: int = 30
    financecalendar_timeout: float = 20.0

    # -------------------------------------------------------- scheduling
    event_sync_interval: int = 21600
    future_sync_days: int = 30
    actual_refresh_interval: int = 900
    initial_changes_lookback_hours: int = 1
    result_lookback_hours: int = 24

    scheduler_tick: int = 30
    materialize_horizon_min: int = 65

    # -------------------------------------------------------- summaries
    daily_summary_hour: int = 7
    weekly_summary_hour: int = 7
    weekly_summary_day: int = 0
    summary_send_window_hours: int = 2

    # -------------------------------------------------------- channel gate
    primary_channel_handle: str = "@myfxcalendar"
    primary_channel_name: str = "MyFx Calendar"
    primary_channel_description: str = (
        "Daily previews, real-time alerts, economic calendar"
    )
    secondary_channel_name: str = "AutoGram Lab"
    secondary_channel_description: str = (
        "Bot updates, tools, dev announcements"
    )
    channel_folder_url: str = "https://t.me/addlist/-Ir2jw2art4xNTc0"
    join_button_label: str = "Join Channels to Unlock"

    teaser_send_hour: int = 8
    teaser_max_days: int = 7

    # -------------------------------------------------------- monetization
    # Trial: auto-started when a new group/channel destination is added.
    # If trial_used_at is already set on the destination, no trial is offered.
    trial_enabled: bool = True
    trial_days: int = 14

    # After trial_expires_at passes, give the user this many hours of
    # ad-free alerts + explicit choice (Template C) before auto-downgrade.
    # Applies to trial. Paid expiry uses paid_grace_hours (same pattern).
    trial_grace_hours: int = 24

    # Grace period after paid subscription expires before the destination
    # auto-downgrades to free+ad. Keeps paid users from having an abrupt
    # day-zero cutoff.
    paid_grace_hours: int = 24

    # How long a pending payment stays claimable before auto-expiring.
    # Batch B adds the scheduler tick that enforces this; Batch A only
    # sets expires_at on new payments.
    payment_expiry_hours: int = 24

    # Master switch for the ad system. When False, no ads render anywhere.
    # Individual ad content + per-destination-type toggles live in the
    # platform_settings DB row (editable from admin panel).
    ads_enabled: bool = True
    # Default for the "personal chat ads" toggle. Admin can override per
    # platform via admin panel; this only seeds the initial state.
    ads_enabled_for_personal_default: bool = False

    # Manual payment (pre-gateway). Leave blank until you have real
    # addresses; Phase 3 UI shows these to users at payment time.
    manual_payment_wallet_usdt: str = ""
    manual_payment_wallet_btc: str = ""
    manual_payment_contact: str = ""

    # -------------------------------------------------------- bot
    default_timezone: str = "UTC"
    admin_ids: str = ""
    log_level: str = "INFO"

    @property
    def admin_id_set(self) -> set[int]:
        return {int(x) for x in self.admin_ids.replace(" ", "").split(",") if x}

    @property
    def financecalendar_soft_limit(self) -> int:
        return max(1, self.financecalendar_daily_limit - self.financecalendar_reserved_requests)


@lru_cache
def get_settings() -> Settings:
    return Settings()