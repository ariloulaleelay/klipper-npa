# NPA · Nonlinear Pressure Advance for Klipper

[Русский](docs/README.RU.md) · [Quickstart](#quickstart) · [Controls](#controls) · [Calibration](#calibration-tower) · [Experiment](docs/experiment.en.md)

NPA adjusts pressure advance based on volumetric flow. It feeds extra filament during acceleration and pulls it back during deceleration. The plugin does not limit extruder speed or acceleration after compensation.

## Quickstart

**On the Klipper host**

~~~sh
git clone https://github.com/ariloulaleelay/klipper-npa.git
cd klipper-npa
python3 install.py
~~~

The installer builds the plugin for `~/klipper` and configures `~/printer_data/config/printer.cfg`. It backs up the file before editing it. For other paths, see [manual installation](#manual-installation).

When you see `NPA installed`, restart Klipper.

~~~sh
sudo systemctl restart klipper
~~~

Run `SET_NONLINEAR_PA` in the printer console. The reply `model=log enabled=0` means the plugin loaded and stock PA is active.

## Controls

To enable NPA, add this command to your start G-code with [your calibrated `ALPHA`](#calibration-tower).

~~~gcode
SET_NONLINEAR_PA ALPHA=0.50
~~~

| Parameter | Description | Default |
|---|---|---|
| `ALPHA` | Compensation coefficient in mm³. `ALPHA=0` restores stock PA. | `0` at startup |
| `Q_MIN` | Flow threshold below which the PA coefficient stays constant. | `1` mm³/s unless `q_min` is set |
| `SMOOTH_TIME` | Smoothing window width, 0 < T ≤ 0.2 s. | Configured `smooth_time`. The installer sets `0.040` s |

## Calibration tower

### Single-wall tower with a rear gap

`NPA_CALIBRATE` prints a stadium with a gap at the back. The front straight shows the bulge at a stop and thinning under acceleration. The rear gap reveals stringing and the quality of the line ends and restarts. Only `ALPHA` varies between working layers.

Use `PREVIEW=1` to check dimensions, flow, timing and the heights for both ends of the `ALPHA` range without writing a file, moving or heating. This example uses PLA Matte on a Trident with 0.07 mm layers.

~~~gcode
NPA_CALIBRATE TOWER_HEIGHT=50 HEIGHT=0.07 FIRST_LAYER_HEIGHT=0.20 WIDTH=0.50 SPEED=90 ACCEL=5000 ALPHA_MIN=0.50 ALPHA_MAX=0.90 Q_MIN=0.7 GAP=10 RETRACT=0.6 RETRACT_SPEED=60 TRAVEL_SPEED=500 TRAVEL_ACCEL=8000 EXTRUDER=180 BED=40 FAN=100 PREVIEW=1
~~~

Choose temperatures, flow and cooling for your material and hotend. With the printer idle and the bed clear, remove `PREVIEW=1`. The command creates a new file on Klipper's virtual SD card and **starts the print immediately**. It needs `[virtual_sdcard]`, a `PRINT_START` macro that homes XYZ, heats and primes using `EXTRUDER` and `BED` in °C, and a `PRINT_END` macro that parks and turns off the heaters. The job checks temperature targets, extrusion readiness, travel bounds and motion limits after startup. Standard SD pause and cancellation work during the print.

| Parameter | Meaning | Default |
|---|---|---|
| `TOWER_HEIGHT` | Height in mm including the base, rounded up to whole working layers | 50 |
| `HEIGHT`, `FIRST_LAYER_HEIGHT`, `WIDTH` | Working layer height, first-layer height and line width in mm | Required, 0.20, 0.50 |
| `SPEED`, `ACCEL` | Wall speed in mm/s and acceleration in mm/s² | Speed required, acceleration 5000 |
| `ALPHA_MIN`, `ALPHA_MAX` | Values in mm³ on the first and last working layers. The increase is linear by layer number. | Both endpoints required |
| `Q_MIN` | Fixed flow threshold in mm³/s. The NPA smoothing window stays fixed. | Current NPA settings |
| `SETTLE_TIME` | Minimum time at speed in seconds between acceleration and braking on each half of the path | 0.25 |
| `GAP` | Distance in mm between nozzle center positions across the gap, greater than `WIDTH` | 10 |
| `RETRACT`, `RETRACT_SPEED` | Filament length in mm and requested speed in mm/s, equal for retraction and recovery | 0.6 and 60 |
| `TRAVEL_SPEED`, `TRAVEL_ACCEL` | Requested speed in mm/s and acceleration in mm/s² across the gap | 500 and 8000 |
| `EXTRUDER`, `BED` | Hotend and bed temperatures in °C | Both required for printing |
| `FAN` | Part cooling from layer 2, 0–100%. When specified, the plugin turns cooling off on the first layer and at the end of the print. Requires `M106`. | Omit to keep the cooling set by `PRINT_START` |

Default speeds and accelerations are capped at the printer's current limits. Explicit values above those limits produce an error. The nozzle may travel below `TRAVEL_SPEED` throughout a short gap.

The arc radius starts at 15 mm and the straight length at 60 mm. The plugin increases them as needed for arc speed and settling time. In the example the centerline spans 90 × 30 mm. Seven open tracks form an inner brim on the first layer. The wall has 712 flat layers at 0.07 mm, ending at Z = 50.04 mm. Request at least `FIRST_LAYER_HEIGHT + 2 × HEIGHT`.

At the front the nozzle moves left to right, brakes to a full stop at the midpoint, waits 7 ms and accelerates. At the right lip of the rear gap the extruder retracts. The nozzle travels left across the gap without extruding and rises by one layer. At the left lip the plugin sets the new `ALPHA` and returns the same length of filament. `RETRACT=0` skips both filament moves while keeping the stops at the gap and NPA compensation. Keep the extrusion multiplier at 100%. The job restores the PA, NPA, acceleration and G-code settings from just after startup before calling `PRINT_END`.

Measure the height from the base where the front bulge and thinning immediately to its right are smallest. Compare with stringing and gaps at the restart at that height. The preview and file header give the center heights `Z0` and `Z1` of the first and last working layers.

```text
ALPHA = ALPHA_MIN + (ALPHA_MAX - ALPHA_MIN) × (Z - Z0) / (Z1 - Z0)
```

In the example, `Z0 = 0.235` mm and `Z1 = 50.005` mm, so a height of 25.12 mm gives approximately `ALPHA=0.70`. Apply your choice with the same `Q_MIN` and smoothing window.


### Sliced corner tower

To tune `ALPHA`, use the [tower from the Klipper guide](https://www.klipper3d.org/Pressure_Advance.html). Insert one of these commands before the first layer.

**Direct drive** · 0–0.60 mm³

~~~gcode
TUNING_TOWER COMMAND=SET_NONLINEAR_PA PARAMETER=ALPHA START=0 FACTOR=0.012
~~~

**Long Bowden** · tentative range of 0–1.50 mm³

~~~gcode
TUNING_TOWER COMMAND=SET_NONLINEAR_PA PARAMETER=ALPHA START=0 FACTOR=0.030
~~~

Use calipers to measure the height from the base of the tower to the point where the corners look best. Multiply the height in millimeters by `FACTOR`.

For example, at 25 mm on a direct drive printer, `ALPHA = 25 × 0.012 = 0.30`.

Run `RESTART` in the printer console. Replace `TUNING_TOWER` in your start G-code with the [command for your chosen `ALPHA`](#controls).

## Manual installation

### Build and copy

You need Python 3 and a GNU C11 compiler. Clone the repository or extract the archive from **Code → Download ZIP**. Change into the directory containing `LICENSE` and `nonlinear_pa`.

Set `K` to the `klippy` directory used by your printer. These commands build the library on the host and install the plugin in `klippy/extras/nonlinear_pa`.

~~~sh
K="$HOME/klipper/klippy"
P="$K/extras/nonlinear_pa"
python3 nonlinear_pa/build.py --klippy "$K" &&
  mkdir "$P" &&
  cp LICENSE nonlinear_pa/{__init__.py,build.py,calibration.py,nonlinear_pa.c,nonlinear_pa.so} "$P/"
~~~

If the plugin directory already exists, `mkdir` stops the copy. If the build reports `Check nonlinear_pa ABI`, check the path in `K` and the compatibility of the Klipper headers.

### Configuration

Add one section to `printer.cfg`. The `smooth_time` entry is required. This example uses a 40 ms window.

~~~ini
[nonlinear_pa]
extruder: extruder
q_min: 1.0
smooth_time: 0.040
~~~

Restart the Klipper service and run `SET_NONLINEAR_PA` in the printer console to check the status.

## Uninstalling

Remove NPA commands from your G-code. Remove the `[nonlinear_pa]` section and any NPA macros and includes from `printer.cfg`. Restart Klipper and remove the `klippy/extras/nonlinear_pa` directory.

## Development

With NumPy and SciPy installed, run `KLIPPER_DIR="$HOME/klipper" python3 -m unittest discover -s tests -v`. Tests compile temporary libraries using a local Klipper checkout and never connect to a printer.
