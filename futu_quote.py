"""Futu OpenAPI quote client for HK futures minute bars.

The calls follow the REST overview at https://open.futunn.com/zh-hk/api/overview/ :

* ``GET /api/v1.0/quote/{symbol}/history-kline``
  https://open.futunn.com/zh-hk/api/quote/basic-data/history-kline
* ``GET /api/v1.0/quote/{symbol}/cur-kline``
  https://open.futunn.com/zh-hk/api/quote/realtime/cur-kline

Both need a bearer token with the ``quote:read`` scope
(``Authorization: Bearer <access_token>``).
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Callable, Mapping

import pandas as pd

API_HOST = "https://webapi.futunn.com"
# Minute bars treat `end` as 00:00 that day, so that day's minutes are excluded.
# A one-day query therefore sets `end` to the next calendar date.
KTYPE_1_MIN = 1
# Futures prices must match the tape. Forward adjustment is for equities.
AUTYPE_NONE = 0
HONG_KONG_TZ = timezone(timedelta(hours=8))
_SYMBOL_PATTERN = r"^[A-Z0-9_]+\.[A-Za-z0-9_.\-]+$"
_MAX_PAGES = 8

Transport = Callable[[str, Mapping[str, object]], dict]


class QuoteClient:
    """Minimal quote client. ``close`` exists so callers can treat it like OpenD."""

    def __init__(
        self,
        access_token: str | None = None,
        base_url: str | None = None,
        timeout: float = 30.0,
        transport: Transport | None = None,
    ) -> None:
        if access_token is None:
            access_token = os.environ.get("FUTU_ACCESS_TOKEN", "")
        self.access_token = access_token.strip()
        self.base_url = (base_url or os.environ.get("FUTU_API_BASE") or API_HOST).rstrip("/")
        self.timeout = timeout
        self._transport = transport

    def close(self) -> None:
        return None

    def __enter__(self) -> QuoteClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def request_history_kline(self, code: str, start: str, end: str) -> pd.DataFrame:
        """Return 1-minute bars for ``[start, end)`` in Hong Kong local time.

        ``time_key`` is ``YYYY-MM-DD HH:MM:SS``. Price columns are ``open``,
        ``close``, ``high``, ``low``. ``volume`` is already divided by
        ``10 ** volume_precision``.
        """
        symbol = _check_symbol(code)
        params: dict[str, object] = {
            "start": start,
            "end": end,
            "ktype": KTYPE_1_MIN,
            "autype": AUTYPE_NONE,
            "extended_time": 0,
        }
        frames: list[pd.DataFrame] = []
        seen_cursors: set[str] = set()
        path = f"/api/v1.0/quote/{symbol}/history-kline"

        for _ in range(_MAX_PAGES):
            payload = self._get_json(path, params)
            data = payload.get("data") or {}
            frames.append(
                bars_from_kline_list(
                    data.get("kline_list") or [],
                    volume_precision=int(data.get("volume_precision") or 0),
                )
            )
            # Pages walk backward. Once the auction print is in hand, the
            # newer pages already collected cover 09:17 onward.
            if _frame_has_clock(frames, "09:16"):
                break
            pagination = payload.get("pagination") or {}
            if not pagination.get("has_more"):
                break
            token = str(pagination.get("next_page_token") or "")
            next_time = data.get("next_time") or 0
            cursor = token or str(next_time)
            if cursor in ("", "0") or cursor in seen_cursors:
                break
            seen_cursors.add(cursor)
            params = {
                "start": start,
                "ktype": KTYPE_1_MIN,
                "autype": AUTYPE_NONE,
                "extended_time": 0,
            }
            if token:
                params["page_token"] = token
            else:
                params["next_time"] = next_time

        return _combine_frames(frames)

    def request_cur_kline(self, code: str, num: int = 370) -> pd.DataFrame:
        """Latest ``num`` 1-minute bars, including the bar that is still forming."""
        symbol = _check_symbol(code)
        payload = self._get_json(
            f"/api/v1.0/quote/{symbol}/cur-kline",
            {"num": num, "ktype": KTYPE_1_MIN, "autype": AUTYPE_NONE, "extended_time": 0},
        )
        data = payload.get("data") or {}
        return bars_from_kline_list(data.get("kline_list") or [], volume_precision=0)

    def _get_json(self, path: str, params: Mapping[str, object]) -> dict:
        if not self.access_token:
            raise RuntimeError(
                "FUTU_ACCESS_TOKEN is not set. Create a token with quote:read "
                "(see https://open.futunn.com/zh-hk/api/overview/getting-started) "
                "or run this script with --sample."
            )
        last_error: RuntimeError | None = None
        for attempt in range(2):
            payload = self._read_payload(path, params)
            ret_code = _ret_code(payload)
            if ret_code == 0:
                return payload
            message = _error_message(payload)
            last_error = RuntimeError(f"Futu {path} failed ({ret_code}): {message}")
            # -11 is rate_limited / history_quota_busy. One pause, then give up.
            if ret_code != -11 or attempt == 1:
                raise last_error
            time.sleep(1)
        assert last_error is not None
        raise last_error

    def _read_payload(self, path: str, params: Mapping[str, object]) -> dict:
        if self._transport is not None:
            return self._transport(path, params)
        query = urllib.parse.urlencode({key: value for key, value in params.items() if value is not None})
        request = urllib.request.Request(
            f"{self.base_url}{path}?{query}",
            headers={
                "Authorization": f"Bearer {self.access_token}",
                "Accept": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                body = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
            raise RuntimeError(f"Futu HTTP {exc.code} for {path}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Could not reach Futu OpenAPI at {self.base_url}: {exc.reason}") from exc
        try:
            payload = json.loads(body)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"Futu returned non-JSON for {path}.") from exc
        if not isinstance(payload, dict):
            raise RuntimeError(f"Futu returned an unexpected payload for {path}.")
        return payload


def fetch_session_minutes(client: QuoteClient, symbol: str, session_date: str) -> pd.DataFrame:
    """Minute bars whose Hong Kong timestamp falls on ``session_date``.

    History K-line is the source of the 09:16 auction bar. Current K-line
    overwrites matching minutes so the bar that is still forming stays current.
    Night-session bars after midnight share this calendar date; callers that
    want the day-session auction must select 09:16, not the first row.
    """
    _check_session_date(session_date)
    end = (datetime.strptime(session_date, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
    history_error: Exception | None = None
    try:
        history = client.request_history_kline(symbol, session_date, end)
    except (RuntimeError, ValueError) as exc:
        history_error = exc
        history = _empty_bars()
    try:
        live = client.request_cur_kline(symbol)
    except (RuntimeError, ValueError) as exc:
        if history.empty:
            raise history_error or exc
        live = _empty_bars()
    bars = _combine_frames([history, live])
    if bars.empty:
        raise ValueError(f"No minute bars returned for {symbol} on {session_date}.")
    bars = bars[bars["time_key"].str.startswith(session_date)].sort_values("time_key")
    bars = bars.reset_index(drop=True)
    if bars.empty:
        raise ValueError(f"No minute bars on {session_date} for {symbol}.")
    return bars


def bars_from_kline_list(rows: list[dict], volume_precision: int = 0) -> pd.DataFrame:
    """Normalize history-kline and cur-kline rows onto one column set."""
    scale = 10 ** max(volume_precision, 0)
    records: list[dict[str, object]] = []
    for row in rows:
        time_key = _local_time_key(row.get("time_key"), row.get("time_zone"))
        if time_key is None:
            continue
        volume = _first_number(row, "volume")
        if volume is not None:
            volume = volume / scale
        records.append(
            {
                "code": row.get("code") or "",
                "name": row.get("tc_name") or row.get("name") or "",
                "time_key": time_key,
                "open": _first_number(row, "open", "open_price"),
                "close": _first_number(row, "close", "close_price"),
                "high": _first_number(row, "high", "high_price"),
                "low": _first_number(row, "low", "low_price"),
                "volume": volume,
                "turnover": _first_number(row, "turnover"),
                "last_close": _first_number(row, "last_close", "last_close_price"),
            }
        )
    return pd.DataFrame.from_records(records, columns=_BAR_COLUMNS)


def time_key_to_local_text(time_key_ms: int, time_zone: int | None) -> str:
    """Convert a Unix millisecond stamp to Hong Kong wall time.

    The history-kline docs describe ``time_zone`` as a whole-hour UTC offset
    (Hong Kong is ``8``). Some older examples use minutes (``480``). Offsets
    whose absolute value is above 16 are treated as minutes.
    """
    if time_zone is None:
        offset_hours = 8.0
    elif abs(time_zone) > 16:
        offset_hours = time_zone / 60.0
    else:
        offset_hours = float(time_zone)
    moment = datetime.fromtimestamp(time_key_ms / 1000, tz=timezone.utc).astimezone(
        timezone(timedelta(hours=offset_hours))
    )
    return moment.strftime("%Y-%m-%d %H:%M:%S")


_BAR_COLUMNS = [
    "code",
    "name",
    "time_key",
    "open",
    "close",
    "high",
    "low",
    "volume",
    "turnover",
    "last_close",
]


def _empty_bars() -> pd.DataFrame:
    return pd.DataFrame(columns=_BAR_COLUMNS)


def _combine_frames(frames: list[pd.DataFrame]) -> pd.DataFrame:
    present = [frame for frame in frames if not frame.empty]
    if not present:
        return _empty_bars()
    combined = pd.concat(present, ignore_index=True)
    combined = combined.drop_duplicates(subset=["time_key"], keep="last")
    return combined.sort_values("time_key").reset_index(drop=True)


def _frame_has_clock(frames: list[pd.DataFrame], clock: str) -> bool:
    combined = _combine_frames(frames)
    if combined.empty:
        return False
    return combined["time_key"].str.slice(11, 16).eq(clock).any()


def _local_time_key(raw: object, time_zone: object) -> str | None:
    if isinstance(raw, str) and len(raw) >= 16 and raw[4] == "-":
        return raw[:19]
    number = _as_int(raw)
    if number is None:
        return None
    zone = _as_int(time_zone)
    return time_key_to_local_text(number, zone)


def _first_number(row: Mapping[str, object], *keys: str) -> float | None:
    for key in keys:
        if key not in row or row[key] is None:
            continue
        try:
            number = float(row[key])
        except (TypeError, ValueError):
            continue
        return number
    return None


def _as_int(value: object) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _check_symbol(symbol: str) -> str:
    import re

    if not re.fullmatch(_SYMBOL_PATTERN, symbol):
        raise ValueError(f"Invalid Futu symbol: {symbol}")
    return symbol


def _check_session_date(session_date: str) -> None:
    try:
        datetime.strptime(session_date, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError(f"Session date must be YYYY-MM-DD, got {session_date!r}.") from exc


def _ret_code(payload: Mapping[str, object]) -> int:
    raw = payload.get("ret_code", 0)
    try:
        return int(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return -1


def _error_message(payload: Mapping[str, object]) -> str:
    message = str(payload.get("ret_msg") or "").strip()
    error = payload.get("error")
    code = ""
    if isinstance(error, dict):
        code = str(error.get("code") or "")
    if code and message:
        return f"{code}: {message}"
    return code or message or "unknown error"
