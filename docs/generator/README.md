# Generator guide

[`guide.md`](guide.md) (printable: `exports/generator_guide.pdf`, US Letter, kept with the main panel) says which breakers to turn on when the house runs on the generator, in what order, and which to leave off. It is generated; don't edit it by hand.

## Regenerating

```bash
PROMETHEUS_URL=http://your-prometheus:9090 python scripts/generate_generator_guide.py
```

It takes a few minutes. Run it from a clean, committed tree (the footer records the git revision), commit `docs/generator/guide.md` and `exports/generator_guide.pdf`, and reprint the PDF for the panel. Regenerate after changing the plan, after adding or repurposing a breaker, or when the season's loads have changed the numbers.

## Where things live

- **The plan** is in `scripts/generate_generator_guide.py`: `PHASES` (breakers to turn on, in order, with notes and estimates for circuits that have no sensor), `OFF` (breakers to leave off, with the reason) and the AC procedure (`AC_NEEDS`, `AC_THEN`). The script refuses to run if a breaker is in neither list, in both, or if a garage breaker comes before the garage feed 5/7.
- **Circuit descriptions** come from the fixtures' `panel_label`s, as on the panel door directory.
- **Numbers** come from `scripts/power_report.py`'s measurements of each breaker's `power_sensors` (see the power report section of [docs/usage.md](../usage.md)).

## Equipment

- Generator: 12,000 W surge, 9,500 W running.
- Transfer switch: 40 A max, which is 9,600 W at 240 V or 4,800 W per leg, so staying under the generator's running rating also stays under the switch's.

## Decisions

- **Motor loads first:** the transfer switch manufacturer recommends it. Compressors and blower motors draw several times their running current when they start, so they go on while the generator has the most headroom, one at a time.
- **Garage:** the chest freezer (G8) is only reachable through the garage subpanel feed 5/7, so 5/7 must be on, with every other garage breaker off first. The garage AC unit shares the G8 outlet and stays off.
- **Basement fridge/freezer** is on 16B.
- **Servers (31B):** the camera recording server (the 2U ProLiant) is turned off first to save load. The energy monitor and surge suppressor (30/32) only matter once the servers are running.
- **Exterior AC (6/8)** stays off. Its running load would fit, but its startup surge has exceeded the generator's surge rating. The guide's AC procedure covers running it anyway: the AC can't run without the furnaces and servers, so everything else is shed, the AC is started and then kept running continuously so it doesn't restart, and the fridges come back after.
- **Kitchen cooktop (15A)** is gas; the circuit only runs the ignitor.
- **Left off:** convenience appliances (dryer, oven, washer, dishwasher, microwave), shop and garage tools (woodshop, metal shop, 14-50R, welder, compressor, garage heater), the whole-house fan, the garage door opener (open it by hand) and a few outlet circuits that aren't needed.

## How the numbers work

- **Sustained peak:** the highest 1-minute average over the past 365 days, so seasonal loads (furnaces, AC) count.
- **Typical on:** the 30-day average while the circuit is above its idle level.
- **Phase loads** replay the past year: the highest 1-minute total of every circuit turned on so far. That is what those circuits actually drew together, which is lower than adding up their separate peaks. Circuits without a sensor add their assumed figure (marked "est.") at full value, so the totals lean high.
- **Not counted:** the garage feed 5/7's own reading, because its sensor also sees the garage loads that are left off on generator; G8's estimate stands in for it.
- **Not checked:** leg balance (the 4,800 W per leg limit), and surges shorter than a minute. The enable order is what protects against surges.

## Caveats

- A circuit's past usage isn't a limit: running several space heaters, for example, can exceed anything measured.
- 16B's readings were estimated from current x 120 V until its Emporia CT was fixed on 2026-12-05, which overstates motor loads; the estimate fades out of the 365-day window by 2027-12.
- The estimates for unmonitored circuits (G8, 26, 16A, 12, 17, 15A, 25A, 30/32) are assumptions carried over from the original guide or new guesses, not measurements.
