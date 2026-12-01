# HSI大期 09:16 AO report

Prints the Hang Seng Index futures (HSI大期, `HK.HSImain`) opening report from Futu minute bars. The layout follows the 09:16 auction note: AO price, the 09:16–09:33 high and low, the 09:16 volume against JK Sir’s 1,500 benchmark, and each 09:17–09:30 close marked 陽 or 陰 against that open.

Hong Kong and Taipei are both UTC+8, so “today” is the Hong Kong session date.

## How the figures map onto Futu

The script calls the REST quote API described at [富途 API 概覽](https://open.futunn.com/zh-hk/api/overview/).

| Figure | Request | Bar | Field |
| --- | --- | --- | --- |
| 🅰️🅾️價 / 開市價 | [歷史 K 線](https://open.futunn.com/zh-hk/api/quote/basic-data/history-kline) `ktype=1`, `autype=0` | 09:16 | `open` |
| 成交量, then 差距 against 1,500 | same | 09:16 | `volume - 1500` |
| 整段最高價 / 最低價 | same | 09:16–09:33 inclusive | `max(high)` / `min(low)` |
| 🟢陽 / 🔴陰 | same | each minute 09:17–09:30 | `close` against the 09:16 `open` |
| 平均成交量, then 差距 against 450 | same | those 14 minutes only | `mean(volume) - 450` |
| Forming minute | [當前 K 線](https://open.futunn.com/zh-hk/api/quote/realtime/cur-kline) `ktype=1` | latest bar | `open_price`, `close_price`, `high_price`, `low_price` |

`ktype=1` is the 1-minute bar. `autype=0` is unadjusted, so the futures price stays on the tape. For one session, pass the next calendar date as `end`. Minute bars stop at 00:00 on that end date, which keeps the session you asked for in the response.

`volume` is divided by `10 ** volume_precision`. HSI futures use precision 0. The 1,500 and 450 benchmarks are JK Sir’s figures, stored as constants in `hsi_ao_report.py`.

The day open is the **09:16** auction bar. Bars from 00:00 to 03:00 on that same calendar date belong to the night session.

## Run it

Python 3.10 or newer.

```bash
pip install -r requirements.txt
python hsi_ao_report.py --sample
```

`--sample` prints the 2026-12-01 note (AO 22615, high 22656, low 22561, auction volume 936, average volume 301.14). It does not call Futu. The last line says it is sample data.

Live data needs a bearer token with scope `quote:read`. Create one from the [getting started](https://open.futunn.com/zh-hk/api/overview/getting-started) page, then:

```bash
# Windows PowerShell
$env:FUTU_ACCESS_TOKEN = "your-access-token"
python hsi_ao_report.py

# macOS / Linux
export FUTU_ACCESS_TOKEN="your-access-token"
python hsi_ao_report.py --date 2026-12-01
```

In Visual Studio, put `FUTU_ACCESS_TOKEN` in the project’s debug environment (or a local `.env` loaded by your runner). Do not commit the token. If the console shows empty boxes instead of 🟢 and 🔴, set the environment variable `PYTHONIOENCODING` to `utf-8`.

The script reconfigures standard output to UTF-8 when the interpreter allows it.

## Project files

- `hsi_ao_report.py` — builds and prints the report. This is the file to run.
- `futu_quote.py` — `QuoteClient` and `fetch_session_minutes`, the same entry points as the previous OpenD-style script, now aimed at the REST history K-line.
- `tests/test_hsi_ao_report.py` — the 2026-12-01 numbers, pagination, and the current-bar overwrite.

```bash
python -m unittest discover -s tests -t .
```
