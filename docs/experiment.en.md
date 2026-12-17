# From free discharge of PLA to nonlinear pressure advance

[Русский](experiment.md) · [NPA for Klipper](../README.md)

We wanted to tune pressure advance (PA) more precisely so that a printed line would keep its width as the toolhead slowed down before a corner and accelerated out of it. Our first idea was a lookup table. For each flow rate, we would record a volume correction in mm³. The difference between two entries would tell us how much extra material to feed or retract when switching between those rates.

## From pressure to a volume balance

The volumetric flow rate $Q$ through the nozzle depends on the pressure difference $P$ between the hotend chamber and the surrounding air. We control the volumetric feed rate $U$ at the extruder. We did not know how far or how quickly the pressure would change in response to a change in feed rate.

We chose the volume of plastic stored in the chamber, $B$, as a proxy for pressure. We assumed that, all else being equal, pressure and flow rate both increase with stored volume. If the extruder delivers the commanded volume to the chamber, the volume balance gives

$$
\frac{dB}{dt}=U-Q.
$$

Stored volume increases when $U>Q$ and decreases when $U<Q$. Stopping the feed without retracting ($U=0$) gives us a convenient way to measure the difference between two table entries. As the flow rate falls from 16 to 8 mm³/s, for example, the nozzle releases exactly the volume $B(16)-B(8)$ that we need for PA. We just need to measure flow over time.

## Measuring flow from a photograph

We printed a vertical wall one extrusion line thick. After the feed stopped, the toolhead kept moving, depositing the plastic that continued to flow out of the nozzle. For each point along the line, we used Klipper’s motion trajectory to determine the elapsed time since feed cutoff and the toolhead speed $v(t)$.

In a backlit photograph, thicker parts of the wall appear darker. We used the transmitted light intensity to estimate the equivalent wall thickness $w(x)$. Multiplying by the layer height $h$ gives the cross-sectional area of the deposited line. If the melt stays where the nozzle deposits it, the flow rate is this area times the toolhead speed.

$$
Q(t)=h\,w\left(x(t)\right)\,v(t).
$$

## Experimental setup

We printed white Bambu Lab PLA Matte on a Voron Trident 300. The Archetype Breakneck toolhead carried a Sherpa Micro extruder, a Goliath hotend and a 0.4 mm brass nozzle. We set the nozzle to 180 °C, the bed to 40 °C and the layer height to 0.20 mm. The part cooling fan ran at 100% from the second layer onward. We disabled pressure advance for both free discharge experiments (V58 and V59).

## Free discharge experiment

We printed four bands of 25 layers each on wall V58. From bottom to top, the initial feed rates $U_0$ were 20, 15, 10 and 5 mm³/s, with corresponding toolhead speeds of 200, 150, 100 and 50 mm/s. All four bands had a nominal thickness of 0.50 mm before cutoff.

After more than 60 mm of steady printing, we reduced the feed rate to zero over 6 ms without retracting. We set $t=0$ at the instant the feed stopped, at $x=150$ mm. The toolhead continued to the right. We resumed feeding after 1.70 s. Klipper’s log confirmed that the extruder took no steps during this interval on any of the 100 passes.

### Why slow the toolhead down?

If the toolhead stops with the feed, all the remaining discharge collects in one place. If the toolhead maintains its initial speed as the flow decays, the line becomes too thin to measure and may break.

For example, at a flow rate of 0.4 mm³/s and a speed of 200 mm/s, the calculated wall thickness is only 0.01 mm. The thinnest calibration band on the wall is 0.24 mm. Slowing the toolhead to 4 mm/s at the same flow rate gives a thickness of 0.50 mm. The high initial speed helps resolve changes in the first few milliseconds. Slowing down later helps keep the line continuous.

### Choosing the speed profile

We had to program the motion before we knew the shape of the decay curve. In an earlier experiment (V51), we had measured transitions between nonzero feed rates. We used those data to estimate how quickly flow might decay after cutoff. To keep the thickness within the calibration range, we divided the predicted flow rate $Q_g$ by the target cross-sectional area $h\,w_g$ to obtain a guide for the toolhead speed.

$$
Q_g(t)=\frac{U_0}{1+U_0\tau/C}, \qquad v_g(t)=\frac{Q_g(t)}{h\,w_g(t)}.
$$

Here $C=0.76$ mm³ is a rounded estimate from V51. We held $\tau=0$ for the first 4 ms after cutoff, then counted $\tau$ in seconds from the end of that interval. Over the next 40 ms, we increased the target thickness $w_g$ linearly from 0.50 to 0.60 mm and then held it constant. We set the minimum speed to 4 mm/s and the maximum deceleration to 10,000 mm/s².

We used $Q_g$ only to plan the motion. To calculate flow from the photograph, we used the measured wall thickness and the speed from Klipper’s trajectory.

### Photography and image processing

In a dark room, we placed the wall against a uniformly lit monitor and photographed it in transmitted light. We used two printed barcodes to rectify the image. At each $x$, we averaged the linear green channel over the central 50% of the height of each band, including the calibration bands.

We smoothed the profiles along $x$ with a Gaussian filter of $\sigma=0.20$ mm. For each of the three reference thicknesses (0.24, 0.50 and 0.72 mm), we interpolated intensity vertically between the lower and upper sets of calibration bands. Between adjacent reference levels, we interpolated thickness linearly in the logarithm of intensity. We excluded gaps in the line and values outside the calibration range.

### Converting position in the photograph to time

The barcodes gave us the position $x$ in millimeters. As the toolhead slows down, each successive millimeter takes longer to cover. We therefore built a separate motion table for each band. At 1 ms intervals, we calculated position $x(t)$ and speed $v(t)$, accounting for acceleration and Klipper’s X-axis input shaping (EI, 147 Hz). We checked the trajectory against Klipper’s motion queue. We had no independent toolhead position sensor.

The toolhead moved to the right throughout the measurement, so each position corresponded to a single instant. For any one point in the photograph, we could find that instant by linear interpolation between adjacent rows of the motion table. To reconstruct the entire curve, we worked in the other direction. For each $t$, we looked up position and speed, interpolated $w(x(t))$ between neighboring samples in the image and calculated $Q(t)$.

![Toolhead speed after feed cutoff and elapsed time at each position for the four V58 bands](experiment/trajectory.en.png)

*Figure 1. Calculated trajectories for V58. Color identifies the initial feed rate. Both axes on the left are logarithmic. On the right, the dashed line marks a position 10 mm past cutoff.*

For example, the calculated time to reach $x=160$ mm was 117 ms at an initial feed rate of 20 mm³/s and 550 ms at 5 mm³/s. In the first case, the toolhead speed was 41.94 mm/s and the measured thickness was 0.399 mm. This gives $Q\approx 0.20\cdot 0.399\cdot 41.94\approx 3.35$ mm³/s.

Slowing down reduces the time resolution. Although the calculation uses a 1 ms time step, at 4 mm/s one pixel in the V58 photograph spans about 33 ms and the smoothing width $\sigma=0.20$ mm corresponds to 50 ms.

## Results from V58 and V59

### Flow decay

With an initial feed rate of 20 mm³/s, nozzle flow dropped from 18.1 to 3.73 mm³/s in the first 100 ms. The estimate used to plan the motion had predicted 5.67 mm³/s at that point. After 1.50 s the nozzle was still discharging 0.32 mm³/s. The total volume released over that interval was 2.42 mm³.

![Backlit V58 wall and four flow curves covering the first 200 ms and the following 1.30 s](experiment/discharge.en.png)

*Figure 2. Wall V58 and nozzle flow after cutoff. The feed rate is zero between the dashed line and the orange marks. The first gaps appear near the point where feeding resumes.*

### Toolhead warm-up

On V58, we reduced the initial feed rate with each successive band. To see how discharge changed over time under the same command, we printed a second wall (V59). Over nine minutes we repeated the same cutoff 127 times, starting at 20 mm³/s and 200 mm/s.

![Wall V59, changes in three toolhead temperature readings and changes in the volume discharged early and late in each pass](experiment/warmup.en.png)

*Figure 3. Wall V59. Changes are relative to the first of 116 overlapping windows, each 2.4 mm high. We averaged the six central layers of each window. The box marks the region used to estimate α.*

From the first window to the last, the Cartographer sensor on the toolhead warmed from 47.3 to 50.3 °C. The mean heater block temperature in each window stayed between 179.9 and 180.4 °C. The volume discharged in the first 0.40 s after cutoff fell from 1.60 to 1.40 mm³. The volume discharged between 1.00 and 1.50 s rose from 0.18 to 0.33 mm³.

We did not measure melt temperature. Wall height and deposition conditions also changed as the toolhead warmed up, so we cannot isolate the effect of temperature.

### A logarithmic model of stored volume

We used the last passes of V59 as an approximation of the warmed-up state. We averaged the central half of a 5 mm band centered at $Z=32.1$ mm.

Let $t(Q)$ be the time when the falling flow rate reaches $Q$. We chose $Q_r=4$ mm³/s as the reference rate. With the feed off, the difference in stored volume equals the area under the flow curve between the corresponding times.

$$
\Delta B(Q)=B(Q)-B(Q_r)=\int_{t(Q)}^{t(Q_r)} Q(t)\,dt.
$$

The [V59 flow profile](experiment/v59-discharge.csv) contains one sample per millisecond. We found each crossing time by linear interpolation between adjacent samples. We integrated by the trapezoidal rule, including the partial intervals at both ends.

The flow rate fell from 18 to 2.5 mm³/s in 168 ms. Over this interval, stored volume was nearly linear in the logarithm of the flow rate. To test the model $B=\alpha\ln Q$, we expressed flow relative to $Q_r$ and allowed a free intercept $\beta$.

$$
\Delta B(Q)\simeq\beta+\alpha\ln\!\left(\frac{Q}{Q_r}\right).
$$

For a single decay curve, we defined 401 flow levels from 0.4 to 18 mm³/s, evenly spaced in $\ln Q$. We kept the 208 levels at or above 2.5 mm³/s for the fit. A least-squares fit gave **α = 0.462 mm³** and β = −0.0065 mm³, with a root mean square error of 0.007 mm³. Across ten ways of processing the same photograph, α ranged from 0.449 to 0.490 mm³.

![Stored volume as a function of flow rate and the volume released over five successive halvings of the flow rate](experiment/logarithm.en.png)

*Figure 4. Upper band of V59. The dashed lines show the logarithmic fit and the volume it predicts for each halving of the flow rate, $\alpha\ln 2\approx 0.320$ mm³.*

The nozzle released 0.334 mm³ as flow fell from 16 to 8 mm³/s and 0.307 mm³ as it fell from 8 to 4 mm³/s. Both values are close to the predicted 0.320 mm³. The drop from 2 to 1 mm³/s released 0.711 mm³.

## Deriving pressure advance from stored volume

To keep the wall thickness at $w_\ast$ while the toolhead changes speed, we need a flow rate of $Q_\ast(t)=h\,w_\ast\,v(t)$. Suppose the relationship $B(Q)$ measured during free discharge also holds during acceleration and deceleration. Substituting the target flow rate $Q_\ast$ and the corresponding stored volume $B(Q_\ast)$ into the volume balance gives the required extruder feed rate.

$$
U=Q_\ast+\frac{dB(Q_\ast)}{dt}=Q_\ast+K(Q_\ast)\frac{dQ_\ast}{dt}, \qquad K(Q)=\frac{dB}{dQ}.
$$

The first term supplies the material for the line itself. The second term is the PA correction. During acceleration the extruder feeds extra material to build up the stored volume. During deceleration some of the stored material flows into the line, so the extruder can feed less. At constant flow the feed rate correction is zero.

The PA coefficient is the slope of the stored volume curve $B(Q)$, measured in seconds. Stock PA uses a constant $K$, giving $B(Q)=KQ$. The logarithmic model gives $K(Q)=\alpha/Q$. Neither the intercept $\beta$ nor the choice of reference rate $Q_r$ affects the derivative.

Consider two acceleration ramps. At $K=0.080$ s, stock PA adds 0.320 mm³ when flow rises from 4 to 8 mm³/s and 0.640 mm³ when it rises from 8 to 16 mm³/s. Both ramps double the flow rate, so the logarithmic model calls for the same extra volume in each case, $\alpha\ln 2\approx 0.320$ mm³.

As the toolhead approaches a stop, $\alpha/Q$ grows without bound. We therefore hold the slope constant below a threshold $Q_{\min}$. This gives the following expression for **nonlinear pressure advance (NPA)** before smoothing.

$$
K_{\mathrm{NPA}}(Q)=\frac{\alpha}{\max(Q,Q_{\min})}, \qquad U_{\mathrm{NPA}}=Q_\ast+\frac{\alpha}{\max(Q_\ast,Q_{\min})}\frac{dQ_\ast}{dt}.
$$

The Klipper plugin applies the correction directly to the filament position $E$. We integrate the slope starting at zero flow and divide the resulting volume by the filament cross-sectional area $A$.

$$
B(Q)=\int_0^Q K_{\mathrm{NPA}}(q)\,dq, \qquad E_{\mathrm{NPA}}=E+\frac{B(Q_\ast)}{A}.
$$

Above the threshold, $B(Q)=\alpha[1+\ln(Q/Q_{\min})]$. Below it, stored volume falls linearly to zero at a stop. Over the V59 fit range (2.5–18 mm³/s), any threshold below 2.5 mm³/s gives the same difference $B(Q)-B(Q_r)$. We therefore cannot determine $Q_{\min}$ from this part of the curve. We chose $Q_{\min}=1$ mm³/s for the print test.

## Stopping and accelerating again (V64)

On V64 we tested how well the wall retained its thickness when the toolhead came to a full stop. On each pass the toolhead moved to the right at 175 mm/s, slowed to a stop at $X=150$ mm and accelerated in the same direction after a programmed 7 ms dwell. At 3,600 mm/s², deceleration and acceleration each took 48.6 ms. The target flow rate $Q_\ast$ fell from 16 to 0 and returned to 16 mm³/s.

We printed three bands, each 10 mm high (50 layers), with the same trajectory and nominal feed profile. We disabled PA for the bottom band, used stock PA with $K=0.080$ s for the middle band and used NPA alone with $\alpha=0.462$ mm³ from V59 for the top band. Both PA modes used a 40 ms triangular smoothing window. The printer ran an earlier version of the plugin with the same logarithmic law. We verified all 150 stops against the Klipper log.

During the dwell, plastic can accumulate at a single point, so the photograph cannot resolve instantaneous flow there. We compared the thickness of the finished wall. We averaged intensity over the central 5 mm of each band, smoothed it along the print direction with $\sigma=0.12$ mm and converted it to thickness using the 0.24 and 0.72 mm references.

The stop is at zero on the plots. Away from the stop, the three bands differed slightly in thickness. For each band, we found the median thickness in two intervals, −40 to −30 mm and +30 to +40 mm. We placed these values at the interval midpoints (−35 and +35 mm) and drew a straight line through them to define the baseline. Positive deviations indicate a bulge and negative deviations indicate thinning.

To calculate the root mean square (RMS) deviation over ±10 mm, we integrated the squared deviation using the trapezoidal rule with a 0.1 mm step, divided by the interval length (20 mm) and took the square root.

![Backlit V64 wall and thickness profiles with PA off, stock PA and nonlinear PA](experiment/v64.en.png)

*Figure 5. Rectified section of the [V64 photograph](experiment/v64-photo.png) in the green channel. The box marks the region plotted on the left. The plot on the right shows the area within 3 mm of the stop. The curve colors match the labels on the photograph.*

*Table 1. Wall thickness deviations from the baseline, in µm.*

| Mode | Peak within ±1 mm | Minimum in the first 3 mm after the stop | RMS deviation over ±10 mm |
|---|---:|---:|---:|
| PA off | ≥ +236 | −101 | ≥ 112.5 |
| Stock PA | +143 | −179 | 64.3 |
| Nonlinear PA | +146 | −46 | 27.3 |

With PA off, wall thickness exceeded the upper measurement limit of 0.72 mm over a distance of about 1.9 mm. The horizontal dashed lines mark this limit. We used 0.72 mm at those points, so the table gives lower bounds for the peak and RMS deviation in that band.

The clearest difference between the two PA modes appeared **immediately after the stop**. With stock PA, thickness dropped to 0.296 mm at 0.9 mm past the stop. With NPA, the minimum was 0.415 mm at 0.8 mm past the stop. The depth of the dip relative to the baseline fell by nearly a factor of four. Both modes left a central bulge. The 3 µm difference between their peaks changed sign when we varied image smoothing.

## Conclusions

1. On all four V58 bands, plastic continued to flow for at least 1.50 s after feed cutoff. Slowing the toolhead let us follow the decay down to 0.5 mm³/s on every band.
2. With the same commands throughout V59, the nozzle discharged less material early in the decay and more late in the decay as the print progressed. Heater block temperature alone was insufficient to assess repeatability.
3. On the upper band of V59, a logarithmic expression with **α = 0.462 mm³** could replace the lookup table for $B(Q)$ between 2.5 and 18 mm³/s. As flow fell from 2 to 1 mm³/s, the measured volume was more than twice the model prediction.
4. On V64, the RMS thickness deviation over ±10 mm was **58% lower** with nonlinear PA than with stock PA at $K=0.080$ s. Across 15 ways of estimating thickness from the same photograph, the reduction ranged from 51% to 61%. Each mode occupied a different height on the wall, so the contributions of warm-up and print height remain uncertain.

## Further experiments

- **Does toolhead speed affect the result?** Repeat the same feed cutoff with different deceleration profiles. Compare the volumes released as flow falls from 2 to 1 mm³/s, where the model error was particularly large.
- **How much does warm-up matter?** Repeat the experiment at the same height on several walls after different preheating times. Keep the feed rate before cutoff constant and compare the early and late parts of the decay.
- **Is stored volume the same on rising and falling flow?** Measure the extra volume $\int(U-Q)\,dt$ as flow rises from 8 to 16 mm³/s. If stored volume depends only on flow rate, the extra volume should match the volume released during the reverse transition.
- **Does the V64 result repeat?** Rotate the order of the three modes across several walls so that each mode occupies each height. Compare NPA with several stock $K$ settings using the same smoothing window.
- **How well does compensation work at corners and seams?** Compare stock and nonlinear PA at a 90° turn and when printing resumes after a travel move. Measure the bulge at the corner and the thinning after the restart.
