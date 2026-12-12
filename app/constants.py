from dataclasses import dataclass

# ---------------------------------------------------------------- impacts
IMPACT_EMOJI = {"high": "🔴", "medium": "🟠", "low": "🟢"}
IMPACT_LABEL = {"high": "High Impact", "medium": "Medium Impact", "low": "Low Impact"}
IMPACT_ORDER = ["high", "medium", "low"]

# ---------------------------------------------------------------- alert timings
@dataclass(frozen=True)
class AlertTiming:
    key: str
    minutes: int
    label: str
    column: str


ALERT_TIMINGS: list[AlertTiming] = [
    AlertTiming("1h", 60, "1 hour before", "alert_1h"),
    AlertTiming("30m", 30, "30 minutes before", "alert_30m"),
    AlertTiming("15m", 15, "15 minutes before", "alert_15m"),
    AlertTiming("5m", 5, "5 minutes before", "alert_5m"),
    AlertTiming("release", 0, "At release", "alert_release"),
]
ALERT_TIMINGS_BY_KEY = {t.key: t for t in ALERT_TIMINGS}

# ---------------------------------------------------------------- sessions
@dataclass(frozen=True)
class TradingSession:
    key: str
    label: str
    emoji: str
    open_utc_hour: int
    open_utc_minute: int
    column: str


TRADING_SESSIONS: list[TradingSession] = [
    TradingSession("sydney", "Sydney", "🇦🇺", 22, 0, "session_sydney"),
    TradingSession("tokyo", "Tokyo", "🇯🇵", 0, 0, "session_tokyo"),
    TradingSession("london", "London", "🇬🇧", 8, 0, "session_london"),
    TradingSession("new_york", "New York", "🇺🇸", 13, 0, "session_new_york"),
]
TRADING_SESSIONS_BY_KEY = {s.key: s for s in TRADING_SESSIONS}
SESSION_PRE_ALERT_MINUTES = 30

SESSION_DESCRIPTIONS = {
    "sydney": "Asia-Pacific open · AUD & NZD liquidity picks up",
    "tokyo": "Peak JPY liquidity · Asian session in full swing",
    "london": "Peak EUR & GBP liquidity · highest volume session",
    "new_york": "Peak USD liquidity · overlaps with London",
}

# ---------------------------------------------------------------- currencies
CURRENCY_LABEL = {
    "USD": "🇺🇸 USD", "GBP": "🇬🇧 GBP", "EUR": "🇪🇺 EUR", "JPY": "🇯🇵 JPY",
    "AUD": "🇦🇺 AUD", "CAD": "🇨🇦 CAD", "CHF": "🇨🇭 CHF", "NZD": "🇳🇿 NZD",
    "CNY": "🇨🇳 CNY",
    "MYR": "🇲🇾 MYR", "KRW": "🇰🇷 KRW", "INR": "🇮🇳 INR",
    "HKD": "🇭🇰 HKD", "NOK": "🇳🇴 NOK", "SEK": "🇸🇪 SEK",
}
ALL_CURRENCIES = [
    "USD", "GBP", "EUR", "JPY", "AUD", "CAD", "CHF", "NZD", "CNY",
]

# ---------------------------------------------------------------- instruments
INSTRUMENT_MAP: dict[str, set[str]] = {
    "XAUUSD": {"USD"},
    "EURUSD": {"EUR", "USD"},
    "GBPUSD": {"GBP", "USD"},
    "USDJPY": {"USD", "JPY"},
    "AUDUSD": {"AUD", "USD"},
    "USDCAD": {"USD", "CAD"},
    "NZDUSD": {"NZD", "USD"},
    "USDCHF": {"USD", "CHF"},
    "NAS100": {"USD"},
    "US30": {"USD"},
    "SPX500": {"USD"},
    "BTCUSD": {"USD"},
    "ETHUSD": {"USD"},
}
INSTRUMENT_LABEL = {
    "XAUUSD": "🥇 XAUUSD", "EURUSD": "💵 EURUSD", "GBPUSD": "💷 GBPUSD",
    "USDJPY": "💴 USDJPY", "AUDUSD": "🇦🇺 AUDUSD", "USDCAD": "🇨🇦 USDCAD",
    "NZDUSD": "🇳🇿 NZDUSD", "USDCHF": "🇨🇭 USDCHF", "NAS100": "📈 NAS100",
    "US30": "📉 US30", "SPX500": "📊 SPX500", "BTCUSD": "₿ BTCUSD",
    "ETHUSD": "Ξ ETHUSD",
}
ALL_INSTRUMENTS = list(INSTRUMENT_MAP.keys())

INSTRUMENT_PRIORITY = [
    "XAUUSD", "EURUSD", "GBPUSD", "USDJPY", "AUDUSD",
    "NAS100", "US30", "BTCUSD", "USDCAD", "NZDUSD",
    "USDCHF", "SPX500", "ETHUSD",
]

# ---------------------------------------------------------------- timezones
# Shared preset list — used by both onboarding and ⚙️ Settings.
# Order matters — rendered 2 per row on both screens.
TIMEZONE_PRESETS: list[tuple[str, str]] = [
    ("Africa/Lagos",           "🇳🇬 Lagos"),
    ("Europe/London",          "🇬🇧 London"),
    ("America/New_York",       "🇺🇸 New York"),
    ("Asia/Dubai",             "🇦🇪 Dubai"),
    ("Asia/Tokyo",             "🇯🇵 Tokyo"),
    ("Europe/Berlin",          "🇩🇪 Berlin"),
    ("Australia/Sydney",       "🇦🇺 Sydney"),
    ("Africa/Johannesburg",    "🇿🇦 Johannesburg"),
    ("Asia/Kolkata",           "🇮🇳 Mumbai"),
    ("America/Toronto",        "🇨🇦 Toronto"),
]

# ---------------------------------------------------------------- channel gate
VERIFY_BUTTON_LABEL = "✅ Verify"

# ---------------------------------------------------------------- UI copy
class BTN:
    TODAY = "📅 Today"
    TOMORROW = "📆 Tomorrow"
    WEEK = "🗓 This Week"
    ALERTS = "🔔 My Alerts"
    SESSIONS = "🕐 Sessions"
    DESTINATIONS = "📩 Destinations"
    PREFERENCES = "📊 Preferences"
    SETTINGS = "⚙️ Settings"
    HELP = "❓ Help"
    DASHBOARD = "🏠 Dashboard"
    SUBSCRIPTION = "💳 Subscription"
    ADMIN = "🛠 Admin"


MAIN_MENU_TEXTS = {
    BTN.TODAY, BTN.TOMORROW, BTN.WEEK, BTN.ALERTS, BTN.SESSIONS,
    BTN.DESTINATIONS, BTN.PREFERENCES, BTN.SETTINGS, BTN.HELP,
    BTN.DASHBOARD, BTN.SUBSCRIPTION, BTN.ADMIN,
}

DISCLAIMER = "⚠️ <i>Informational market context — not financial advice.</i>"

DIVIDER = "━━━━━━━━━━━━━━"