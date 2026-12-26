# SPDX-License-Identifier: MIT
"""Calibration geometry, generated SD jobs and Klipper command lifecycle."""

import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, Mock

from nonlinear_pa import FlowAdvance, LogAdvance
from nonlinear_pa.calibration import BRIM, bead_area


def command(**params):
    cmd = Mock(error=ValueError)
    cmd.get_command_parameters.return_value = params
    cmd.get_float.side_effect = params.get

    def integer(key, default=None, minval=None, maxval=None):
        value = params.get(key, default)
        if (minval is not None and value < minval) or (
            maxval is not None and value > maxval
        ):
            raise ValueError(key)
        return value

    cmd.get_int.side_effect = integer
    return cmd


class CalibrationTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.sd = Mock(sdcard_dirname=tmp.name)
        self.sd.file_path.return_value = None
        self.sd.is_active.return_value = False
        self.sd.is_cmd_from_sd.return_value = True
        self.gc = MagicMock()
        self.gc.get_status.return_value = {
            "commands": {"PRINT_START": {}, "PRINT_END": {}}
        }
        self.gc.get_mutex.return_value.test.return_value = False
        self.stats = Mock()
        self.move = Mock()
        self.move.get_status.return_value = dict(
            position=(0, 0, 3), gcode_position=(0, 0, 3), homing_origin=(0, 0, 0)
        )
        self.objects = dict(
            gcode=self.gc,
            virtual_sdcard=self.sd,
            print_stats=self.stats,
            heater_bed=Mock(heater=Mock(min_temp=0, max_temp=120)),
            gcode_move=self.move,
        )
        config = Mock()
        config.get.return_value = "extruder"
        config.getfloat.side_effect = lambda key, *args, **kw: {
            "smooth_time": 0.04,
            "q_min": 1.0,
        }[key]
        printer = config.get_printer.return_value
        printer.lookup_object.side_effect = self.objects.get
        printer.get_reactor.return_value.monotonic.return_value = 10.0
        printer.is_shutdown.return_value = False
        self.pa = pa = FlowAdvance(config)
        pa.toolhead = Mock()
        pa.drive = Mock(pressure_advance=0.07, pressure_advance_smooth_time=0.02)
        pa.extruder = Mock(
            nozzle_diameter=0.4,
            filament_area=math.pi * 0.875**2,
            max_extrude_ratio=0.25,
            max_e_velocity=120.0,
            max_e_dist=50.0,
        )
        pa.extruder.get_heater.return_value = Mock(
            min_extrude_temp=170, max_temp=275, can_extrude=True
        )
        pa.toolhead.get_extruder.return_value = pa.extruder
        pa._check_ownership = Mock()
        self.status = pa.toolhead.get_status.return_value = dict(
            axis_minimum=(0, 0, 0),
            axis_maximum=(300, 300, 300),
            homed_axes="xyz",
            max_velocity=600,
            max_accel=15000,
            minimum_cruise_ratio=0.5,
            square_corner_velocity=5,
        )
        self.params = dict(
            HEIGHT=0.2,
            WIDTH=0.5,
            SPEED=175,
            ALPHA_MIN=0.3,
            ALPHA_MAX=0.9,
            Q_MIN=0.7,
            EXTRUDER=215,
            BED=60,
        )
        self.commands = {
            call.args[0]: call.args[1]
            for call in self.gc.register_command.call_args_list
        }

    def run_command(self, **params):
        cmd = command(**{**self.params, **params})
        self.commands["NPA_CALIBRATE"](cmd)
        return cmd

    def plan(self, **params):
        return self.pa.calibration.plan(
            command(**{**self.params, **params}), self.status
        )

    def test_preview_no_side_effects(self):
        del self.objects["virtual_sdcard"]
        cmd = self.run_command(PREVIEW=1)
        msg = cmd.respond_info.call_args.args[0]
        self.assertIn("90.00 x 30.00", msg)
        self.assertIn("straight=60 R=15 GAP=10", msg)
        self.assertIn("SPEED=175 ACCEL=5000", msg)
        self.assertIn("RETRACT=0.6 RETRACT_SPEED=60", msg)
        self.assertIn("TRAVEL_SPEED=500 TRAVEL_ACCEL=8000", msg)
        self.assertIn("Q=15.9978", msg)
        self.assertIn("top Z=50.0000 mm", msg)
        self.assertIn("249 working layers", msg)
        self.assertIn("FAN omitted", msg)
        self.assertIn("ALPHA=0.3 at Z=0.3000 mm to ALPHA=0.9 at Z=49.9000 mm", msg)
        self.assertFalse(list(self.folder.iterdir()))
        self.gc.run_script_from_command.assert_not_called()

    def test_command_starts_complete_job_without_overwriting(self):
        previous = self.folder / "previous.gcode"
        previous.write_text("unchanged")
        self.run_command(
            TOWER_HEIGHT=7.64, ALPHA_MIN=0.0, FIRST_LAYER_HEIGHT=0.24, WIDTH=0.45
        )
        script = self.gc.run_script_from_command.call_args.args[0]
        self.assertTrue(script.startswith("SDCARD_PRINT_FILE FILENAME=npa-stadium-"))
        lines = (self.folder / script.split("=")[1]).read_text().splitlines()
        self.assertEqual(previous.read_text(), "unchanged")
        self.assertEqual(len(list(self.folder.iterdir())), 2)
        cmds = [s for s in lines if not s.startswith(";")]
        self.assertEqual(cmds[0], "PRINT_START EXTRUDER=215 BED=60")
        self.assertEqual(cmds[-3:], ["M400", "_NPA_CALIBRATION_END", "PRINT_END"])
        self.assertIn("G1 Z0.24000000 F600", cmds)
        self.assertEqual(cmds.count("G4 P7"), 37)
        self.assertFalse(any(s.startswith("_NPA_CALIBRATION_RAMP") for s in cmds))
        updates = [s for s in cmds if s.startswith("SET_NONLINEAR_PA")]
        self.assertEqual(len(updates), 37)
        self.assertIn("ALPHA=0.0 Q_MIN=0.7 SMOOTH_TIME=0.04", updates[0])
        self.assertIn("ALPHA=0.9 Q_MIN=0.7 SMOOTH_TIME=0.04", updates[-1])
        self.assertTrue(any(" Z7.64000000 " in s for s in cmds))
        self.assertEqual(cmds[-4], "G1 Z8.64000000 F600")
        self.assertEqual(
            [s for s in cmds if s.startswith("SET_PRINT_STATS_INFO")][-1],
            "SET_PRINT_STATS_INFO CURRENT_LAYER=38",
        )

    def test_straights_arcs_and_extrusion(self):
        c = self.plan(HEIGHT=0.07, SPEED=90, GAP=8, TOWER_HEIGHT=0.34)
        self.assertEqual(c.layers, 2)
        self.assertEqual((c.straight, c.radius), (60, 15))
        self.assertAlmostEqual(c.flow, 3.05536, places=4)
        self.assertAlmostEqual(c.pitch, bead_area(0.20, 0.50) / 0.20)
        wall = list(c.wall())
        self.assertEqual(wall.count("G4 P7"), 2)
        # Compare the first two layers, including each chord, against the
        # physical outline. Only the gap crossing increases Z.
        x, y = 154, 165
        paths = []
        for line in wall:
            if line == "G4 P7":
                self.assertEqual((x, y), (150, 135))
                self.assertLess(paths[-1][-2][0], x)
                continue
            if not line.startswith("G1 X"):
                continue
            args = {a[0]: float(a[1:]) for a in line.split()[1:]}
            nx, ny = args["X"], args["Y"]
            if "Z" in args:
                self.assertNotIn("E", args)
                self.assertEqual((x, y, nx, ny), (154, 165, 146, 165))
                self.assertAlmostEqual(args["Z"], 0.27 + 0.07 * len(paths))
                paths.append([])
            else:
                self.assertEqual(args["F"], 5400)
                length = math.hypot(nx - x, ny - y)
                self.assertAlmostEqual(
                    args["E"] * c.filament_area, length * bead_area(0.07, 0.5), places=7
                )
                if nx < 120 or nx > 180:
                    cx = 120 if nx < 120 else 180
                    self.assertAlmostEqual(
                        math.hypot(nx - cx, ny - 150), 15, delta=1e-7
                    )
                else:
                    self.assertIn(ny, [135, 165])
                    if ny == 165:
                        self.assertGreaterEqual(abs(nx - 150), 4)
                paths[-1].append((nx, ny))
            x, y = nx, ny
        self.assertEqual((x, y), (154, 165))
        self.assertEqual(len(paths), 2)
        self.assertEqual(paths[0], paths[1])
        self.assertIn((105, 150), paths[0])
        self.assertIn((195, 150), paths[0])
        self.assertEqual([x for x, y in paths[0] if y == 135], [120, 150, 180])

    def test_base_brim_does_not_close_the_gap(self):
        c = self.plan(HEIGHT=0.07, SPEED=90, FIRST_LAYER_HEIGHT=0.24)
        base = list(c.base())
        self.assertEqual(base[1], "G1 Z0.24000000 F600")
        self.assertNotIn("G4 P7", base)
        x, y = [float(t[1:]) for t in base[0].split()[1:3]]
        self.assertEqual(x, 145)
        self.assertAlmostEqual(y, 165 - BRIM * c.pitch)
        links = 0
        for line in base[2:]:
            nx, ny, e, f = [float(p[1:]) for p in line.split()[1:]]
            self.assertEqual(f, 2400)
            length = math.hypot(nx - x, ny - y)
            self.assertAlmostEqual(
                e * c.filament_area, length * bead_area(0.24, 0.5), places=7
            )
            if y > 150 and ny > 150:
                self.assertGreater((x - 150) * (nx - 150), 0)
                if nx == x and abs(x - 150) == 5:
                    links += 1
                    self.assertAlmostEqual(length, c.pitch, delta=1e-7)
            x, y = nx, ny
        self.assertEqual((x, y, links), (155, 165, BRIM))

    def test_acceleration_and_limits(self):
        opts = dict(HEIGHT=0.07, SPEED=90, TOWER_HEIGHT=1.0)
        fine = self.plan(**opts)
        self.assertEqual(fine.accel, 5000)
        self.assertIn(
            "18.0 ms braking, 7 ms stop, 18.0 ms acceleration", fine.summary()
        )
        self.assertAlmostEqual(fine.plateau, 1.11659867, places=6)
        self.assertGreater(self.plan(**opts, SETTLE_TIME=1.4).straight, fine.straight)
        limits = [float(s[6:]) for s in fine.job(180, 40) if s.startswith("M204 S")]
        self.assertEqual(limits, [1200] + [8000, 5000] * fine.layers)
        self.status.update(max_accel=800, max_velocity=200)
        self.pa.extruder.max_e_velocity = 40
        slow = self.plan(**opts)
        self.assertEqual(
            (slow.accel, slow.travel_accel, slow.travel_speed, slow.retract_speed),
            (800, 800, 200, 40),
        )
        with self.assertRaisesRegex(ValueError, "ACCEL"):
            self.plan(**opts, ACCEL=1000)
        with self.assertRaisesRegex(ValueError, "TRAVEL_ACCEL"):
            self.plan(**opts, TRAVEL_ACCEL=1000)
        with self.assertRaisesRegex(ValueError, "RETRACT_SPEED"):
            self.plan(**opts, RETRACT_SPEED=60)

    def test_fine_cooling_leaves_all_motion_and_stops_unchanged(self):
        opts = dict(
            HEIGHT=0.07, SPEED=90, ALPHA_MIN=0.0, ALPHA_MAX=1.2, EXTRUDER=180, BED=40
        )
        original = list(self.plan(**opts).job(180, 40))
        self.assertFalse(any(s.startswith("M106") for s in original))
        for fan, pwm in [(0, 0), (64, 163), (100, 255)]:
            c = self.plan(FAN=fan, **opts)
            job = list(c.job(180, 40))
            self.assertEqual(
                [s for s in job if s.startswith("M106")],
                ["M106 S0", f"M106 S{pwm}", "M106 S0"],
            )
            self.assertLess(
                job.index("M106 S0"),
                next(i for i, s in enumerate(job) if s.startswith("G1 ")),
            )
            second = job.index("SET_PRINT_STATS_INFO CURRENT_LAYER=2")
            self.assertIn("G1 Z0.20000000 F600", job[:second])
            self.assertEqual(job[second + 1], f"M106 S{pwm}")
            self.assertEqual(
                job[-4:], ["M400", "M106 S0", "_NPA_CALIBRATION_END", "PRINT_END"]
            )
            self.assertEqual(
                [s for s in job if not s.startswith(("M106", ";"))],
                [s for s in original if not s.startswith(";")],
            )

    def test_part_fan_preflight_and_preview(self):
        cmd = self.run_command(PREVIEW=1, FAN=100)
        self.assertIn("FAN=100% from layer 2", cmd.respond_info.call_args.args[0])
        with self.assertRaisesRegex(ValueError, "M106"):
            self.run_command(FAN=100)
        self.assertFalse(list(self.folder.iterdir()))
        self.gc.run_script_from_command.assert_not_called()
        self.gc.get_status.return_value["commands"]["M106"] = {}
        self.run_command(FAN=100, TOWER_HEIGHT=3)
        (job,) = self.folder.iterdir()
        self.assertIn("M106 S255", job.read_text())

    def test_fine_only_alpha_changes_between_layers(self):
        c = self.plan(HEIGHT=0.07, SPEED=90, ALPHA_MIN=0.5, ALPHA_MAX=0.9)
        self.assertEqual(c.layers, 712)
        self.assertAlmostEqual(c.top, 50.04)
        self.assertIn(
            "ALPHA=0.5 at Z=0.2350 mm to ALPHA=0.9 at Z=50.0050 mm", c.summary()
        )
        lines = list(c.wall())
        layers = [
            i
            for i, line in enumerate(lines)
            if line.startswith("SET_PRINT_STATS_INFO ")
        ]
        self.assertEqual(len(layers), 712)
        for i, k in enumerate(layers):
            chunk = lines[k : k + len(lines) // c.layers]
            self.assertEqual(
                chunk[0], "SET_PRINT_STATS_INFO CURRENT_LAYER=%d" % (i + 2)
            )
            self.assertEqual(chunk[2], "G1 E-0.600000000 F3600.000000")
            self.assertEqual(
                chunk[3],
                "G1 X145.0000000 Y165.0000000 Z%.8f F30000.000000" % (0.27 + i * 0.07),
            )
            self.assertTrue(chunk[4].startswith("SET_NONLINEAR_PA "))
            opts = dict(t.split("=") for t in chunk[4].split()[1:])
            self.assertAlmostEqual(float(opts["ALPHA"]), 0.5 + 0.4 * i / 711, places=12)
            self.assertEqual((opts["Q_MIN"], opts["SMOOTH_TIME"]), ("0.7", "0.04"))
            self.assertEqual(chunk[5], "G1 E0.600000000 F3600.000000")
            self.assertEqual(chunk[6:], lines[6 : layers[1]])
            self.assertEqual(chunk.count("G4 P7"), 1)
        self.status["axis_maximum"] = (300, 300, 51.02)
        with self.assertRaisesRegex(ValueError, "Z travel"):
            self.plan(HEIGHT=0.07, SPEED=90)

    def test_retract_zero_preserves_the_stops_and_geometry(self):
        opts = dict(
            HEIGHT=0.07,
            SPEED=90,
            TOWER_HEIGHT=0.9,
            GAP=5,
            RETRACT_SPEED=35,
            TRAVEL_SPEED=210,
            TRAVEL_ACCEL=3100,
            ACCEL=2500,
        )
        normal = list(self.plan(RETRACT=0.35, **opts).wall())
        off = list(self.plan(RETRACT=0, **opts).wall())
        self.assertEqual(normal.count("G1 E-0.350000000 F2100.000000"), 10)
        self.assertEqual(normal.count("G1 E0.350000000 F2100.000000"), 10)
        self.assertEqual(off.count("G4 P0"), 20)
        self.assertEqual(off.count("M204 S3100.000000"), 10)
        self.assertEqual(off.count("M204 S2500.000000"), 10)
        self.assertIn("G1 X147.5000000 Y165.0000000 Z0.27000000 F12600.000000", off)
        self.assertEqual(off, ["G4 P0" if s.startswith("G1 E") else s for s in normal])

    def test_sd_updates_are_quiet_but_queries_still_work(self):
        self.pa.calibration.restore = "saved"
        cmd = command(ALPHA=0)
        self.pa.command(cmd)
        cmd.respond_info.assert_not_called()
        query = command()
        self.pa.command(query)
        query.respond_info.assert_called_once()
        self.sd.is_cmd_from_sd.return_value = False
        self.pa.command(cmd)
        cmd.respond_info.assert_called_once()

    def test_private_ramp_requires_sd_wall_and_uses_nominal_position(self):
        cmd = command(ALPHA_MIN=0, ALPHA=0.9, Q_MIN=0.7, SMOOTH_TIME=0.04, E0=1, E1=5)
        ramp = self.commands["_NPA_CALIBRATION_RAMP"]
        with self.assertRaises(ValueError):
            ramp(cmd)
        self.pa.calibration.restore = "saved"
        self.sd.is_cmd_from_sd.return_value = False
        with self.assertRaises(ValueError):
            ramp(cmd)
        self.sd.is_cmd_from_sd.return_value = True
        self.pa.toolhead.get_position.return_value = [120, 110, 0.4, 17.25]
        self.pa.ffi, self.pa.lib, self.pa.queuing = Mock(), Mock(), Mock()
        ramp(cmd)
        self.pa.lib.flow_init_ramp.assert_called_once_with(
            self.pa.active, 0, 18.25, 22.25
        )
        self.pa.lib.flow_ramp_alpha.return_value = 0.45
        self.pa.toolhead.get_position.return_value[3] = 20.25
        self.assertEqual(self.pa.get_status(10)["alpha"], 0.45)
        self.pa.lib.flow_ramp_alpha.assert_called_with(self.pa.active, 20.25)
        with self.assertRaises(ValueError):
            ramp(cmd)
        with self.assertRaisesRegex(ValueError, "during"):
            self.pa.command(command(ALPHA=0.3))
        self.pa.command(command(ALPHA=0))
        self.assertFalse(self.pa.ramp_active)
        self.assertEqual(self.pa.get_status(11)["alpha"], 0.0)

    def test_stadium_and_junction_limits(self):
        for speed, accel, scv, settle in [
            (120, 3600, 5, 0.25),
            (250, 1600, 5, 0.25),
            (175, 3600, 2, 0.75),
        ]:
            self.status["square_corner_velocity"] = scv
            c = self.plan(SPEED=speed, ACCEL=accel, SETTLE_TIME=settle)
            cos = math.cos(math.pi / c.segments)
            self.assertGreaterEqual(c.plateau, settle)
            self.assertGreater(c.straight - c.gap, speed**2 / accel)
            self.assertGreaterEqual(accel * c.radius * cos, speed**2)
            self.assertGreaterEqual(
                (math.sqrt(2) - 1) * scv**2 * cos / (1 - cos), speed**2
            )

    def test_invalid_inputs_cannot_start(self):
        for p in (
            dict(HEIGHT=0),
            dict(WIDTH=0.18),
            dict(FIRST_LAYER_HEIGHT=0.6),
            dict(SPEED=800),
            dict(ACCEL=0),
            dict(GAP=0),
            dict(GAP=0.5),
            dict(GAP=300),
            dict(RETRACT=-0.1),
            dict(RETRACT=1e-12),
            dict(RETRACT=51),
            dict(RETRACT=math.nan),
            dict(RETRACT_SPEED=0),
            dict(RETRACT_SPEED=121),
            dict(TRAVEL_ACCEL=16000),
            dict(TRAVEL_ACCEL=-1),
            dict(TRAVEL_ACCEL=1e-12),
            dict(TRAVEL_SPEED=601),
            dict(TRAVEL_SPEED=0),
            dict(Q_MIN=0),
            dict(FAN=-1),
            dict(FAN=101),
            dict(FAN=math.nan),
            dict(TOWER_HEIGHT=0.59),
            dict(TOWER_HEIGHT=math.nan),
            dict(TOWER_HEIGHT=300),
            dict(TOWER_HEIGHT=50, HEIGHT=0.001),
            dict(ALPHA_MIN=-0.1),
            dict(ALPHA_MAX=math.inf),
            dict(SETTLE_TIME=10),
            dict(EXTRUDER=150),
            dict(BED=130),
            dict(EXTRUDER=math.nan),
            dict(BED=None),
            dict(EXTRUDER=None),
            dict(PREVEIW=1),
            dict(STEPS=21),
        ):
            with self.subTest(p=p), self.assertRaises(ValueError):
                self.run_command(**p)
        self.sd.is_active.return_value = True
        with self.assertRaisesRegex(ValueError, "current print"):
            self.run_command()
        self.sd.is_active.return_value = False
        self.sd.file_path.return_value = "paused.gcode"
        with self.assertRaisesRegex(ValueError, "current print"):
            self.run_command()
        self.assertFalse(list(self.folder.iterdir()))
        self.gc.run_script_from_command.assert_not_called()

    def test_existing_sd_cylinder_still_passes_start_checks(self):
        self.objects["heater_bed"].get_status.return_value = {"target": 60}
        self.pa.extruder.get_heater().get_status.return_value = {"target": 215}
        self.commands["_NPA_CALIBRATION_BEGIN"](
            command(
                X=150,
                Y=150,
                R=15,
                TOP=50,
                WIDTH=0.5,
                FIRST=0.2,
                ACCEL=3600,
                SPEED=90,
                SEGMENTS=88,
                AREA=self.pa.extruder.filament_area,
                EXTRUDER=215,
                BED=60,
            )
        )
        self.assertIsNotNone(self.pa.calibration.restore)
        self.commands["_NPA_CALIBRATION_END"](command())
        self.assertIsNone(self.pa.calibration.restore)

    def test_after_start_and_cancel(self):
        c = self.plan()
        line = next(s for s in c.job(215, 60) if s.startswith("_NPA_CALIBRATION_BEGIN"))
        args = dict(item.split("=") for item in line.split()[1:])
        cmd = command(**{k: float(v) for k, v in args.items()})
        begin = self.commands["_NPA_CALIBRATION_BEGIN"]
        self.status["homed_axes"] = "xy"
        with self.assertRaisesRegex(ValueError, "home"):
            begin(cmd)
        self.status["homed_axes"] = "xyz"
        self.pa.extruder.get_heater().can_extrude = False
        with self.assertRaisesRegex(ValueError, "extruder"):
            begin(cmd)
        self.pa.extruder.get_heater().can_extrude = True
        self.objects["heater_bed"].get_status.return_value = {"target": 60}
        self.pa.extruder.get_heater().get_status.return_value = {"target": 200}
        with self.assertRaisesRegex(ValueError, "temperatures"):
            begin(cmd)
        self.pa.extruder.get_heater().get_status.return_value = {"target": 215}
        self.status["max_accel"] = 6000
        with self.assertRaisesRegex(ValueError, "TRAVEL_ACCEL"):
            begin(cmd)
        self.status["max_accel"] = 15000
        self.pa.extruder.max_e_dist = 0.4
        with self.assertRaisesRegex(ValueError, "RETRACT"):
            begin(cmd)
        self.pa.extruder.max_e_dist = 50
        self.move.get_status.return_value["position"] = (110, 0, 3)
        with self.assertRaisesRegex(ValueError, "X travel"):
            begin(cmd)
        self.move.get_status.return_value["position"] = (0, 0, 3)
        self.gc.run_script_from_command.assert_not_called()
        self.pa.law = LogAdvance(0.58, 1.3)
        begin(cmd)
        self.assertIn(
            "SET_PRESSURE_ADVANCE ADVANCE=0",
            self.gc.run_script_from_command.call_args.args[0],
        )
        self.stats.get_status.return_value = {"state": "paused"}
        self.sd.file_path.return_value = "npa-stadium.gcode"
        self.pa.calibration.watch(5)
        self.assertIsNotNone(self.pa.calibration.restore)
        self.stats.get_status.return_value = {"state": "cancelled"}
        self.sd.file_path.return_value = None
        self.pa.calibration.watch(6)
        self.assertIsNone(self.pa.calibration.restore)
        restore = self.gc.run_script_from_command.call_args.args[0]
        self.assertIn("SET_NONLINEAR_PA ALPHA=0.58 Q_MIN=1.3", restore)
        self.assertIn("SET_PRESSURE_ADVANCE ADVANCE=0.07", restore)
        self.assertIn("ACCEL=15000", restore)
        self.assertIn("RESTORE_GCODE_STATE NAME=NPA_CALIBRATION", restore)
