# NPA model and measurement methods

[Installation](../README.md#quickstart) · [Calibration tower](../README.md#calibration-tower)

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

The native callback adds $B/A$ to the nominal filament position on PA-eligible printing moves. Travel, retraction and priming retain their nominal positions before smoothing. A single triangular kernel $(h-|u|)/h^2$ over $|u|\le h$ smooths the entire position signal. The half-width $h$ is half of `SMOOTH_TIME`.

For α = 0.462 mm³ and $Q_0=1$ mm³/s at 16 mm³/s, the local coefficient is 0.028875 s and the volume offset is 1.743 mm³. This is 0.725 mm of 1.75 mm filament before smoothing.

When you change a positive `ALPHA` to another positive value, the status immediately shows the new setting. Each move uses the coefficient scheduled for its start time. If the smoothing window spans a change, the plugin integrates both sides with their respective coefficients. At constant flow, a 40 ms window spreads the transition over 20 ms on each side of the boundary.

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
2. Sweep α in both directions around the best tower band or the estimate from the discharge trace. Use a coarse grid first and refine around a repeatable minimum.
3. For each pass, measure wall thickness against local printed references. For new bands use 2.4 mm of height and average the middle half. Fit a straight baseline through the median thicknesses at −40 to −30 mm and +30 to +40 mm relative to the stop. Subtract the baseline and convert the residuals to µm.
4. Combine the two passes for each setting. Over ±10 mm, integrate the squared error with the trapezoidal rule and divide by 20 mm. Take the square root of the mean of both passes' mean squares. Also compare the largest absolute deviation in either pass. Check the peak within ±1 mm and the trough from 0 to +3 mm separately.
5. In [stops.csv](../examples/stops.csv) the first five columns are α, `Q_MIN`, `SMOOTH_TIME`, sweep direction (`up` or `down`) and a clipping flag. The remaining column names are X coordinates in mm, with deviations in µm as values. For out-of-scale thickness, substitute the nearest calibration limit to bound the absolute error from below and mark that profile `clipped=1`. The tool reports an inconclusive result if such a bound could tie or beat a measured minimum. Of 64 example pairs, 43 were fully measurable.
6. Vary `Q_MIN` on slow segments, ramps and full stops. It sets $K_{\max}=\alpha/Q_0$ and cancels out of the relative volume fit above the threshold. Compare smoothing windows on short segments and retracts. Recheck combinations of the best settings with paired passes on the same toolpath. Use the same CSV format to rank all measured triples.
7. Validate on a new print with corners, seams, another flow rate and a stock PA control. Compare plateau thickness as well as local deviations. The example sweep alone cannot establish optimal threshold and smoothing values.

## Reproduce the calculations

From the repository root, run these commands with Python 3.10 or later. They only use the standard library.

~~~sh
python3 calibrate.py fit examples/discharge.csv
python3 calibrate.py rank examples/stops.csv
~~~

The [example profiles](../examples/stops.csv) come from a 7 ms stop at 16 mm³/s. The plot compares the RMS error and the largest absolute error for each coefficient.

![Wall thickness errors for paired stop profiles](stops.png)
