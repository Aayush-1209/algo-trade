"""Bounded, source-dated contract exits for EOD policy 0.3.

This is not a complete membership service. Freeze this policy for replay;
new or changed notices require a new scanner policy version.
"""

POLICY = "nse-known-exits-2026-11-24"
NOTICE = {
    "circular": "NSE/FAOP/76497", "announced_on": "2026-09-23",
    "effective_from": "2026-11-25", "verified_on": "2026-11-24",
    "source": "https://nsearchives.nseindia.com/content/circulars/FAOP76497.pdf",
}


def contract_exit(symbol, signal_session, target_session):
    if (symbol in {"IEX", "IREDA"} and NOTICE["announced_on"] <= signal_session
            and NOTICE["effective_from"] <= target_session <= "2026-12-31"):
        return dict(NOTICE, symbol=symbol)
    return None
