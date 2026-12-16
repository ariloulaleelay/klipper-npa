# NPA · Nonlinear Pressure Advance for Klipper

[Русский](../README.md) · [Plugin](../nonlinear_pa) · [Offline calibration](../calibrate.py) · [Tests](../tests)

NPA varies the pressure advance coefficient with volumetric flow. It aims to keep a line even as the nozzle slows down, stops and starts moving again. The plugin computes a filament position offset and smooths the corrected position once. Klipper's original extruder kinematics are restored when NPA is disabled.

**Experimental.** The plugin uses private Klipper structures. It does not impose speed or acceleration limits on the compensated extruder motion. Check the drive requirements of your toolpath before printing. The measurements below come from experiments with PLA Matte at 180 °C.

**You can tune `ALPHA` with a standard pressure advance [calibration tower](#calibration-tower).** Keep `Q_MIN` and `SMOOTH_TIME` fixed, vary `ALPHA` with height and inspect the corners. No photos or discharge measurements are required.

## Try the calibration without a printer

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

## Install on the Klipper host

The reference Klipper revision is [6349d4f](https://github.com/Klipper3d/klipper/tree/6349d4fb082a2ce36f0ff67d4e378cd9901f11c7). Use Python 3 and a GNU C11 compiler. For a first installation, run the following in Bash between print jobs. Adjust `K` to point to the Klippy tree actually used by the printer.

Use **Code → Download ZIP** on GitHub and extract the archive, or clone the repository. Open the directory containing `LICENSE` and `nonlinear_pa`.

~~~sh
K="$HOME/klipper/klippy"
P="$K/extras/nonlinear_pa"
python3 nonlinear_pa/build.py --klippy "$K" --output nonlinear_pa/nonlinear_pa.so &&
  mkdir "$P" &&
  cp LICENSE nonlinear_pa/{__init__.py,build.py,nonlinear_pa.c,nonlinear_pa.so} "$P/"
~~~

If the target exists, `mkdir` stops the copy. Back up the existing plugin outside `extras` before upgrading. Rebuild on the host after updates and replace the files together. The build and connection checks verify header hashes. If they fail, check compatibility before proceeding. Bypassing the checks can put the step generation thread at risk.

Add a section to `printer.cfg` and restart Klipper. The `smooth_time` entry is required. The example below sets a 40 ms window.

~~~ini
[nonlinear_pa]
extruder: extruder
q_min: 1.0
smooth_time: 0.040
~~~

Run `SET_NONLINEAR_PA` to check for `model=log enabled=0`. To enable NPA or change parameters, finish queued moves, disable NPA and then enable it with the desired settings.

~~~gcode
M400
SET_NONLINEAR_PA ENABLE=0
SET_NONLINEAR_PA ENABLE=1 ALPHA=0.462 Q_MIN=1 SMOOTH_TIME=0.040
SET_NONLINEAR_PA
~~~

`ALPHA` is required and positive in mm³. `Q_MIN` is positive in mm³/s and defaults to the configured value or 1. `SMOOTH_TIME` is the full window width in seconds, greater than zero and at most 0.2. Omitting it uses the configured value. To return to the current stock PA settings at the end of the job, run

~~~gcode
M400
SET_NONLINEAR_PA ENABLE=0
~~~

To uninstall, disable NPA, remove its commands and configuration, restart Klipper and remove the plugin directory from `extras`.

## Calibration tower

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

## Development

With NumPy and SciPy installed, run `KLIPPER_DIR="$HOME/klipper" python3 -m unittest discover -s tests -v`. Tests compile temporary libraries using a local Klipper checkout and never connect to a printer.
