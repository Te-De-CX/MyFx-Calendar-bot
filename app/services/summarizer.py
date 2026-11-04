from app.constants import DISCLAIMER
from app.db.models import EconomicEvent

# Keyword -> (what it is, why traders watch)
PLAYBOOK: dict[str, tuple[str, str]] = {
    "cpi": (
        "CPI measures the change in consumer prices and is the headline inflation gauge.",
        "Inflation prints feed directly into interest-rate expectations, so currencies and "
        "rate-sensitive assets often reprice fast.",
    ),
    "inflation": (
        "An inflation reading tracks how quickly prices are rising.",
        "Traders watch it to gauge how aggressive central banks will need to be.",
    ),
    "interest rate": (
        "A central-bank rate decision sets the benchmark cost of money.",
        "It is one of the single largest drivers of currency and index volatility.",
    ),
    "non-farm": (
        "Non-Farm Payrolls measures net new jobs added in the US outside farming.",
        "It is the marquee US labour release and frequently moves the dollar and gold.",
    ),
    "unemployment": (
        "The unemployment rate shows the share of the labour force out of work.",
        "Labour-market strength shapes central-bank policy expectations.",
    ),
    "gdp": (
        "GDP measures the total output of an economy over a period.",
        "It is the broadest scorecard of growth and influences policy and risk appetite.",
    ),
    "retail sales": (
        "Retail sales tracks consumer spending, the largest slice of most economies.",
        "It signals demand strength and feeds growth expectations.",
    ),
    "pmi": (
        "PMI surveys purchasing managers and leads actual activity data.",
        "Readings above 50 signal expansion, below 50 signal contraction.",
    ),
    "central bank": (
        "A central-bank communication or decision sets the policy stance.",
        "Forward guidance can move markets even without a rate change.",
    ),
    "fomc": (
        "The FOMC sets US monetary policy.",
        "Its statements and projections drive global risk pricing.",
    ),
}


def build_context(event: EconomicEvent, relevance: list[str]) -> str:
    name = event.event_name.lower()
    what, why = (
        "This is a scheduled macroeconomic release.",
        "Scheduled releases can sharply increase volatility around the print.",
    )
    for keyword, (w, y) in PLAYBOOK.items():
        if keyword in name:
            what, why = w, y
            break

    lines = [
        "🧠 <b>NEWS CONTEXT</b>",
        "",
        f"<b>What it is</b>\n{what}",
        "",
        f"<b>Why traders watch it</b>\n{why}",
    ]

    facts = []
    if event.previous:
        facts.append(f"Previous: <b>{event.previous}</b>")
    if event.forecast:
        facts.append(f"Forecast: <b>{event.forecast}</b>")
    if facts:
        lines += ["", "\n".join(facts)]

    if relevance:
        lines += ["", f"<b>Watchlist relevance</b>\n{' • '.join(relevance)}"]

    lines += ["", DISCLAIMER]
    return "\n".join(lines)