"""Constants for the AliExpress Affiliate integration."""

from __future__ import annotations

DOMAIN = "aliexpress_affiliate"

REQUEST_TIMEOUT = 30

# Config / options
CONF_COOKIE = "cookie"
CONF_UPDATE_INTERVAL = "update_interval"
CONF_LOOKBACK_DAYS = "lookback_days"

DEFAULT_UPDATE_INTERVAL = 30
DEFAULT_LOOKBACK_DAYS = 180

MIN_UPDATE_INTERVAL = 5
MAX_UPDATE_INTERVAL = 1440
MIN_LOOKBACK_DAYS = 1
MAX_LOOKBACK_DAYS = 180

# Settlement totals are accumulated forever: keep a margin of already seen
# order keys so late re-indexing in the report never double-counts.
SEEN_RETENTION_DAYS = 60

STORE_VERSION = 1

DEFAULT_CURRENCY = "USD"

# AliExpress Portals report (browser session).
# The page https://portals.aliexpress.com/affiportals/web/order_tracking.htm
# loads the table from this endpoint. It accepts the session cookie, a date
# range (``MM-DD-YYYY``) of at most six months and page numbers.
PORTALS_URL = "https://portals.aliexpress.com/cps/report/fetchEffectData.htm"
PORTALS_REFERER = "https://portals.aliexpress.com/affiportals/web/order_tracking.htm"
PORTALS_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
PORTALS_PAGE_SIZE = 20
PORTALS_MAX_PAGES = 200

# Settled rows never change, so after the first backfill only the last few
# days are queried (with a margin for late indexing in the report).
PORTALS_SETTLEMENT_OVERLAP_DAYS = 7

# ``orderTimeType`` values of the report.
PORTALS_TIME_SETTLED = "EFFECT_SETTLED_TIME"
PORTALS_TIME_PENDING = "EFFECT_PAY_TIME"

# ``orderStatus`` filters of the report.
PORTALS_STATUS_PAID = "PAID"
PORTALS_STATUS_SETTLING = "SETTLING"
PORTALS_STATUS_SETTLED = "SETTLED"

# ``orderStatus`` values returned for each row.
PORTALS_STATE_PAID = "Completed Payments"
PORTALS_STATE_COMPLETED = "Completed Orders"
PORTALS_STATE_SETTLED = "Completed settlement"
