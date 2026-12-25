"""What differs when a screening runs over a phone call: when to call back, and when never to."""

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone

# India has one time zone and no daylight saving, so a fixed offset needs no zone database.
INDIA = timezone(timedelta(hours=5, minutes=30), "IST")
FIRST_HOUR, LAST_HOUR = 9, 21
CALLBACK_DAYS = 7
_MARKER = re.compile(r"\[\[([^\[\]]*)\]\]")
_CALLBACK = re.compile(r"CALLBACK (\d{4}-\d{2}-\d{2} \d{2}:\d{2})")


def now_utc() -> datetime:
    return datetime.now(UTC)


def within_hours(moment: datetime) -> bool:
    return FIRST_HOUR <= moment.astimezone(INDIA).hour < LAST_HOUR


def next_opening(moment: datetime) -> datetime:
    """The moment itself inside calling hours, otherwise the next 9 am in India."""
    if within_hours(moment):
        return moment
    local = moment.astimezone(INDIA)
    opening = local.replace(hour=FIRST_HOUR, minute=0, second=0, microsecond=0)
    if local.hour >= LAST_HOUR:
        opening += timedelta(days=1)
    return opening.astimezone(UTC)


def parse_callback(value: str, now: datetime) -> datetime | None:
    """A time the model wrote; only a near-future time within calling hours is accepted."""
    try:
        moment = datetime.strptime(value, "%Y-%m-%d %H:%M").replace(tzinfo=INDIA)
    except ValueError:
        return None
    if not now < moment <= now + timedelta(days=CALLBACK_DAYS + 1) or not within_hours(moment):
        return None
    return moment.astimezone(UTC)


@dataclass
class PhoneLine:
    """One phone call's outcome, filled from the interviewer's closing marker."""

    callback_allowed: bool
    result: str | None = None
    callback_at: datetime | None = None
    clock: object = field(default=now_utc, repr=False)

    def prompt(self) -> dict:
        now = self.clock().astimezone(INDIA)
        return {
            "now": now.strftime("%A %Y-%m-%d %H:%M"),
            "days": ", ".join(
                (now + timedelta(days=day)).strftime("%A %Y-%m-%d")
                for day in range(CALLBACK_DAYS + 1)
            ),
            "callback_allowed": self.callback_allowed,
        }

    def close(self, marker: str) -> None:
        if marker == "DO_NOT_CALL":
            self.result = "declined"
        elif marker == "NO_PERSON":
            self.result = "no_person"
        elif match := _CALLBACK.fullmatch(marker):
            self.callback_at = (
                parse_callback(match[1], self.clock()) if self.callback_allowed else None
            )
            # An unusable time goes back to the admin instead of being guessed.
            self.result = "callback" if self.callback_at else "callback_unclear"
        else:
            self.result = "finished"


class PhoneMarkerFilter:
    """Like MarkerFilter, for several closing markers: nothing from "[[" onwards is spoken."""

    def __init__(self) -> None:
        self.raw = ""
        self.sent = 0

    def _spoken(self) -> str:
        return self.raw.split("[[", 1)[0]

    def feed(self, delta: str) -> str:
        self.raw += delta
        spoken = self._spoken()
        # A trailing "[" may be the first half of a marker.
        safe = len(spoken) - (spoken.endswith("[") and "[[" not in self.raw)
        out = spoken[self.sent : safe] if safe > self.sent else ""
        self.sent = max(self.sent, safe)
        return out

    def finish(self) -> str:
        spoken = self._spoken()
        out = spoken[self.sent :]
        self.sent = len(spoken)
        return out

    @property
    def marker(self) -> str | None:
        match = _MARKER.search(self.raw)
        return match[1].strip() if match else None

    @property
    def ended(self) -> bool:
        return self.marker is not None

    @property
    def text(self) -> str:
        return self._spoken().strip()
