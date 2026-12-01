"""HSI大期 opening report from the 09:16 auction bar.

Futu field map
--------------
Endpoint (ktype=1 is the 1-minute bar, autype=0 leaves futures unadjusted):

    GET /api/v1.0/quote/HK.HSImain/history-kline
    https://open.futunn.com/zh-hk/api/quote/basic-data/history-kline

The forming minute is refreshed from:

    GET /api/v1.0/quote/HK.HSImain/cur-kline
    https://open.futunn.com/zh-hk/api/quote/realtime/cur-kline

History rows use ``open`` / ``close`` / ``high`` / ``low`` / ``volume``.
Current rows use ``open_price`` / ``close_price`` / ``high_price`` /
``low_price``. ``futu_quote.bars_from_kline_list`` writes both shapes into
the same columns. ``time_key`` is a Unix millisecond timestamp; this report
reads it as Hong Kong wall time (``time_zone`` 8).

Figure              Bar              Field
------------------  ---------------  ---------------------------------
🅰️🅾️價 / 開市價      09:16            open
成交量              09:16            volume
差距                09:16            volume - 1500  (JK Sir, not Futu)
整段最高價          09:16–09:33      max(high)
整段最低價          09:16–09:33      min(low)
🟢陽 / 🔴陰         09:17–09:30      close against the 09:16 open
分鐘數              09:17–09:30      number of those minute bars
平均成交量          09:17–09:30      mean(volume)
差距                09:17–09:30      mean(volume) - 450  (JK Sir)

The 09:16 bar is the auction print. Later minutes on the same calendar date
include the night session after midnight, so the day open is the 09:16 bar,
not the first row of the session.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from datetime import datetime

import pandas as pd

from futu_quote import HONG_KONG_TZ, QuoteClient, fetch_session_minutes

SYMBOL = "HK.HSImain"
# JK Sir's volume benchmarks. Futu does not return these.
AUCTION_VOLUME_BENCHMARK = 1500
MINUTE_VOLUME_BENCHMARK = 450

AUCTION_CLOCK = "09:16"
SEGMENT_START = "09:16"
SEGMENT_END = "09:33"
MINUTE_START = "09:17"
MINUTE_END = "09:30"


@dataclass(frozen=True)
class MinutePrint:
    clock: str
    close: float
    volume: float
    mark: str


@dataclass(frozen=True)
class SessionStats:
    symbol: str
    session_date: str
    ao: float
    auction_volume: float
    auction_gap: float
    segment_high: float
    segment_low: float
    segment_last_clock: str
    minutes: tuple[MinutePrint, ...]
    missing_clocks: tuple[str, ...]
    average_volume: float | None
    average_gap: float | None
    source: str


def main(argv: list[str] | None = None) -> int:
    _configure_stdout()
    parser = argparse.ArgumentParser(description="Print the HSI大期 09:16 AO report.")
    parser.add_argument("--symbol", default=SYMBOL, help="Futu code. Default: HK.HSImain.")
    parser.add_argument("--date", help="Session date YYYY-MM-DD in Hong Kong time. Default: today.")
    parser.add_argument(
        "--sample",
        action="store_true",
        help="Print the 2026-12-01 worked example from the notes. Does not call Futu.",
    )
    args = parser.parse_args(argv)

    try:
        if args.sample:
            session_date = "2026-12-01"
            bars = sample_bars_2026_12_01()
            source = "sample"
        else:
            session_date = args.date or datetime.now(HONG_KONG_TZ).strftime("%Y-%m-%d")
            _require_date(session_date)
            with QuoteClient() as client:
                bars = fetch_session_minutes(client, args.symbol, session_date)
            source = "futu"
        stats = build_stats(bars, session_date, args.symbol, source)
    except (RuntimeError, ValueError, OSError) as exc:
        print(f"Could not build the HSI大期 report: {exc}", file=sys.stderr)
        return 1

    print(render_report(stats))
    return 0


def build_stats(bars: pd.DataFrame, session_date: str, symbol: str, source: str) -> SessionStats:
    frame = _prepare(bars, session_date)
    auction_rows = frame[frame["clock"] == AUCTION_CLOCK]
    if auction_rows.empty:
        raise ValueError(
            f"No {AUCTION_CLOCK} auction bar for {symbol} on {session_date}. "
            "HSI大期 day session prints the auction on the 09:16 minute."
        )
    auction = auction_rows.iloc[-1]
    ao = _required(auction["open"], f"{AUCTION_CLOCK} open")
    auction_volume = _required(auction["volume"], f"{AUCTION_CLOCK} volume")

    segment = frame[frame["clock"].between(SEGMENT_START, SEGMENT_END)]
    if segment.empty:
        raise ValueError(f"No bars between {SEGMENT_START} and {SEGMENT_END}.")
    segment_high = _required(segment["high"].max(), "segment high")
    segment_low = _required(segment["low"].min(), "segment low")

    window = frame[frame["clock"].between(MINUTE_START, MINUTE_END)]
    minutes: list[MinutePrint] = []
    for row in window.itertuples(index=False):
        close = _required(row.close, f"{row.clock} close")
        volume = _required(row.volume, f"{row.clock} volume")
        minutes.append(MinutePrint(row.clock, close, volume, _mark(close, ao)))
    expected = tuple(_clocks(MINUTE_START, MINUTE_END))
    present = {item.clock for item in minutes}
    missing = tuple(clock for clock in expected if clock not in present)
    if minutes:
        average = sum(item.volume for item in minutes) / len(minutes)
        average_gap = average - MINUTE_VOLUME_BENCHMARK
    else:
        average = None
        average_gap = None

    return SessionStats(
        symbol=symbol,
        session_date=session_date,
        ao=ao,
        auction_volume=auction_volume,
        auction_gap=auction_volume - AUCTION_VOLUME_BENCHMARK,
        segment_high=segment_high,
        segment_low=segment_low,
        segment_last_clock=str(segment["clock"].max()),
        minutes=tuple(minutes),
        missing_clocks=missing,
        average_volume=average,
        average_gap=average_gap,
        source=source,
    )


def render_report(stats: SessionStats) -> str:
    lines = [
        f"HSI大期 ({stats.symbol}) — {stats.session_date}",
        "",
        f"🅰️🅾️價：{format_points(stats.ao)}",
        "",
        f"{SEGMENT_START}–{SEGMENT_END}",
        f"👉整段最高價：{format_points(stats.segment_high)}",
        f"👉整段最低價：{format_points(stats.segment_low)}",
    ]
    if stats.segment_last_clock < SEGMENT_END:
        lines.append(f"（{SEGMENT_START}–{SEGMENT_END} 尚未齊全，現有至 {stats.segment_last_clock}）")
    lines.extend(
        [
            "",
            f"[詳細統計｜{stats.session_date}]",
            f"{AUCTION_CLOCK} ｜ ",
            f"🅰️🅾️開市價：{stats.ao:.2f}",
            f"成交量：{format_volume(stats.auction_volume)}",
            f"👉 標準量 {AUCTION_VOLUME_BENCHMARK:g}",
            f"差距：{format_gap(stats.auction_gap)}",
            "",
            f"{MINUTE_START}–{MINUTE_END}",
            "收市價AO之上🟢陽/之下🔴陰：",
        ]
    )
    if not stats.minutes:
        lines.append("（這個時段還沒有分鐘線）")
    for item in stats.minutes:
        lines.append(f"{item.clock} ｜ {item.mark} {format_points(item.close)}")
    if stats.missing_clocks:
        lines.append(f"缺少分鐘：{', '.join(stats.missing_clocks)}")
    lines.extend(["", f"{MINUTE_START}–{MINUTE_END} 分鐘數：{len(stats.minutes)}"])
    if stats.average_volume is None or stats.average_gap is None:
        lines.extend(["平均成交量：—", f"👉 標準平均量 {MINUTE_VOLUME_BENCHMARK:g}", "差距：—"])
    else:
        lines.extend(
            [
                f"平均成交量：{stats.average_volume:.2f}",
                f"👉 標準平均量 {MINUTE_VOLUME_BENCHMARK:g}",
                f"差距：{format_gap(stats.average_gap)}",
            ]
        )
    lines.append("")
    if stats.source == "sample":
        lines.append("（示範數據：2026-12-01 筆記。不是即時行情。）")
    else:
        lines.append(
            "資料：GET /api/v1.0/quote/"
            f"{stats.symbol}/history-kline  ktype=1（1分鐘） autype=0（不復權）"
        )
    return "\n".join(lines)


def sample_bars_2026_12_01() -> pd.DataFrame:
    """Bars that reproduce the 2026-12-01 notes.

    The 14 minute volumes sum to 4216, so the mean prints as 301.14 and the
    gap against 450 prints as -148.86. The segment high and low are wicks,
    not closes. Volumes after 09:30 are present so they can be checked as
    excluded from that average.
    """
    closes = {
        "09:17": 22648,
        "09:18": 22617,
        "09:19": 22599,
        "09:20": 22614,
        "09:21": 22585,
        "09:22": 22597,
        "09:23": 22600,
        "09:24": 22612,
        "09:25": 22609,
        "09:26": 22607,
        "09:27": 22590,
        "09:28": 22587,
        "09:29": 22578,
        "09:30": 22565,
    }
    rows: list[dict[str, object]] = [
        _bar("2026-12-01 09:16:00", 22615, 22615, 22615, 22615, 936),
    ]
    previous = 22615.0
    for clock, close in closes.items():
        high = 22656.0 if clock == "09:17" else max(previous, close)
        low = min(previous, close)
        volume = 303 if clock == "09:17" else 301
        rows.append(_bar(f"2026-12-01 {clock}:00", previous, high, low, close, volume))
        previous = float(close)
    rows.extend(
        [
            _bar("2026-12-01 09:31:00", 22565, 22580, 22568, 22570, 100),
            _bar("2026-12-01 09:32:00", 22570, 22575, 22562, 22562, 100),
            _bar("2026-12-01 09:33:00", 22562, 22570, 22561, 22564, 100),
        ]
    )
    return pd.DataFrame(rows)


def format_points(value: float) -> str:
    if _is_whole(value):
        return str(int(round(value)))
    return f"{value:.2f}"


def format_volume(value: float) -> str:
    if _is_whole(value):
        return str(int(round(value)))
    return f"{value:.2f}"


def format_gap(value: float) -> str:
    rendered = str(int(round(value))) if _is_whole(value) else f"{value:.2f}"
    if value > 0 and not rendered.startswith("+"):
        return f"+{rendered}"
    return rendered


def _prepare(bars: pd.DataFrame, session_date: str) -> pd.DataFrame:
    _require_date(session_date)
    frame = bars.copy()
    if "time_key" not in frame.columns:
        raise ValueError("Minute bars are missing time_key.")
    frame["time_key"] = frame["time_key"].astype(str)
    frame = frame[frame["time_key"].str.startswith(session_date)].copy()
    frame["clock"] = frame["time_key"].str.slice(11, 16)
    frame = frame[frame["clock"].str.fullmatch(r"\d{2}:\d{2}", na=False)].copy()
    for column in ("open", "high", "low", "close", "volume"):
        if column not in frame.columns:
            frame[column] = pd.NA
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    span = frame[["open", "close"]]
    frame["high"] = frame["high"].fillna(span.max(axis=1))
    frame["low"] = frame["low"].fillna(span.min(axis=1))
    frame = frame.sort_values("time_key").drop_duplicates("clock", keep="last")
    return frame.reset_index(drop=True)


def _mark(close: float, ao: float) -> str:
    if close > ao + 1e-6:
        return "🟢陽"
    if close < ao - 1e-6:
        return "🔴陰"
    return "⚪平"


def _clocks(start: str, end: str) -> list[str]:
    hour, minute = (int(part) for part in start.split(":"))
    end_hour, end_minute = (int(part) for part in end.split(":"))
    labels: list[str] = []
    while (hour, minute) <= (end_hour, end_minute):
        labels.append(f"{hour:02d}:{minute:02d}")
        minute += 1
        if minute == 60:
            hour += 1
            minute = 0
    return labels


def _bar(time_key: str, open_: float, high: float, low: float, close: float, volume: float) -> dict[str, object]:
    return {
        "time_key": time_key,
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
    }


def _required(value: object, label: str) -> float:
    number = pd.to_numeric(value, errors="coerce")
    if pd.isna(number):
        raise ValueError(f"Missing {label}.")
    return float(number)


def _is_whole(value: float) -> bool:
    return abs(value - round(value)) < 1e-6


def _require_date(session_date: str) -> None:
    try:
        datetime.strptime(session_date, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError(f"Session date must be YYYY-MM-DD, got {session_date!r}.") from exc


def _configure_stdout() -> None:
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        try:
            reconfigure(encoding="utf-8")
        except (OSError, ValueError):
            return None
    return None


if __name__ == "__main__":
    raise SystemExit(main())
