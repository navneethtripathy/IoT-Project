# Hydrological & Numerical Methodology

## 1. Urban 2D Overland Flow Routing (Workstream A)

Surface flood screening over the South Chennai pilot domain (`80.045°E–80.285°E`, `12.905°N–13.055°N`) solves the 2D inertial shallow-water approximation via **Landlab `OverlandFlow`** (de Almeida et al. 2012) on an `EPSG:32644` metric grid (`111 × 175` cells, `dx = 150 m`, `18,136` active land cells):

$$\frac{\partial h}{\partial t} + \nabla \cdot \mathbf{q} = i_{\text{rain}}(t) + q_{\text{spillway}}(t) - f_{\text{infil}}(x, y, t) - d_{\text{drain}}(x, y, t)$$

### Implementation Guarantees
- **Channel Hydro-Conditioning (`geoprocessor.py`):** Major river and canal pixels (`Adyar`, `Chembarambakkam surplus`, `Buckingham Canal`, `Pallikaranai`, `Cooum`, `Okkiyam`) undergo 7×7 valid-land minimum filtering plus downstream monotonicity breaching toward coastal ocean cells (`z = 0.0 m`) to prevent artificial DSM bridge decks from blocking river conveyance.
- **Single-Pass Loss Accounting (`terrain_hydrology.py`):** Permeable soil infiltration (`1 - impervious_fraction`) and capped stormwater drainage sinks are deducted without double-counting and strictly bounded by available cell water (`h >= 0`).
- **Spillway Inflow Routing:** Chembarambakkam discharge (`m³/s = cusecs * 0.0283168`) is injected incrementally at each adaptive CFL substep across the 4 headwater channel cells to preserve numerical smoothness (`relative mass-balance error < 0.2%`).

### Implemented Urban Scenarios (`PREDEFINED_SCENARIOS`)

| Scenario ID | Forcing | Purpose |
| :--- | :--- | :--- |
| `normal` | `0 mm/hr`, `2h`, `100%` drainage | Dry-weather baseline (`0.000 MCM` ponding) |
| `heavy_rainfall` | `45 mm/hr`, `4h`, `100%` drainage | Representative convective monsoon event |
| `extreme_rainfall` | `85 mm/hr`, `6h`, `80%` drainage | Hypothetical severe cloudburst stress test |
| `reduced_drainage` | `45 mm/hr`, `4h`, `25%` drainage | Isolates urban stormwater clogging impact |
| `improved_drainage` | `45 mm/hr`, `4h`, `200%` drainage | Counterfactual capacity upgrade assessment |
| `michaung_replay` | Peak `24h` CSV hourly hyetograph | Cyclone Michaung rain, December 2023, ERA5 reanalysis |
| `monitoring_dropout` | `55 mm/hr`, `4h`, `75%` drainage | Evaluates uncertainty (`±35%`) under telemetry gaps |
| `reservoir_discharge` | `25 mm/hr`, `12h`, `25,000 cusecs` | Chembarambakkam spillway wave down Adyar valley |

### Metric Spatial Exposure & Bounded Sensitivity (`exposure_engine.py`)
- **Single-Count Vector-Raster Intersection (`EPSG:32644`):** Each building polygon (`18,198`), deduplicated road (`48,769`), and bridge (`1,229`) is intersected in meters against active land cells (`>= threshold_m`, default `0.15 m`) using Shapely `STRtree`. Multi-cell assets are counted at most once and attributed only for overlapping wet footprint area / segment length.
- **Official Boundary Aggregation:** Evaluates `36` South Chennai watersheds and `200` Greater Chennai Corporation (GCC) wards with explicit domain coverage % separation (`in_computational_domain`) so out-of-domain or perimeter wards are never misrepresented as zero-flooding.
- **Bounded Parameter Sensitivity:** Executes `3–7` real Landlab 2D OverlandFlow sweeps across user-selected parameter bounds without claiming calibrated probabilistic confidence intervals.

---

## 2. Experimental Tank Physics & Parameter Calibration (Workstream B)

Water depth $h(t)$ inside cylindrical validation tanks (`tank_01`: $H = 50\text{ cm}, A = 299.87\text{ cm}^2, k = 4.5$; `tank_02`: $H = 60\text{ cm}, A = 450.13\text{ cm}^2, k = 6.0$) satisfies Torricelli mass continuity:

$$\frac{dh}{dt} = \frac{Q_{\text{in}}(t) - k\sqrt{h(t)}}{A}$$

Forward trajectories integrate with a fixed-step **4th-Order Runge-Kutta (RK4)** solver ($\Delta t = 1.0\text{ s}$). During unforced drain-down ($Q_{\text{in}} = 0$), exact integration yields $2A(\sqrt{h_0} - \sqrt{h_t}) = k t$, enabling zero-intercept Ordinary Least Squares recovery of $\hat{k}$. On synthetic Gaussian-noise tests ($\sigma = 0.3\text{ cm}$), OLS calibration recovers $\hat{k} = 4.4749$ against true $k = 4.5000$ ($0.56\%$ error, $R^2 = 0.9942$).

### Live twin (`digital_twin/live_twin.py`)

The live twin is an extended Kalman filter with two states: the level $h$ and the unexplained flow $b$.

$$\frac{dh}{dt} = \frac{Q_{\text{metered}} + b - k\sqrt{h}}{A}, \qquad \frac{db}{dt} = \text{random walk}$$

- **With an inflow meter**, $b$ is flow the calibrated model cannot account for: positive when the outlet is restricted or water enters unmetered, negative for a leak.
- **Without one**, $Q_{\text{metered}} = 0$ and $b$ is the inflow itself, inferred from the level.
- **Anomalies.** A reading further from the prediction than five standard deviations (and at least 1.5 cm) is rejected. Three consecutive readings that agree with each other are accepted as a real step in level.
- **Outages.** The model runs on alone and its variance grows. The state is `synced`, `estimating` or `diverged`, the last once the estimate is too uncertain to be useful.
- **Recovery.** When readings return, the gap is re-estimated using both ends. Recovered values are stored separately from measurements.
- **Constraints.** The level stays between empty and full, and water above the rim is counted as overflow. Near the rim the metered filter stops updating $b$, because a full tank reads the same whatever flows in.

**Level from distance.** The probe hangs a fixed distance above the tank floor (75 cm and 85 cm), so level is mounting height minus measured distance. The mount must clear the rim by the probe's 20 cm blind zone, or the alarm levels cannot be measured.

Measured against estimated on the live record is scored one step ahead and in free-run, over unbroken stretches only: a reset or refill ends a stretch, a lone spike does not.

---

## 3. Missing-Data Evaluation

Both benchmarks use a simulated tank whose true level is known. Methods marked *live* see only past readings. Methods marked *afterwards* also use the first reading after the gap.

### Live twin (`experiments/run_twin_validation.py`)

Sensor noise 0.3 cm, outlet coefficient up to ±8 % off its calibration, inflow changes unknown to the twin. Mean absolute error in cm:

| Inflow | Gap | Hold last (live) | Trend (live) | Twin (live) | Straight line (afterwards) | Twin (afterwards) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| Metered | 30 s | 0.372 | 1.058 | 0.129 | 0.173 | 0.128 |
| Metered | 60 s | 0.634 | 1.680 | 0.208 | 0.206 | 0.159 |
| Metered | 120 s | 1.106 | 2.191 | 0.430 | 0.294 | 0.246 |
| Metered | 300 s | 2.354 | 3.052 | 1.857 | 0.912 | 0.765 |
| Not metered | 30 s | 0.372 | 1.058 | 0.254 | 0.173 | 0.141 |
| Not metered | 60 s | 0.634 | 1.680 | 0.388 | 0.206 | 0.173 |
| Not metered | 120 s | 1.106 | 2.191 | 0.687 | 0.294 | 0.249 |
| Not metered | 300 s | 2.354 | 3.052 | 2.296 | 0.912 | 0.790 |

With no gap, the sensor's error is 0.234 cm and the twin's is 0.095 cm (metered) or 0.138 cm (not metered). The 95 % range contains the truth 98.1 % and 96.8 % of the time.

### Open-loop model (`experiments/run_three_method_reconstruction.py`)

Noise-free readings, a baseline inflow the model has to assume, and no filter. Mean of seeds 42, 101 and 2024, in cm:

| Gap | Hold last (live) | Trend (live) | Model (live) | Straight line (afterwards) |
| ---: | ---: | ---: | ---: | ---: |
| 15 s | 0.2313 | 0.0527 | 0.2020 | 0.0302 |
| 30 s | 0.3541 | 0.1403 | 0.3412 | 0.0777 |
| 60 s | 0.5434 | 0.4088 | 0.6064 | 0.2485 |
| 120 s | 0.8858 | 0.9752 | 1.2120 | 0.6164 |

The spread between seeds is large: the model's 15 s error runs from 0.023 (seed 42) to 0.362 (seed 101). This document used to quote seed 42 alone, which made the open-loop model look like the best method for short gaps. It is not.
