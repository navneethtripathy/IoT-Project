# Demonstration

About twelve minutes. Start with `./scripts/showcase_start.sh`, wait for `./scripts/showcase_verify.sh` to pass, and let the nodes run for five minutes so the charts have history. Open <http://127.0.0.1:8000/>.

Say this first: the readings come from simulated nodes. The path from MQTT onward is the one a real ESP32 will use, but no physical sensor has been connected.

*Take the tour* on Mission Control introduces the five sections in about a minute. *Demonstrations*, on the same page, run steps 1 to 5 below with a caption at each step. While one is active an amber strip says that the tanks are in an arranged condition; *Return to normal* ends it.

### 1. Normal operation (1 min) — Mission Control, Digital Twin

- Mission Control gives level, direction and the time to the next alarm for both tanks.
- In the 3D view, select a part to read it. The water is the twin's estimate and the pale ring on it is the 95 % range; the measured level is marked separately. *Drawing* shows the same values flat.

### 2. The sensor fails and returns (1 min) — Digital Twin

- Tank 1 loses its echo. The state changes to *Estimating*, the range widens, and tank 2 carries on.
- When it returns, the gap is refilled from the readings on both sides of it. Recovered values have their own colour and are never stored as measurements.

### 3. Rising inflow and overflow (4 min) — Mission Control, Digital Twin

- Inflow goes to 2.6 times the design rate. Compare the forecast time to 70 % with what happens, then 85 %, then the rim.

### 4. Cyclone Michaung (2 min) — Flood Intelligence

- Hourly rain from the ERA5 reanalysis, which is not a gauge record, drives the flood model through the wettest 24 hours.
- The grid is 150 m and the depths have not been checked against surveys. It compares scenarios and shows low ground. It does not give the depth at one building.

### 5. Comparing mitigation (2 min) — Mitigation Studio

- One storm, why water stands after it, and every supported measure run against it. Read the *what the model leaves out* text aloud.

### 6. How good is it (1 min) — Accuracy and calibration

- Twin 0.095 cm mean absolute error with an inflow meter, sensor alone 0.234 cm, on a simulated tank whose true level is known.
- Be open about the limit: after five minutes without readings or an inflow meter the twin is hardly better than holding the last value.

### 7. Underneath (1 min) — System, Emergency Preparedness

- Select a part in the System diagram to see its state.
- The emergency page comes from official sources, not from the model. *Check official alerts* is the only thing that needs the internet.

## Questions to expect

**Is this real data?** Rainfall, reservoirs and terrain are. Tank readings are simulated until the bench is wired.

**Why a filter and not just the equation?** The equation alone needs the inflow. When it is guessed, the model loses to a straight line in our own three-seed benchmark. The filter works the unknown flow out from the readings.

**Do the tanks drive the city map?** No. They share a server and nothing else.
