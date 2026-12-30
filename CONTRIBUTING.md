# Contributing to CivicTwin-R

Contributions that improve numerical accuracy, geospatial reproducibility, security hardening, test coverage, or documentation clarity are welcome.

## Development Setup

```bash
git clone https://github.com/navneethtripathy/IoT-Project.git
cd IoT-Project
./scripts/setup.sh
source .venv/bin/activate
```

Ensure all services remain bound to `127.0.0.1` when testing locally and never commit `.env`, `.db*`, runtime logs (`.run/`), or personal filesystem paths.

## Code Quality & Verification Before Opening a Pull Request

```bash
make lint
for s in scripts/*.sh; do bash -n "$s"; done
pytest --ignore=tests/test_influxdb.py --ignore=tests/test_live_showcase_integration.py tests/
```

After changing the interface, also run `python scripts/verify_browser_qa.py` with `./scripts/showcase_start.sh` active. It exercises every view on desktop, tablet and phone sizes and fails on script errors or requests to other hosts. CI runs all of this, compiles the firmware and tests the Docker stack.

When reporting accuracy, average over all seeds and show the spread. Never quote one seed.

## Data & Scientific Integrity Guidelines

- Keep `data/processed/chennai_arg_rainfall.csv`, `data/processed/chennai_reservoirs.csv`, `data/raw/cfm_dashboard_raw.json`, and `data/raw/chennai_michaung_hourly_raw.json` unmodified.
- Keep browser libraries and fonts under `backend/app/static/` rather than referencing external CDNs.
- Explicitly distinguish `OBSERVED`, `DERIVED`, `ESTIMATED`, `MODELED`, and `UNAVAILABLE` provenance indicators in both API responses and UI labels.
