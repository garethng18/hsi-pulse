"""Checks the 2026-12-01 notes and the history-kline field mapping."""

from __future__ import annotations

import unittest
from datetime import datetime, timezone

import pandas as pd

from futu_quote import QuoteClient, bars_from_kline_list, fetch_session_minutes, time_key_to_local_text
from hsi_ao_report import build_stats, render_report, sample_bars_2026_12_01


def _ms(year: int, month: int, day: int, hour: int, minute: int) -> int:
    moment = datetime(year, month, day, hour, minute, tzinfo=timezone.utc)
    return int(moment.timestamp() * 1000)


class ReportTests(unittest.TestCase):
    def test_sample_matches_the_notes(self) -> None:
        stats = build_stats(sample_bars_2026_12_01(), "2026-12-01", "HK.HSImain", "sample")
        self.assertEqual(stats.ao, 22615)
        self.assertEqual(stats.auction_volume, 936)
        self.assertEqual(stats.auction_gap, -564)
        self.assertEqual(stats.segment_high, 22656)
        self.assertEqual(stats.segment_low, 22561)
        self.assertEqual(len(stats.minutes), 14)
        self.assertEqual(stats.missing_clocks, ())
        self.assertAlmostEqual(stats.average_volume or 0, 4216 / 14)
        self.assertAlmostEqual(stats.average_gap or 0, 4216 / 14 - 450)
        self.assertEqual([item.mark for item in stats.minutes[:2]], ["🟢陽", "🟢陽"])
        self.assertTrue(all(item.mark == "🔴陰" for item in stats.minutes[2:]))
        # 09:30 close is 22565. The segment low is a later wick, not that close.
        self.assertNotEqual(min(item.close for item in stats.minutes), stats.segment_low)
        # 09:31–09:33 volume must stay out of the 14-minute average.
        self.assertNotAlmostEqual(stats.average_volume or 0, (4216 + 300) / 17)

        text = render_report(stats)
        self.assertEqual(
            text,
            "\n".join(
                [
                    "HSI大期 (HK.HSImain) — 2026-12-01",
                    "",
                    "🅰️🅾️價：22615",
                    "",
                    "09:16–09:33",
                    "👉整段最高價：22656",
                    "👉整段最低價：22561",
                    "",
                    "[詳細統計｜2026-12-01]",
                    "09:16 ｜ ",
                    "🅰️🅾️開市價：22615.00",
                    "成交量：936",
                    "👉 標準量 1500",
                    "差距：-564",
                    "",
                    "09:17–09:30",
                    "收市價AO之上🟢陽/之下🔴陰：",
                    "09:17 ｜ 🟢陽 22648",
                    "09:18 ｜ 🟢陽 22617",
                    "09:19 ｜ 🔴陰 22599",
                    "09:20 ｜ 🔴陰 22614",
                    "09:21 ｜ 🔴陰 22585",
                    "09:22 ｜ 🔴陰 22597",
                    "09:23 ｜ 🔴陰 22600",
                    "09:24 ｜ 🔴陰 22612",
                    "09:25 ｜ 🔴陰 22609",
                    "09:26 ｜ 🔴陰 22607",
                    "09:27 ｜ 🔴陰 22590",
                    "09:28 ｜ 🔴陰 22587",
                    "09:29 ｜ 🔴陰 22578",
                    "09:30 ｜ 🔴陰 22565",
                    "",
                    "09:17–09:30 分鐘數：14",
                    "平均成交量：301.14",
                    "👉 標準平均量 450",
                    "差距：-148.86",
                    "",
                    "（示範數據：2026-12-01 筆記。不是即時行情。）",
                ]
            ),
        )

    def test_midnight_bar_is_not_the_day_open(self) -> None:
        bars = sample_bars_2026_12_01()
        night = pd.DataFrame(
            [
                {
                    "time_key": "2026-12-01 00:16:00",
                    "open": 1,
                    "high": 30000,
                    "low": 1,
                    "close": 1,
                    "volume": 99999,
                }
            ]
        )
        stats = build_stats(pd.concat([night, bars], ignore_index=True), "2026-12-01", "HK.HSImain", "futu")
        self.assertEqual(stats.ao, 22615)
        self.assertEqual(stats.auction_volume, 936)
        self.assertEqual(stats.segment_high, 22656)
        self.assertEqual(stats.segment_low, 22561)

    def test_flat_close_is_neither_yang_nor_yin(self) -> None:
        bars = pd.DataFrame(
            [
                {
                    "time_key": "2026-12-01 09:16:00",
                    "open": 100,
                    "high": 101,
                    "low": 99,
                    "close": 100,
                    "volume": 10,
                },
                {
                    "time_key": "2026-12-01 09:17:00",
                    "open": 100,
                    "high": 100,
                    "low": 100,
                    "close": 100,
                    "volume": 4,
                },
            ]
        )
        stats = build_stats(bars, "2026-12-01", "HK.HSImain", "futu")
        self.assertEqual(stats.minutes[0].mark, "⚪平")
        self.assertEqual(stats.segment_last_clock, "09:17")
        self.assertIn("尚未齊全，現有至 09:17", render_report(stats))
        self.assertIn("缺少分鐘：", render_report(stats))

    def test_positive_auction_gap_has_a_sign(self) -> None:
        bars = sample_bars_2026_12_01()
        bars.loc[bars["time_key"] == "2026-12-01 09:16:00", "volume"] = 1600
        stats = build_stats(bars, "2026-12-01", "HK.HSImain", "futu")
        self.assertIn("差距：+100", render_report(stats))


class QuoteClientTests(unittest.TestCase):
    def test_time_zone_accepts_hours_and_minutes(self) -> None:
        stamp = _ms(2026, 12, 1, 1, 16)
        self.assertEqual(time_key_to_local_text(stamp, 8), "2026-12-01 09:16:00")
        self.assertEqual(time_key_to_local_text(stamp, 480), "2026-12-01 09:16:00")

    def test_volume_precision_and_cur_kline_names(self) -> None:
        stamp = _ms(2026, 12, 1, 1, 16)
        history = bars_from_kline_list(
            [
                {
                    "time_key": stamp,
                    "time_zone": 8,
                    "open": 22615,
                    "close": 22615,
                    "high": 22615,
                    "low": 22615,
                    "volume": 9360,
                }
            ],
            volume_precision=1,
        )
        self.assertEqual(history.iloc[0]["volume"], 936)
        self.assertEqual(history.iloc[0]["time_key"], "2026-12-01 09:16:00")

        live_stamp = _ms(2026, 12, 1, 1, 17)
        live = bars_from_kline_list(
            [
                {
                    "time_key": live_stamp,
                    "open_price": 22615,
                    "close_price": 22648,
                    "high_price": 22656,
                    "low_price": 22610,
                    "volume": 303,
                }
            ]
        )
        self.assertEqual(live.iloc[0]["close"], 22648)
        self.assertEqual(live.iloc[0]["high"], 22656)

    def test_history_pages_backward_until_the_auction_bar(self) -> None:
        calls: list[tuple[str, dict]] = []

        def transport(path: str, params):
            calls.append((path, dict(params)))
            if path.endswith("/cur-kline"):
                return {"ret_code": 0, "data": {"kline_list": []}}
            if "page_token" not in params and "next_time" not in params:
                return {
                    "ret_code": 0,
                    "data": {
                        "kline_list": [_row(9, 33, open_=22560, close=22564, high=22570, low=22561, volume=100)],
                        "next_time": 1,
                        "volume_precision": 0,
                    },
                    "pagination": {"has_more": True, "next_page_token": "abc"},
                }
            return {
                "ret_code": 0,
                "data": {
                    "kline_list": [
                        _row(9, 16, open_=22615, close=22615, high=22615, low=22615, volume=936),
                        _row(9, 17, open_=22615, close=22648, high=22656, low=22610, volume=303),
                    ],
                    "volume_precision": 0,
                },
                "pagination": {"has_more": False},
            }

        client = QuoteClient(access_token="test-token", transport=transport)
        bars = fetch_session_minutes(client, "HK.HSImain", "2026-12-01")
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[0][0], "/api/v1.0/quote/HK.HSImain/history-kline")
        self.assertEqual(calls[0][1]["ktype"], 1)
        self.assertEqual(calls[0][1]["autype"], 0)
        self.assertEqual(calls[0][1]["start"], "2026-12-01")
        self.assertEqual(calls[0][1]["end"], "2026-12-02")
        self.assertEqual(calls[1][1]["page_token"], "abc")
        self.assertNotIn("end", calls[1][1])
        auction = bars[bars["time_key"].str.slice(11, 16) == "09:16"].iloc[0]
        self.assertEqual(auction["open"], 22615)
        self.assertEqual(auction["volume"], 936)

    def test_cur_kline_replaces_the_forming_bar(self) -> None:
        def transport(path: str, params):
            if path.endswith("/history-kline"):
                return {
                    "ret_code": 0,
                    "data": {
                        "kline_list": [
                        _row(9, 16, open_=22615, close=22615, high=22615, low=22615, volume=936),
                        _row(9, 17, open_=22615, close=22600, high=22620, low=22590, volume=10),
                        ],
                        "volume_precision": 0,
                    },
                    "pagination": {"has_more": False},
                }
            return {
                "ret_code": 0,
                "data": {
                    "kline_list": [
                        {
                            "time_key": _ms(2026, 12, 1, 1, 17),
                            "open_price": 22615,
                            "close_price": 22648,
                            "high_price": 22656,
                            "low_price": 22610,
                            "volume": 303,
                        }
                    ]
                },
            }

        bars = fetch_session_minutes(
            QuoteClient(access_token="test-token", transport=transport),
            "HK.HSImain",
            "2026-12-01",
        )
        bar = bars[bars["time_key"].str.endswith("09:17:00")].iloc[0]
        self.assertEqual(bar["close"], 22648)
        self.assertEqual(bar["volume"], 303)

    def test_missing_token_does_not_call_the_network(self) -> None:
        def transport(path: str, params):
            raise AssertionError("transport should not be called")

        client = QuoteClient(access_token="", transport=transport)
        with self.assertRaises(RuntimeError) as caught:
            client.request_history_kline("HK.HSImain", "2026-12-01", "2026-12-02")
        self.assertIn("FUTU_ACCESS_TOKEN", str(caught.exception))

    def test_main_sample_exits_cleanly(self) -> None:
        from hsi_ao_report import main

        self.assertEqual(main(["--sample"]), 0)


def _row(hour_hk: int, minute: int, open_: float, close: float, high: float, low: float, volume: int) -> dict:
    return {
        "time_key": _ms(2026, 12, 1, hour_hk - 8, minute),
        "time_zone": 8,
        "open": open_,
        "close": close,
        "high": high,
        "low": low,
        "volume": volume,
    }


if __name__ == "__main__":
    unittest.main()
