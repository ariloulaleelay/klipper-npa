# SPDX-License-Identifier: MIT
"""Plan a single-wall stadium with a rear seam. Distances in mm, times in seconds."""

from dataclasses import dataclass
import math
import os
from pathlib import Path
import tempfile
from typing import Optional

PAUSE_MS = 7
BRIM = 6  # additional open contours inside the first layer
CHORD_ERROR = 0.01


def bead_area(height, width):
    return height * (width - height) + math.pi * height**2 / 4


def arc_size(speed, accel, scv):
    """Minimum radius and segment count for both semicircles at full speed."""
    radius = math.ceil(max(15, 1.02 * speed**2 / accel))
    if scv <= 0:
        raise ValueError("A positive square_corner_velocity is needed for arcs")
    # Klipper's centripetal and junction-deviation limits for an inscribed
    # polygon are a*r*cos(pi/n) and (sqrt(2)-1)*SCV²*cos/(1-cos) in v².
    jd = (math.sqrt(2) - 1) * scv**2
    angle = min(
        math.acos(1 - CHORD_ERROR / radius),
        math.acos(speed**2 / (speed**2 + 0.98 * jd)),
    )
    if angle < math.pi / 4096:
        raise ValueError("Too many segments, check SPEED and square_corner_velocity")
    return radius, 4 * math.ceil(math.pi / (4 * angle))


def arc_length(radius, segments):
    """Length of one polygonal semicircle, using the full-circle segment count."""
    return segments * radius * math.sin(math.pi / segments)


def straight_length(speed, accel, cruise_ratio, settle, gap, radius, segments):
    # Each half goes from rest to rest. Keep both ramps on the straights,
    # even at the rear where the gap shortens the approach by GAP/2.
    ramps = speed**2 / accel
    half = max(ramps + speed * settle, ramps / (1 - cruise_ratio))
    straight = half - arc_length(radius, segments) + gap / 2
    return math.ceil(max(60, gap + 1.02 * ramps, straight + 1e-6))


@dataclass(frozen=True)
class Stadium:
    height: float
    first: float
    width: float
    speed: float
    accel: float
    alpha_min: float
    alpha_max: float
    q_min: float
    smooth: float
    target: float
    x: float
    y: float
    radius: float
    segments: int
    straight: float
    gap: float
    retract: float
    retract_speed: float
    travel_speed: float
    travel_accel: float
    filament_area: float
    fan: Optional[float] = None

    @property
    def layers(self):
        # Never change the working cross section to fit a fractional layer.
        return math.ceil((self.target - self.first) / self.height - 1e-9)

    @property
    def top(self):
        # Match the Z precision of the last gap crossing.
        return round(self.first + self.layers * self.height, 8)

    @property
    def pitch(self):
        return bead_area(self.first, self.width) / self.first

    @property
    def flow(self):
        return self.speed * bead_area(self.height, self.width)

    @property
    def plateau(self):
        half = self.straight - self.gap / 2 + arc_length(self.radius, self.segments)
        return half / self.speed - self.speed / self.accel

    def summary(self):
        ramp_ms = 1000 * self.speed / self.accel
        lines = [
            "NPA stadium %.2f x %.2f mm, XY=(%.3f, %.3f), straight=%g R=%g GAP=%g"
            % (
                self.straight + 2 * self.radius,
                2 * self.radius,
                self.x,
                self.y,
                self.straight,
                self.radius,
                self.gap,
            ),
            "TOWER_HEIGHT=%g, top Z=%.4f mm, %d working layers plus base"
            % (self.target, self.top, self.layers),
            "HEIGHT=%g FIRST_LAYER_HEIGHT=%g WIDTH=%g SPEED=%g ACCEL=%g"
            % (self.height, self.first, self.width, self.speed, self.accel),
            "Q=%.4f mm^3/s Q_MIN=%g SMOOTH_TIME=%g, %.3f s plateau per half"
            % (self.flow, self.q_min, self.smooth, self.plateau),
            "Front (+X): %.1f ms braking, %d ms stop, %.1f ms acceleration"
            % (ramp_ms, PAUSE_MS, ramp_ms),
            "Rear (-X): RETRACT=%g RETRACT_SPEED=%g TRAVEL_SPEED=%g TRAVEL_ACCEL=%g"
            % (self.retract, self.retract_speed, self.travel_speed, self.travel_accel),
            (
                "FAN omitted: check part cooling in PRINT_START"
                if self.fan is None
                else "Part cooling off on first layer, FAN=%g%% from layer 2" % self.fan
            ),
            "Linear ALPHA=%g at Z=%.4f mm to ALPHA=%g at Z=%.4f mm "
            "(layer centres, measured from base)"
            % (
                self.alpha_min,
                self.first + self.height / 2,
                self.alpha_max,
                self.top - self.height / 2,
            ),
        ]
        if self.flow <= self.q_min:
            lines.append("Q <= Q_MIN throughout: linear PA only")
        return "\n".join(lines)

    def contour(self, radius):
        """Open path from rear left to rear right, with an exact front midpoint."""
        left = [(self.x - self.gap / 2, self.y + radius)]
        for i in range(self.segments // 2 + 1):
            angle = math.tau * i / self.segments
            left.append(
                (
                    self.x - self.straight / 2 - radius * math.sin(angle),
                    self.y + radius * math.cos(angle),
                )
            )
        right = [(2 * self.x - x, y) for x, y in reversed(left)]
        return left + [(self.x, self.y - radius)] + right

    def moves(self, points, height, speed, *, stop=False):
        ratio = bead_area(height, self.width) / self.filament_area
        x, y = points[0]
        for i, (nx, ny) in enumerate(points[1:], 1):
            e = math.hypot(nx - x, ny - y) * ratio
            yield "G1 X%.7f Y%.7f E%.9f F%.6f" % (nx, ny, e, 60 * speed)
            if stop and i == len(points) // 2:
                yield "G4 P%d" % PAUSE_MS
            x, y = nx, ny

    def base(self):
        # Alternate direction and connect adjacent tracks on the same lip.
        # The outermost contour ends on the right, like every working layer.
        points = []
        for k in range(BRIM, -1, -1):
            track = self.contour(self.radius - k * self.pitch)
            points.extend(reversed(track) if k % 2 else track)
        x, y = points[0]
        yield "G1 X%.7f Y%.7f F%.6f" % (x, y, 60 * self.speed)
        yield "G1 Z%.8f F600" % self.first
        yield from self.moves(points, self.first, min(self.speed, 40.0))

    def wall(self):
        points = self.contour(self.radius)
        x, y = points[0]
        path = list(self.moves(points, self.height, self.speed, stop=True))
        for i in range(self.layers):
            z = self.first + (i + 1) * self.height
            alpha = self.alpha_min + (self.alpha_max - self.alpha_min) * (
                i / (self.layers - 1)
            )
            if i == self.layers - 1:
                alpha = self.alpha_max
            yield "SET_PRINT_STATS_INFO CURRENT_LAYER=%d" % (i + 2)
            if i == 0 and self.fan is not None:
                yield "M106 S%d" % round(self.fan * 255 / 100)
            # M204 changes just acceleration without logging all of Klipper's
            # velocity limits twice per layer.
            yield "M204 S%.6f" % self.travel_accel
            # E-only moves stop XY at both lips. With no retract, force the
            # same stops by flushing lookahead without adding a timed pause.
            if self.retract:
                yield "G1 E-%.9f F%.6f" % (self.retract, 60 * self.retract_speed)
            else:
                yield "G4 P0"
            yield "G1 X%.7f Y%.7f Z%.8f F%.6f" % (x, y, z, 60 * self.travel_speed)
            yield "SET_NONLINEAR_PA ALPHA=%s Q_MIN=%s SMOOTH_TIME=%s" % (
                alpha,
                self.q_min,
                self.smooth,
            )
            if self.retract:
                yield "G1 E%.9f F%.6f" % (self.retract, 60 * self.retract_speed)
            else:
                yield "G4 P0"
            yield "M204 S%.6f" % self.accel
            yield from path

    def job(self, nozzle, bed):
        """Plain SD moves keep pause/cancel and the printer's transforms working."""
        yield "; NPA calibration stadium"
        yield "; layer_height = %s" % self.height
        yield "; object_height = %.6f" % self.top
        for line in self.summary().splitlines():
            yield "; " + line
        temperatures = "EXTRUDER=%g BED=%g" % (nozzle, bed)
        yield "PRINT_START " + temperatures
        yield (
            "_NPA_CALIBRATION_BEGIN X=%s Y=%s R=%s TOP=%s WIDTH=%s FIRST=%s "
            "ACCEL=%s SPEED=%s SEGMENTS=%d AREA=%s STRAIGHT=%s GAP=%s "
            "TRAVEL_SPEED=%s TRAVEL_ACCEL=%s RETRACT=%s RETRACT_SPEED=%s %s"
            % (
                self.x,
                self.y,
                self.radius,
                self.top,
                self.width,
                self.first,
                self.accel,
                self.speed,
                self.segments,
                self.filament_area,
                self.straight,
                self.gap,
                self.travel_speed,
                self.travel_accel,
                self.retract,
                self.retract_speed,
                temperatures,
            )
        )
        yield "SET_PRINT_STATS_INFO TOTAL_LAYER=%d CURRENT_LAYER=1" % (1 + self.layers)
        if self.fan is not None:
            yield "M106 S0"
        yield "M204 S%.6f" % min(1200.0, self.accel)
        yield from self.base()
        yield from self.wall()
        yield "G4 P0"
        yield "G1 Z%.8f F600" % (self.top + 1)
        yield "M400"
        if self.fan is not None:
            yield "M106 S0"
        yield "_NPA_CALIBRATION_END"
        yield "PRINT_END"


class Calibration:
    def __init__(self, pa):
        self.pa = pa
        self.printer = pa.printer
        self.gcode = self.printer.lookup_object("gcode")
        self.restore = None
        self.gcode.register_command(
            "NPA_CALIBRATE",
            self.command,
            desc="Print an NPA stadium. EXTRUDER BED HEIGHT FIRST_LAYER_HEIGHT "
            "WIDTH SPEED ACCEL SETTLE_TIME ALPHA_MIN ALPHA_MAX Q_MIN GAP "
            "RETRACT RETRACT_SPEED TRAVEL_SPEED TRAVEL_ACCEL TOWER_HEIGHT=50 FAN=percent. "
            "PREVIEW=1 for dimensions only.",
        )
        self.gcode.register_command("_NPA_CALIBRATION_BEGIN", self.begin)
        # Existing cylinder files on virtual SD use a continuous helix ramp.
        self.gcode.register_command("_NPA_CALIBRATION_RAMP", self.ramp)
        self.gcode.register_command("_NPA_CALIBRATION_END", self.end)
        self.printer.register_event_handler("virtual_sdcard:reset_file", self.reset)

    def plan(self, gcmd, status):
        unknown = set(gcmd.get_command_parameters()) - {
            "HEIGHT",
            "FIRST_LAYER_HEIGHT",
            "WIDTH",
            "SPEED",
            "ALPHA_MIN",
            "ALPHA_MAX",
            "Q_MIN",
            "TOWER_HEIGHT",
            "ACCEL",
            "SETTLE_TIME",
            "GAP",
            "RETRACT",
            "RETRACT_SPEED",
            "TRAVEL_SPEED",
            "TRAVEL_ACCEL",
            "EXTRUDER",
            "BED",
            "FAN",
            "PREVIEW",
        }
        if unknown:
            raise gcmd.error(
                "Unsupported NPA_CALIBRATE parameter: " + sorted(unknown)[0]
            )

        def number(name, default=None):
            value = gcmd.get_float(name, default)
            if value is None or not math.isfinite(value):
                raise gcmd.error("Expected finite %s" % name)
            return value

        ext = self.pa.extruder
        h = number("HEIGHT")
        first = number("FIRST_LAYER_HEIGHT", 0.20)
        width = number("WIDTH", 0.50)
        speed = number("SPEED")
        accel = number("ACCEL", min(5000.0, status["max_accel"]))
        settle = number("SETTLE_TIME", 0.25)
        gap = number("GAP", 10.0)
        retract = number("RETRACT", 0.6)
        retract_speed = number("RETRACT_SPEED", min(60.0, ext.max_e_velocity))
        travel_speed = number("TRAVEL_SPEED", min(500.0, status["max_velocity"]))
        travel_accel = number("TRAVEL_ACCEL", min(8000.0, status["max_accel"]))
        low, high = number("ALPHA_MIN"), number("ALPHA_MAX")
        q = number("Q_MIN", self.pa.law.q_min)
        top = number("TOWER_HEIGHT", 50.0)
        fan = gcmd.get_float("FAN", None)
        if fan is not None and not 0 <= fan <= 100:
            raise gcmd.error("Expected 0 <= FAN <= 100 percent")
        if not (
            0.001 <= min(h, first) <= max(h, first) <= min(width, ext.nozzle_diameter)
        ):
            raise gcmd.error(
                "Layer heights must be >= 0.001 mm and fit WIDTH and the nozzle"
            )
        if (
            max(bead_area(h, width), bead_area(first, width))
            >= ext.max_extrude_ratio * ext.filament_area
        ):
            raise gcmd.error("Line exceeds max_extrude_cross_section")
        self.check_motion(
            gcmd,
            status,
            speed,
            accel,
            travel_speed,
            travel_accel,
            retract,
            retract_speed,
        )
        if settle <= 0 or gap <= width:
            raise gcmd.error("Expected positive SETTLE_TIME and GAP larger than WIDTH")
        if top + 1e-10 < first + 2 * h:
            raise gcmd.error(
                "TOWER_HEIGHT must be at least FIRST_LAYER_HEIGHT + 2 * HEIGHT"
            )
        if top > status["axis_maximum"][2]:
            raise gcmd.error("TOWER_HEIGHT exceeds Z travel")
        if not (
            0 <= low < high
            and q > 0
            and 0 < high / q < math.inf
            and (low == 0 or low / q > 0)
        ):
            raise gcmd.error("Expected 0 <= ALPHA_MIN < ALPHA_MAX and positive Q_MIN")
        try:
            r, n = arc_size(speed, accel, status["square_corner_velocity"])
            straight = straight_length(
                speed, accel, status["minimum_cruise_ratio"], settle, gap, r, n
            )
        except (ValueError, OverflowError, ZeroDivisionError) as exc:
            raise gcmd.error("Cannot size stadium: %s" % exc) from exc
        limits = list(zip(status["axis_minimum"], status["axis_maximum"]))
        x, y = [(a + b) / 2 for a, b in limits[:2]]
        c = Stadium(
            height=h,
            first=first,
            width=width,
            speed=speed,
            accel=accel,
            alpha_min=low,
            alpha_max=high,
            q_min=q,
            smooth=self.pa.smooth_time,
            target=top,
            x=x,
            y=y,
            radius=r,
            segments=n,
            straight=straight,
            gap=gap,
            retract=retract,
            retract_speed=retract_speed,
            travel_speed=travel_speed,
            travel_accel=travel_accel,
            filament_area=ext.filament_area,
            fan=fan,
        )
        if r <= (BRIM + 1) * c.pitch:
            raise gcmd.error("Brim does not fit inside the stadium")
        self.check_bounds(
            gcmd, status, (0, 0, 0), x, y, r + width / 2, straight, first, c.top
        )
        if (c.layers + BRIM + 1) * (n + 7) > 2_000_000:
            raise gcmd.error(
                "More than two million moves, reduce TOWER_HEIGHT or SPEED"
            )
        if not round(
            2 * r * math.sin(math.pi / n) * bead_area(h, width) / ext.filament_area, 9
        ):
            raise gcmd.error("Extrusion per segment is too small")
        return c

    def check_motion(
        self,
        gcmd,
        status,
        speed,
        accel,
        travel_speed,
        travel_accel,
        retract,
        retract_speed,
    ):
        # F and M204 S values are serialized as fixed-point G-code numbers.
        # Reject a command that would turn into a zero feed or acceleration.
        if not (
            0 < speed <= status["max_velocity"]
            and 0 < accel <= status["max_accel"]
            and round(60 * speed, 6)
            and round(accel, 6)
        ):
            raise gcmd.error("Check SPEED and ACCEL against printer limits")
        if not (
            0 < travel_speed <= status["max_velocity"]
            and 0 < travel_accel <= status["max_accel"]
            and round(60 * travel_speed, 6)
            and round(travel_accel, 6)
        ):
            raise gcmd.error(
                "Check TRAVEL_SPEED and TRAVEL_ACCEL against printer limits"
            )
        ext = self.pa.extruder
        if not (
            0 <= retract <= ext.max_e_dist
            and 0 < retract_speed <= ext.max_e_velocity
            and (
                not retract or (round(retract, 9) > 0 and round(60 * retract_speed, 6))
            )
        ):
            raise gcmd.error("Check RETRACT and RETRACT_SPEED against extruder limits")

    @staticmethod
    def check_bounds(gcmd, status, offset, x, y, r, straight, first, top):
        half_x = r + straight / 2
        for i, (start, end) in enumerate(
            ((x - half_x, x + half_x), (y - r, y + r), (first, top + 1))
        ):
            if (
                start + offset[i] < status["axis_minimum"][i]
                or end + offset[i] > status["axis_maximum"][i]
            ):
                raise gcmd.error("NPA calibration exceeds %s travel" % "XYZ"[i])

    def command(self, gcmd):
        reactor = self.printer.get_reactor()
        now = reactor.monotonic()
        status = self.pa.toolhead.get_status(now)
        c = self.plan(gcmd, status)
        preview = gcmd.get_int("PREVIEW", 0, minval=0, maxval=1)
        nozzle = gcmd.get_float("EXTRUDER", None)
        bed = gcmd.get_float("BED", None)
        if not preview or nozzle is not None or bed is not None:
            heater = self.pa.extruder.get_heater()
            plate = self.printer.lookup_object("heater_bed", None)
            if nozzle is None or not (
                0 < nozzle <= heater.max_temp and nozzle >= heater.min_extrude_temp
            ):
                raise gcmd.error("Specify EXTRUDER in the hotend's printing range")
            if bed is None or not (
                bed == 0
                or (
                    plate
                    and 0 < bed <= plate.heater.max_temp
                    and bed >= plate.heater.min_temp
                )
            ):
                raise gcmd.error("Specify BED in the heater's range, or BED=0")
            gcmd.respond_info("PRINT_START EXTRUDER=%g BED=%g" % (nozzle, bed))
        gcmd.respond_info(c.summary())
        if preview:
            return

        sd = self.printer.lookup_object("virtual_sdcard", None)
        if sd is None:
            raise gcmd.error("NPA_CALIBRATE needs [virtual_sdcard]")
        pause = self.printer.lookup_object("pause_resume", None)
        if (
            sd.is_active()
            or sd.file_path()
            or self.restore
            or (pause and pause.get_status(now)["is_paused"])
        ):
            raise gcmd.error("Finish or clear the current print before calibration")
        commands = self.gcode.get_status(now)["commands"]
        if not {"PRINT_START", "PRINT_END"} <= set(commands):
            raise gcmd.error("NPA_CALIBRATE needs PRINT_START and PRINT_END macros")
        if c.fan is not None and "M106" not in commands:
            raise gcmd.error("FAN requires M106 for part cooling")
        self.pa._check_ownership()
        if self.pa.toolhead.get_extruder() is not self.pa.extruder:
            raise gcmd.error("Activate the NPA extruder before calibration")
        # Publish only complete files, never replacing an existing job.
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", dir=sd.sdcard_dirname, prefix="npa-stadium-", suffix=".tmp"
            ) as f:
                for i, line in enumerate(c.job(nozzle, bed)):
                    f.write(line + "\n")
                    if i % 1024 == 1023:
                        reactor.pause(reactor.NOW)
                f.flush()
                target = Path(f.name).with_suffix(".gcode")
                os.link(f.name, target)
        except OSError as exc:
            raise gcmd.error("Cannot write NPA calibration file: %s" % exc) from exc
        gcmd.respond_info("Starting %s" % target.name)
        self.gcode.run_script_from_command("SDCARD_PRINT_FILE FILENAME=" + target.name)

    def begin(self, gcmd):
        sd = self.printer.lookup_object("virtual_sdcard", None)
        if self.restore or sd is None or not sd.is_cmd_from_sd():
            raise gcmd.error("Expected the beginning of an NPA SD job")
        now = self.printer.get_reactor().monotonic()
        toolhead = self.pa.toolhead
        status = toolhead.get_status(now)
        ext = self.pa.extruder
        self.pa._check_ownership()
        if not set("xyz") <= set(status["homed_axes"]):
            raise gcmd.error("PRINT_START must home XYZ")
        if toolhead.get_extruder() is not ext or not ext.get_heater().can_extrude:
            raise gcmd.error("PRINT_START must prepare the NPA extruder")
        # A macro accepting different argument names may silently use defaults.
        bed = self.printer.lookup_object("heater_bed", None)
        bed_target = bed.get_status(now)["target"] if bed else 0
        if ext.get_heater().get_status(now)["target"] != gcmd.get_float(
            "EXTRUDER"
        ) or bed_target != gcmd.get_float("BED"):
            raise gcmd.error(
                "PRINT_START must set the requested EXTRUDER and BED temperatures"
            )
        speed, accel = gcmd.get_float("SPEED"), gcmd.get_float("ACCEL")
        radius = gcmd.get_float("R")
        # A previously generated cylinder has neither straights nor a gap.
        straight = gcmd.get_float("STRAIGHT", 0.0)
        gap = gcmd.get_float("GAP", 0.0)
        segments = gcmd.get_int("SEGMENTS", minval=4)
        self.check_motion(
            gcmd,
            status,
            speed,
            accel,
            gcmd.get_float("TRAVEL_SPEED", speed),
            gcmd.get_float("TRAVEL_ACCEL", accel),
            gcmd.get_float("RETRACT", 0.0),
            gcmd.get_float("RETRACT_SPEED", ext.max_e_velocity),
        )
        try:
            min_radius, min_segments = arc_size(
                speed, accel, status["square_corner_velocity"]
            )
            half = straight - gap / 2 + arc_length(radius, segments)
            min_half = speed**2 / accel / (1 - status["minimum_cruise_ratio"])
        except (ValueError, OverflowError, ZeroDivisionError) as exc:
            raise gcmd.error("Cannot run calibration: %s" % exc) from exc
        if (
            not 0 <= gap <= straight
            or radius < min_radius
            or segments < min_segments
            or half < min_half
            or ext.filament_area != gcmd.get_float("AREA")
        ):
            raise gcmd.error(
                "Printer limits or filament changed, regenerate the calibration"
            )
        move = self.printer.lookup_object("gcode_move").get_status(now)
        position = move["gcode_position"]
        offset = [a - b for a, b in zip(move["position"], position)]
        if not math.isclose(offset[2], move["homing_origin"][2], abs_tol=1e-6):
            raise gcmd.error("Unexpected G92 Z offset after PRINT_START")
        first = gcmd.get_float("FIRST")
        self.check_bounds(
            gcmd,
            status,
            offset,
            gcmd.get_float("X"),
            gcmd.get_float("Y"),
            radius + gcmd.get_float("WIDTH") / 2,
            straight,
            first,
            gcmd.get_float("TOP"),
        )
        self.gcode.run_script_from_command("SAVE_GCODE_STATE NAME=NPA_CALIBRATION")
        drive = self.pa.drive
        self.restore = "\n".join(
            (
                "SET_NONLINEAR_PA ALPHA=0",
                "SET_PRESSURE_ADVANCE ADVANCE=%s SMOOTH_TIME=%s"
                % (drive.pressure_advance, drive.pressure_advance_smooth_time),
                "SET_NONLINEAR_PA ALPHA=%s Q_MIN=%s SMOOTH_TIME=%s"
                % (self.pa.law.alpha, self.pa.law.q_min, self.pa.smooth_time),
                "SET_VELOCITY_LIMIT ACCEL=%s" % status["max_accel"],
                "RESTORE_GCODE_STATE NAME=NPA_CALIBRATION",
            )
        )
        reactor = self.printer.get_reactor()
        self.timer = reactor.register_timer(self.watch, now + 0.5)
        self.gcode.run_script_from_command(
            "G90\nM83\nM220 S100\nM221 S100\nSET_NONLINEAR_PA ALPHA=0\n"
            "SET_PRESSURE_ADVANCE ADVANCE=0\nG1 Z%.8f F600"
            % max(first + 1, position[2])
        )

    def ramp(self, gcmd):
        sd = self.printer.lookup_object("virtual_sdcard", None)
        if (
            not self.restore
            or sd is None
            or not sd.is_cmd_from_sd()
            or self.pa.active is not None
        ):
            raise gcmd.error("Expected the start of the NPA calibration wall")
        self.pa.start_ramp(gcmd)

    def reset(self):
        if self.restore:
            script, self.restore = self.restore, None
            self.printer.get_reactor().unregister_timer(self.timer)
            self.gcode.run_script_from_command(script)

    def end(self, gcmd):
        if not self.restore:
            raise gcmd.error("No active NPA calibration")
        self.reset()

    def watch(self, eventtime):
        # Klipper's CANCEL_PRINT closes the SD file without a reset event.
        # Let PAUSE/RESUME preserve the calibration and its motion settings.
        reactor = self.printer.get_reactor()
        if self.printer.is_shutdown() or not self.restore:
            return reactor.NEVER
        sd = self.printer.lookup_object("virtual_sdcard")
        if not self.gcode.get_mutex().test() and not sd.is_active():
            state = self.printer.lookup_object("print_stats").get_status(eventtime)[
                "state"
            ]
            if state != "paused" or not sd.file_path():
                with self.gcode.get_mutex():
                    self.reset()
                return reactor.NEVER
        return eventtime + 0.5
