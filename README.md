# house-electrical

Wiring diagrams for my house using [QGIS](https://qgis.org/). Currently using `4.4.0-Auckland` release.

See also: https://github.com/jantman/my-house

## Initial Setup

See [docs/setup.md](docs/setup.md).

## Data consistency check (required)

All data lives in the QGIS layers (GeoJSON in `data/`): there is no separate spreadsheet. After **any** change to the data or the project, run:

```bash
python scripts/check_data.py
```

It cross-checks breakers, panels, fixtures, switches, runs and lan (every `circuit_id` is a real breaker, every breaker is used, LAN plates are coherent, no `TODO` anywhere in any text field, no empty or whitespace-only strings, …) and exits non-zero on any problem. Fix everything it reports before committing.

Empty breaker slots: set the breaker's `notes` to exactly `empty slot` (case-insensitive). An empty slot may leave `amps`/`protection` NULL and must not be referenced by any feature. Every other breaker needs integer `amps` and a `protection`, and must be referenced by a fixture, switch, power run or panel feed, whatever its notes say.

To audit a different copy of the data (the pre-commit hook uses this to audit the staged files rather than the working tree):

```bash
python scripts/check_data.py --data-dir /path/to/data
```

A git pre-commit hook runs it automatically. Enable it once per clone:

```bash
git config core.hooksPath scripts/git-hooks
```

## Docs

- [docs/usage.md](docs/usage.md): the layers and their attributes, adding features, filtering to a circuit, and generating the circuit CSV, panel door directory, power report and generator guide.
- [docs/printing.md](docs/printing.md): exporting the per-floor maps.
- [docs/generator/](docs/generator/README.md): the generator circuit enable guide.
