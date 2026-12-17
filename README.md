# NPA · Nonlinear Pressure Advance for Klipper

[Русский](docs/README.RU.md) · [Quickstart](#quickstart) · [Controls](#controls) · [Calibration](#calibration-tower) · [Model](docs/measurements.en.md#how-the-calculation-works) · [Experiment](docs/experiment.en.md)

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
  cp LICENSE nonlinear_pa/{__init__.py,build.py,nonlinear_pa.c,nonlinear_pa.so} "$P/"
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

[Measurement methods](docs/measurements.en.md)

With NumPy and SciPy installed, run `KLIPPER_DIR="$HOME/klipper" python3 -m unittest discover -s tests -v`. Tests compile temporary libraries using a local Klipper checkout and never connect to a printer.
