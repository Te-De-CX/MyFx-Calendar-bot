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

    # -------------------------------------------------------- channel gate
    # The bot MUST be an admin in primary_channel_handle for get_chat_member
    # to succeed. If it isn't, the gate fails open (everyone passes) — which
    # is the safe failure mode but defeats the gate's purpose.
    #
    # The secondary channel is bundled via channel_folder_url only. Membership
    # in it is never checked. Only primary_channel_handle is verified.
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