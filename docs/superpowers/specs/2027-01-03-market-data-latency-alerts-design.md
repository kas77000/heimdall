# Market data latency alerts — design

Date: 2027-01-03

## Goal

Tell the desk which **live orders** are working on late or stale market data,
mainly around the APAC opens, where the problem shows up.

Only orders are reported. Alerts about the feed itself (late ticks in qatt, a
feed gone quiet) were considered and dropped: they do not say which orders are
affected. An alert reading ai3's logs was dropped too: the logs cannot be
reached from Heimdall.

## Why two alerts

ai3 and qatt read the feed separately. qatt is filled by the kdb feed handler;
ai3 has its own subscription and its own queues. So there are two different
failures, and each needs its own reference.

| Alert | Reference | Catches | Blind to |
|---|---|---|---|
| MD latency: ai3 behind qatt | qatt (kdb) | The feed reaches kdb on time but ai3 is late | A delay that hits kdb and ai3 together |
| MD latency: ai3 quote vs Bloomberg | B-PIPE, real time | ai3's bid and ask are not the market's, whatever the cause | Nothing upstream; it is the independent check |

Both are in `examples/alerts/md-latency.json`, in the group **Market data**,
and import switched off.

## What ai3 tells kdb

Both alerts start from `target_oms`, where ai3 writes the market as it saw it
for an order (`FlexOrderStream.addOMSOMS`):

| Column | Meaning |
|---|---|
| `time` | when kdb received the row |
| `lastv` | the day's volume as of the last trade ai3 counted for the order |
| `lastprice` | last trade price ai3 holds |
| `qbid`, `qask` | the quote ai3 holds |
| `bid`, `ask` | **not the quote**: VWAP profile values. Never used here |

Only the newest row of each activated order is used, and only if it was written
in the last 15 seconds. An older row would be compared with today's market and
fire for nothing.

## Alert 1: ai3 behind qatt

Steps:

1. `live` (OMS RT): activated orders (`target` joined to the last
   `target_state`) with their newest `target_oms` row, kept if 15 seconds old
   or less and `lastv > 0`. `oms_ms` is the row's time in milliseconds since
   midnight.
2. `keys` (compute): order id, stock, `lastv`, `oms_ms`.
3. `seen` (QATT RT): for each order, the qatt trades of its stock that kdb
   received up to `oms_ms` (real trades only: `price>0`, `size>0`, not the
   condition codes GC, IA, AC, AF). From those: `qatt_vol`, the day's volume
   kdb had; `missed`, how many trades take the volume past `lastv`; `next_ms`,
   when kdb received the first of them.
4. `behind` (compute): `lag_secs = (oms_ms - next_ms) / 1000`. Keeps orders
   with `missed >= 2` and a lag of 5 seconds or more.

Reading of a line: "when ai3 wrote this row, kdb had already held, for
`lag_secs` seconds, trades that ai3 had not counted". It is a lower bound of
the delay.

Why `missed >= 2`: ai3 does not add the opening auction print to `lastv`
(`OrderMarketStat.addTransaction` returns early for an opening trade). Right
after the open, one trade beyond `lastv` is therefore normal.

## Alert 2: ai3 quote vs Bloomberg

Steps:

1. `live` (OMS RT): as above, kept if the row has a two-sided quote
   (`qbid>0`, `qask>0`, `qbid<qask`). `bbg` is the Bloomberg ticker: stock
   code, ai3 suffix, `Equity` (`005930.KS` → `005930 KS Equity`), with `.JP`
   mapped to `JT`.
2. `prices` (B-PIPE snap): live `BID` and `ASK`.
3. `stale` (compute): keeps orders where ai3's quote cannot be true against
   Bloomberg's: `qbid > ASK` or `qask < BID`, by more than 10 bps of
   Bloomberg's mid. `off_bps` is that distance; `ai3_is` says ABOVE or BELOW.

Equality is not tested: the two quotes are taken a few seconds apart, and a
snap can take up to 10 seconds. Bloomberg quotes that are crossed or have one
side missing (auctions) are not judged.

## Common settings

| Setting | Value |
|---|---|
| Result | One line per order: ids, basket, trader, stock, side, algo, size, and the evidence |
| Severity | warning for 1 or 2 orders, critical from 3 |
| Notifies again | only when a new order appears on the list (new lines highlighted) |
| Channel | Gjallarhorn pop-up to every trader; no email set |
| Active hours | weekdays 06:55 to 12:15 Hong Kong time: Australia's open through India's |
| Interval | 15 seconds (qatt), 30 seconds (Bloomberg) |
| Connections | `OMS RT`, `QATT RT`, `bpipe`, as in the other examples |

Thresholds to tune after a few days of runs: 5 seconds, 2 trades, 10 bps,
15 seconds of row age.

## To verify on a live day

None of this has run against real kdb: q cannot be run on the development
machine. Before switching the alerts on, run each with *Test run* in the
Builder and check:

1. **How often ai3 writes `target_oms`.** The code shows a write at each order
   state change and a throttled write (`oms_print_period`, 5 seconds), but the
   callers of the throttled one are not in the ai3 code available. If rows are
   rare, the alerts stay quiet rather than wrong, but cover few orders.
2. **`lastv` against qatt's `totalVolume`.** They must count the same volume
   (same exchange, not composite against primary). Where ai3 ignores trades
   that qatt keeps, `missed` will be above 0 on a normal day and the 2-trade
   floor has to rise, or those trades be filtered in `seen`.
3. **Clocks.** `target_oms.time` and `qatt.time` must both be the kdb servers'
   local time, on synchronised machines.
4. **Column names and types**: `id_server` in `target`, `target_state` and
   `target_oms`; `time` castable to a q time.
5. **Bloomberg tickers** for every market traded: the suffix map only changes
   `.JP`; add a market to `m` in the `live` query if its Bloomberg code differs.
6. **Markets with several auction prints at the open** (Hong Kong): check the
   2-trade floor is enough between the auction and continuous trading.

A day on which the latency is known to have happened is the best test: the
same queries against the historical servers, for that date, should list the
orders that were affected.

## Tests

`tests/test_example_md_latency.py`: both alerts validate against the work
connections, import switched off, and run end to end against fake kdb and
B-PIPE answers (an order 8 seconds behind is listed; an opening print alone is
not; 4.999 seconds is not; a quote 1% away is listed; a 5 bps gap, a crossed
Bloomberg quote and a missing side are not; no live order is a quiet check).
