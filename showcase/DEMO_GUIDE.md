# Demonstration

About ten minutes. Start with `./scripts/showcase_start.sh`, wait for `./scripts/showcase_verify.sh` to pass, and let the nodes run for five minutes so the charts have history. Open <http://127.0.0.1:8000/> and, in another tab, <http://127.0.0.1:1880/ui/>.

Say this first: the readings come from simulated nodes. The path from MQTT onward is the one a real ESP32 will use, but no physical sensor has been connected.

### 1. The twin follows the tank (2 min) — Tank twin

- The blue level is the twin's estimate and the white line is the probe's reading.
- Point out measured level, inflow, modelled outflow, rate of change and the level it will settle at. All come from `A dh/dt = Q_in − k√h`.
- The ± figure is the twin's 95 % range.

### 2. The sensor fails (2 min) — Tank twin, fault controls

- Start a sensor fault on tank 1. The status changes to *Estimating*, the range widens with time, and tank 2 carries on.
- Restore it. The twin locks on again, and the gap is refilled using the readings on both sides of it. Recovered values are drawn in their own colour and never stored as measurements.

### 3. What if (1 min) — Scenarios

- Run a surge or a blocked outlet from the tank's present level. The live twin is not touched. Read off when the warning (70 %) and critical (85 %) levels would be reached.

### 4. How good is it (2 min) — Validation

- Measured against estimated on the live record, then the benchmark, where the true level is known.
- Twin 0.096 cm mean absolute error with an inflow meter, sensor alone 0.234 cm.
- Be open about the limit: after five minutes without readings or an inflow meter the twin is hardly better than holding the last value.

### 5. Chennai (2 min) — Rainfall and reservoirs, Flood model, City map

- Gauge rainfall by sub-basin, five reservoirs, and the hourly rain of Cyclone Michaung from ERA5 reanalysis, which is not a gauge record.
- Run *Heavy monsoon rainfall*, compare it with *Reduced drainage*, and open the map. The water balance is shown with every run.
- The grid is 150 m. It compares scenarios and shows low ground. It does not give the depth at one building, and it has not been calibrated against surveyed flood depths.

### 6. Underneath (1 min) — System, Node-RED

- Services, message counts, rejected messages and stored records.
- Node-RED reads the same broker independently of the API.

## Questions to expect

**Is this real data?** Rainfall, reservoirs and terrain are. Tank readings are simulated until the bench is wired.

**Why a filter and not just the equation?** The equation alone needs the inflow. When it is guessed, the model loses to a straight line in our own three-seed benchmark. The filter works the unknown flow out from the readings.

**Do the tanks drive the city map?** No. They share a server and nothing else.
