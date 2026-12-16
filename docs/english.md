# NPA · Nonlinear Pressure Advance for Klipper

[Русский](../README.md) · [Quickstart](#quickstart) · [Updating](#updating) · [Macros](#npa_on-and-npa_off-macros) · [Plugin](../nonlinear_pa) · [Offline calibration](../calibrate.py) · [Tests](../tests)

NPA varies the pressure advance coefficient with volumetric flow. It aims to keep a line even as the nozzle slows down, stops and starts moving again. The plugin computes a filament position offset and smooths the corrected position once. Klipper's original extruder kinematics are restored when NPA is disabled.

## Quickstart

Wait until the printer is idle. Connect to the Klipper host over SSH and run these three commands.

~~~sh
git clone https://github.com/ariloulaleelay/klipper-npa.git
cd klipper-npa
python3 install.py
~~~

The [installer](../install.py) builds NPA for `~/klipper` and adds settings and macros to `~/printer_data/config/printer.cfg`. It backs up the file before editing it. For other paths, see [manual installation](#manual-installation).

When you see `NPA installed`, restart Klipper in the same terminal.

~~~sh
sudo systemctl restart klipper
~~~

**In the printer console**, check that the plugin loaded.

~~~gcode
SET_NONLINEAR_PA
~~~

The reply `model=log enabled=0` means NPA is ready. To enable it, add the following line to your start G-code with [your calibrated ALPHA](#calibration-tower). The example uses PLA Matte.

~~~gcode
NPA_ON ALPHA=0.462
~~~

Use `NPA_OFF` in your end G-code to restore stock PA.

## Updating

Wait until the printer is idle and connect to the Klipper host over SSH. If you cloned NPA into a different folder, use that path in the first command.

~~~sh
cd ~/klipper-npa
git pull
python3 install.py
~~~

Once you see `NPA updated`, restart Klipper.

~~~sh
sudo systemctl restart klipper
~~~

Run `SET_NONLINEAR_PA` in the printer console. Expect `enabled=0` after the restart.

The installer rebuilds the library and preserves your settings and macros. When the source files change, it saves the previous plugin under `~/klipper-npa-backups/` and prints the exact path. If the build fails, the previous installation stays in place.

## Controls

`SET_NONLINEAR_PA` without arguments reports the current settings. Check for `enabled=1` after enabling NPA. Without macros, use `M400` followed by `SET_NONLINEAR_PA ENABLE=1 ALPHA=0.462`. Before changing settings, run `M400` and `SET_NONLINEAR_PA ENABLE=0`. The commands leave `printer.cfg` unchanged. NPA starts disabled after a restart.

| Parameter | Value and units | If omitted |
|---|---|---|
| `ALPHA` | Positive coefficient in mm³ | Required with `ENABLE=1` |
| `Q_MIN` | Positive flow threshold in mm³/s | Configured `q_min`, default 1 |
| `SMOOTH_TIME` | Full window width, 0 < T ≤ 0.2 s | Configured `smooth_time` |

### NPA_ON and NPA_OFF macros

Both [macros](../examples/npa_macros.cfg) are installed automatically and include `M400`.

| When | Command | Result |
|---|---|---|
| Start G-code | `NPA_ON ALPHA=0.462` | Enables NPA with the configured threshold and window |
| End G-code | `NPA_OFF` | Restores stock PA |

You can override the settings for one print with `NPA_ON ALPHA=0.462 Q_MIN=1 SMOOTH_TIME=0.040`. Call `NPA_OFF` before changing settings. The [calibration tower](#calibration-tower) uses the separate `NPA_TOWER` macro.

## Try the calibration without a printer

**Experimental.** The plugin uses private Klipper structures. It does not impose speed or acceleration limits on the compensated extruder motion. Check the drive requirements of your toolpath before printing. The measurements below come from experiments with PLA Matte at 180 °C.

From the repository root, run these commands with Python 3.10 or later. They only use the standard library.

~~~sh
python3 calibrate.py fit examples/discharge.csv
python3 calibrate.py rank examples/stops.csv
~~~

| Question | α (mm³) | RMS error (µm) | Largest absolute error (µm) |
|---|---:|---:|---:|
| What slope fits the discharge curve? | 0.462 | 35.4 | 240 |
| Which setting gives the lowest RMS wall error? | **0.498** | **31.3** | 197 |
| Which setting minimizes the single worst defect? | **0.588** | 34.9 | **137** |

![Two objectives for the same set of paired stop profiles](stops.png)

The error columns come from the same 7 ms stop experiment at 16 mm³/s, `Q_MIN=1` and `SMOOTH_TIME=0.040`. These are candidate settings for that motion. The prints used an earlier build with the same logarithmic law. The current build was checked with numerical tests and a Klipper simulator.

## Calibration tower

**You can tune `ALPHA` with a standard pressure advance tower.** Keep `Q_MIN` and `SMOOTH_TIME` fixed, vary `ALPHA` with height and inspect the corners. No photos or discharge measurements are required.

1. Slice the [standard Klipper square tower](https://www.klipper3d.org/Pressure_Advance.html). For this example use a 35 mm tall model, 0.20 mm layers including the first, no raft and no infill. Keep speed and acceleration settings constant and disable automatic stock PA changes in the slicer.
2. Add the contents of [npa_tower.cfg](../examples/npa_tower.cfg) to `printer.cfg` and restart Klipper. The macro fixes `Q_MIN=1` and `SMOOTH_TIME=0.040`. Adjust these in the macro to match your profile.
3. Insert this [`TUNING_TOWER`](https://www.klipper3d.org/G-Codes.html#tuning_tower) command after your start routine and before the first tower layer. The example covers 0.30–0.60 mm³. Choose a range your drive can handle and keep `START` positive.

~~~gcode
TUNING_TOWER COMMAND=NPA_TOWER PARAMETER=ALPHA START=0.30 STEP_DELTA=0.05 STEP_HEIGHT=5 SKIP=0.1
~~~

Klipper sends only `ALPHA` to the macro. At each change, `NPA_TOWER` waits for queued moves with `M400`, disables NPA and enables it with the new α. Targeting `SET_NONLINEAR_PA` directly would omit the required `ENABLE=1`. A slicer tower that sends `SET_PRESSURE_ADVANCE` changes stock PA.

Each 5 mm band increases α by 0.05 mm³. At a 0.20 mm layer height, `SKIP=0.1` gives 25 layers per band. A taller print would keep increasing α.

| Band from bottom | 1 | 2 | 3 | 4 | 5 | 6 | 7 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Center height (mm) | 2.5 | 7.5 | 12.5 | 17.5 | 22.5 | 27.5 | 32.5 |
| `ALPHA` (mm³) | 0.30 | 0.35 | 0.40 | 0.45 | 0.50 | 0.55 | 0.60 |

Inspect the middle of each band, ignoring the seam corner and the first layer after each change. Low compensation can leave bulges. Excessive compensation can round the corners or thin the extrusion just before them. If the cleanest corners are in band 5 at about 22.5 mm, use `ALPHA=0.50`. Refine with a smaller step around the best value.

After the print finishes or is cancelled and the printer is idle, run `RESTART` from the console to clear tower mode. Remove `TUNING_TOWER` from the start G-code. For subsequent prints, pass the selected `ALPHA` to `SET_NONLINEAR_PA ENABLE=1` with the same threshold and window. NPA uses mm³ for `ALPHA`. Stock `pressure_advance` uses seconds.

## How the calculation works

Let $E(t)$ be the nominal filament position, $A$ the filament cross section, $Q=A\dot E$ the nominal printing flow and $Q_0$ the low-flow threshold. The local PA coefficient is the derivative of stored volume with respect to flow. Integrating it gives the volume correction.

$$
K(Q)=\frac{\alpha}{\max(Q,Q_0)},\qquad
B(Q)=\int_0^Q K(q)\,dq=
\begin{cases}
\alpha Q/Q_0, & 0\le Q\le Q_0,\\
\alpha[1+\ln(Q/Q_0)], & Q>Q_0.
\end{cases}
$$

The [native callback](../nonlinear_pa/nonlinear_pa.c) adds $B/A$ to the nominal filament position on PA-eligible printing moves. Travel, retraction and priming retain their nominal positions before smoothing. A single triangular kernel $(h-|u|)/h^2$ over $|u|\le h$ smooths the entire position signal. The half-width $h$ is half of `SMOOTH_TIME`.

For α = 0.462 mm³ and $Q_0=1$ mm³/s at 16 mm³/s, the local coefficient is 0.028875 s and the volume offset is 1.743 mm³. This is 0.725 mm of 1.75 mm filament before smoothing.

## Fit the initial slope

Disable both types of PA. Build up steady flow, switch off feed without retracting and keep moving the nozzle at a known nonzero speed. On a backlit wall estimate the deposited flow $q(t)$ as layer height times local equivalent wall thickness times head speed. Use a geometrically registered image and average the central 50% of each band in the linear green channel. Interpolate thickness against log brightness between printed references. A stationary nozzle cannot provide a spatial time series of discharge.

Let $t(Q)$ be the unique downward crossing of a flow level during the coast. With zero feed, the difference in stored volume between two levels is

$$
B(Q)-B(Q_r)=\int_{t(Q)}^{t(Q_r)}q(t)\,dt.
$$

Fit this signed volume against $\ln(Q/Q_r)$ with a free intercept. The slope is α. For [the example trace](../examples/discharge.csv), `time_ms` is elapsed time in milliseconds and `flow_mm3_s` is estimated output flow. The fit uses 208 logarithmically spaced levels between 2.5 and 18 mm³/s with a 4 mm³/s reference. It gives α = 0.461974 mm³ and an RMS residual of 0.007010 mm³. Choose a range with a nearly straight log plot for your own material. All levels in this example come from a single trace.

![Estimated discharge and log fit of the relative volume](discharge.png)

## Search for print settings

1. Keep the material, temperature, cooling, motion and layer geometry fixed. Pick an objective before tuning. Print a stock PA control at the beginning and end of the series.
2. Hold the threshold and smoothing window fixed. Sweep α in both directions around the best tower band or the estimate from the discharge trace. Use a coarse grid first and refine around a repeatable minimum.
3. For each pass, measure wall thickness against local printed references. For new bands use 2.4 mm of height and average the middle half. Fit a straight baseline through the median thicknesses at −40 to −30 mm and +30 to +40 mm relative to the stop. Subtract the baseline and convert the residuals to µm.
4. Combine the two passes for each setting. Over ±10 mm, integrate the squared error with the trapezoidal rule and divide by 20 mm. Take the square root of the mean of both passes' mean squares. Also compare the largest absolute deviation in either pass. Check the peak within ±1 mm and the trough from 0 to +3 mm separately.
5. In [stops.csv](../examples/stops.csv) the first five columns are α, `Q_MIN`, `SMOOTH_TIME`, sweep direction (`up` or `down`) and a clipping flag. The remaining column names are X coordinates in mm, with deviations in µm as values. For out-of-scale thickness, substitute the nearest calibration limit to bound the absolute error from below and mark that profile `clipped=1`. The tool reports an inconclusive result if such a bound could tie or beat a measured minimum. Of 64 example pairs, 43 were fully measurable.
6. Vary `Q_MIN` on slow segments, ramps and full stops. It sets $K_{\max}=\alpha/Q_0$ and cancels out of the relative volume fit above the threshold. Compare smoothing windows on short segments and retracts. Recheck combinations of the best settings with paired passes on the same toolpath. Use the same CSV format to rank all measured triples.
7. Validate on a new print with corners, seams, another flow rate and a stock PA control. Compare plateau thickness as well as local deviations. The example sweep alone cannot establish optimal threshold and smoothing values.

## Manual installation

### Build and copy

Open Bash on the Klipper host between print jobs. You need Python 3 and a GNU C11 compiler. Clone the repository or extract the archive from **Code → Download ZIP**. Change into the directory containing `LICENSE` and `nonlinear_pa`.

Set `K` to the `klippy` directory used by your printer. These commands build the library on the host and install the plugin in `klippy/extras/nonlinear_pa`.

~~~sh
K="$HOME/klipper/klippy"
P="$K/extras/nonlinear_pa"
python3 nonlinear_pa/build.py --klippy "$K" &&
  mkdir "$P" &&
  cp LICENSE nonlinear_pa/{__init__.py,build.py,nonlinear_pa.c,nonlinear_pa.so} "$P/"
~~~

If the plugin directory already exists, `mkdir` stops the copy. If the build reports `Check nonlinear_pa ABI`, check the path in `K` and the compatibility of the Klipper headers. Keep the checksum checks enabled.

### Configuration

Add one section to `printer.cfg`. The `smooth_time` entry is required. This example uses a 40 ms window.

~~~ini
[nonlinear_pa]
extruder: extruder
q_min: 1.0
smooth_time: 0.040
~~~

To use `NPA_ON` and `NPA_OFF`, copy [npa_macros.cfg](../examples/npa_macros.cfg) next to `printer.cfg` and add `[include npa_macros.cfg]`. Restart the Klipper service. For a systemd service named `klipper`, run `sudo systemctl restart klipper` on the host. In the printer console, run `SET_NONLINEAR_PA`. The reply `model=log enabled=0` confirms that the module loaded and stock PA is still active.

## Uninstalling

To uninstall, disable NPA and remove its G-code commands. Remove the `[nonlinear_pa]`, `[gcode_macro NPA_ON]` and `[gcode_macro NPA_OFF]` sections and any NPA macro includes from `printer.cfg`. Restart Klipper and remove the plugin directory from `extras`.

## Development

With NumPy and SciPy installed, run `KLIPPER_DIR="$HOME/klipper" python3 -m unittest discover -s tests -v`. Tests compile temporary libraries using a local Klipper checkout and never connect to a printer.
