# SPDX-License-Identifier: MIT
"""Logarithmic pressure advance, Klipper switching and triangular smoothing."""

import ctypes
import math
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock

import numpy as np
from scipy.integrate import quad

from nonlinear_pa import LOG_Q_MIN, FlowAdvance, build

ROOT = Path(__file__).resolve().parents[1]
KLIPPER = Path(os.environ.get("KLIPPER_DIR", Path.home() / "klipper"))


class Coefficients(unittest.TestCase):
    def setUp(self):
        self.configure()

    def configure(self, **overrides):
        config = Mock()
        config.get.side_effect = overrides.get
        config.getfloat.side_effect = lambda key, default=0.015, **kw: overrides.get(
            key, default
        )
        config.error = ValueError
        pa = self.pa = FlowAdvance(config)
        pa.drive = Mock(pressure_advance=0.0)
        pa.extruder = Mock(filament_area=2.4)
        pa.toolhead, pa.queuing = Mock(), Mock()
        pa.lib, pa.ffi = Mock(), Mock()
        pa.ffi.gc.side_effect = lambda value, release: value
        stepper = pa.drive.stepper
        stepper.get_trapq.return_value = pa.extruder.get_trapq()
        stepper.get_stepper_kinematics.return_value = pa.drive.sk_extruder

        def switch(sk):
            stepper.get_stepper_kinematics.return_value = sk

        stepper.set_stepper_kinematics.side_effect = switch

    def send(self, **args):
        cmd = Mock()
        cmd.get_command_parameters.return_value = args
        cmd.get.side_effect = args.get
        cmd.get_float.side_effect = args.get
        cmd.error = ValueError
        self.pa.command(cmd)
        return cmd.respond_info.call_args.args[0]

    def test_alpha_only(self):
        pa = self.pa
        args = dict(ALPHA=0.462)
        msg = self.send(**args)
        self.assertIn("model=log enabled=1", msg)
        self.assertEqual(self.send(), msg)
        self.assertEqual(self.send(**args), msg)
        pa.lib.flow_log_position_alloc.assert_called_once_with(2.4, 0.015, 0.462, 1.0)
        pa.queuing.register_flush_callback.assert_not_called()
        state = pa.get_status(0)
        self.assertTrue(state["supports_alpha_only"])
        self.assertTrue(state["supports_q_min"])
        self.assertEqual(self.send(**args, Q_MIN=1.0), msg)
        for key in ("max_flow", "max_accel"):
            self.assertNotIn(key, state)
            self.assertNotIn(key, msg)
        for key, value in dict(alpha=0.462, q_min=1.0, k_max=0.462).items():
            self.assertAlmostEqual(state[key], value)
            self.assertIn(f"{key}={value}", msg)
        pa.toolhead.register_lookahead_callback.assert_not_called()
        current = pa.active
        self.send(ALPHA=0)
        pa.queuing.unregister_flush_callback.assert_not_called()
        pa.lib.flow_transfer.assert_called_with(pa.drive.sk_extruder, current)
        self.assertFalse(pa.get_status(0)["enabled"])

    def test_change_alpha_preserves_overrides_and_uses_lookahead(self):
        pa = self.pa
        pending = []
        pa.toolhead.register_lookahead_callback.side_effect = pending.append
        self.send(ALPHA=0.462, Q_MIN=1.5, SMOOTH_TIME=0.035)
        solver = pa.active
        for alpha in (0.50, 0.50, 0.40):
            msg = self.send(ALPHA=alpha)
            self.assertEqual(self.send(), msg)
            self.assertIn("enabled=1", msg)
            self.assertIn(f"alpha={alpha}", msg)
            self.assertIn("q_min=1.5", msg)
            self.assertIn("smooth_time=0.035", msg)
            self.assertEqual(pa.get_status(0)["k_max"], alpha / 1.5)
            self.assertIs(pa.active, solver)
        self.assertEqual(len(pending), 2)
        self.assertEqual(pa.lib.flow_reserve_alpha.call_count, 2)
        pa.lib.flow_set_alpha.assert_not_called()
        for apply, time, alpha in zip(pending, (3.25, 4.0), (0.50, 0.40)):
            apply(time)
            pa.lib.flow_set_alpha.assert_called_with(solver, time, alpha)
        pa.toolhead.flush_step_generation.assert_called_once()
        pa.drive.stepper.set_stepper_kinematics.assert_called_once_with(solver)
        pa.queuing.check_step_generation_scan_windows.assert_called_once()

    def test_change_allocation_failure_keeps_active_alpha(self):
        pa = self.pa
        pa.printer.command_error = ValueError
        before = self.send(ALPHA=0.462)
        pa.lib.flow_reserve_alpha.return_value = 0
        with self.assertRaisesRegex(ValueError, "allocate"):
            self.send(ALPHA=0.50)
        self.assertEqual(self.send(), before)
        pa.lib.flow_set_alpha.assert_not_called()
        pa.toolhead.register_lookahead_callback.assert_not_called()
        pa.toolhead.flush_step_generation.assert_called_once()

    def test_active_update_checks_ownership(self):
        pa = self.pa
        pa.printer.command_error = ValueError
        before = self.send(ALPHA=0.462)
        pa.drive.stepper.get_trapq.return_value = object()
        with self.assertRaisesRegex(ValueError, "queue"):
            self.send(ALPHA=0.50)
        self.assertEqual(self.send(), before)
        pa.toolhead.register_lookahead_callback.assert_not_called()

    def test_zero_restores_stock_pa_and_configured_defaults(self):
        pa = self.pa
        pa.drive.pressure_advance = 0.075
        off = self.send()
        self.send(ALPHA=0.5, Q_MIN=1.5, SMOOTH_TIME=0.035)
        self.assertEqual(self.send(ALPHA=0), off)
        self.assertEqual(self.send(ALPHA=0), off)
        self.assertIn("stock_pa=0.075", off)
        pa.drive.stepper.set_stepper_kinematics.assert_called_with(pa.drive.sk_extruder)
        self.assertEqual(pa.toolhead.flush_step_generation.call_count, 2)
        self.send(ALPHA=0.3)
        pa.lib.flow_log_position_alloc.assert_called_with(2.4, 0.015, 0.3, 1.0)

    def test_initial_status_and_noop_disable(self):
        state = self.pa.get_status(0)
        self.assertEqual(state["model"], "log")
        self.assertFalse(state["enabled"])
        self.assertEqual(state["alpha"], 0)
        self.assertEqual(state["k_max"], 0)
        self.assertEqual(state["q_min"], LOG_Q_MIN)
        self.assertEqual(self.send(), self.send(ALPHA=0))
        self.pa.toolhead.flush_step_generation.assert_not_called()

    def test_removed_parameters_cannot_change_kinematics(self):
        for active in (False, True):
            if active:
                self.send(ALPHA=0.462)
            before = self.pa.get_status(0)
            self.pa.toolhead.reset_mock()
            self.pa.drive.stepper.reset_mock()
            for args in (
                dict(ENABLE=1, ALPHA=0.462),
                dict(ENABLE=0),
                dict(MODEL=40, ALPHA=0.4),
                dict(MODEL=50, ALPHA=0),
                dict(ALPHA=0.5, K_MIN=0.065, K_MAX=0.4),
                dict(ALPHA=0.4, B_TABLE="0:0,1:0.1"),
                dict(ALPHA=0, LEAD_TIME=0),
                dict(ALPHA=0.5, BALANCE=1),
            ):
                with (
                    self.subTest(active=active, args=args),
                    self.assertRaisesRegex(ValueError, "Unsupported"),
                ):
                    self.send(**args)
            self.assertEqual(self.pa.get_status(0), before)
            self.pa.toolhead.flush_step_generation.assert_not_called()
            self.pa.drive.stepper.set_stepper_kinematics.assert_not_called()

    def test_failed_switch_preserves_native_kinematics(self):
        pa = self.pa
        pa.printer.command_error = ValueError
        before = pa.get_status(0)
        pa.lib.flow_log_position_alloc.return_value = pa.ffi.NULL
        with self.assertRaisesRegex(ValueError, "allocate"):
            self.send(ALPHA=0.462)
        pa.drive.stepper.get_trapq.return_value = object()
        with self.assertRaisesRegex(ValueError, "queue"):
            self.send(ALPHA=0.462)
        pa.drive.stepper.set_stepper_kinematics.assert_not_called()
        pa.toolhead.flush_step_generation.assert_not_called()
        self.assertEqual(pa.get_status(0), before)

    def test_q_min_and_smoothing(self):
        pa = self.pa
        args = dict(ALPHA=0.462, SMOOTH_TIME=0.040)
        msg = self.send(**args, Q_MIN=2.5)
        self.assertIn("q_min=2.5 k_max=0.1848 ", msg)
        self.assertIn("smooth_time=0.04", msg.split())
        self.assertEqual(self.send(**args, Q_MIN=2.5), msg)
        self.assertTrue(pa.get_status(0)["supports_smooth_time"])
        with self.assertRaisesRegex(ValueError, "ALPHA=0"):
            self.send(ALPHA=0.462, Q_MIN=2.5, SMOOTH_TIME=0.025)
        self.assertAlmostEqual(pa.get_status(0)["k_max"], 0.1848)
        for value in (1, 0.7):
            with self.assertRaisesRegex(ValueError, "ALPHA=0"):
                self.send(**args, Q_MIN=value)
        self.assertEqual(self.send(), msg)
        pa.lib.flow_log_position_alloc.assert_called_once_with(2.4, 0.040, 0.462, 2.5)
        self.send(ALPHA=0)
        self.assertEqual(pa.get_status(0)["q_min"], 1.0)
        self.assertEqual(pa.get_status(0)["smooth_time"], 0.015)
        self.assertEqual(pa.get_status(0)["k_max"], 0)
        self.send(**args)
        pa.lib.flow_log_position_alloc.assert_called_with(2.4, 0.040, 0.462, 1.0)

    def test_q_min_config_override(self):
        self.configure(q_min=0.75)
        pa = self.pa
        self.send(ALPHA=0.3)
        pa.lib.flow_log_position_alloc.assert_called_with(2.4, 0.015, 0.3, 0.75)
        self.send(ALPHA=0)
        self.send(ALPHA=0.3, Q_MIN=0.5)
        self.assertEqual(pa.get_status(0)["k_max"], 0.6)
        self.send(ALPHA=0)
        self.assertEqual(pa.get_status(0)["q_min"], 0.75)
        self.assertEqual(pa.get_status(0)["k_max"], 0)
        with self.assertRaisesRegex(ValueError, "Non-finite"):
            self.configure(q_min=math.nan)

    def test_invalid_q_min(self):
        for value in (None, 0, -0.5, math.inf, math.nan, 1.0e-310):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "Q_MIN"):
                self.send(ALPHA=0.462, Q_MIN=value)
        with self.assertRaisesRegex(ValueError, "ALPHA"):
            self.send(Q_MIN=1.0)
        self.pa.toolhead.flush_step_generation.assert_not_called()
        self.pa.lib.flow_log_position_alloc.assert_not_called()

    def test_invalid_smoothing(self):
        for value in (0, -0.01, 0.20001, math.inf, math.nan):
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(ValueError, "SMOOTH_TIME"),
            ):
                self.send(ALPHA=0.462, SMOOTH_TIME=value)
        with self.assertRaisesRegex(ValueError, "ALPHA"):
            self.send(SMOOTH_TIME=0.02)
        self.pa.toolhead.flush_step_generation.assert_not_called()
        self.assertIn(
            "smooth_time=0.2", self.send(ALPHA=0.462, SMOOTH_TIME=0.2).split()
        )

    def test_invalid_alpha(self):
        for active in (False, True):
            if active:
                self.send(ALPHA=0.45)
            before = self.send()
            self.pa.toolhead.reset_mock()
            for alpha in (None, math.nan, math.inf, -math.inf, -1.0):
                with self.assertRaisesRegex(ValueError, "ALPHA"):
                    self.send(ALPHA=alpha)
            self.assertEqual(self.send(), before)
            self.pa.toolhead.flush_step_generation.assert_not_called()
            self.pa.toolhead.register_lookahead_callback.assert_not_called()


class NativeVolume(unittest.TestCase):
    chelper = KLIPPER / "klippy/chelper"

    @classmethod
    def setUpClass(cls):
        if not (cls.chelper / "kin_extruder.c").is_file():
            raise FileNotFoundError("Set KLIPPER_DIR to a compatible Klipper checkout")
        build.check_headers(cls.chelper)
        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp) / "probe.so"
            subprocess.run(
                [
                    os.environ.get("CC", "cc"),
                    "-O2",
                    "-std=gnu11",
                    "-shared",
                    "-fPIC",
                    "-Wno-unknown-attributes",
                    "-I",
                    str(cls.chelper),
                    str(ROOT / "tests/probe.c"),
                    "-lm",
                    "-o",
                    str(lib),
                ],
                check=True,
            )
            cls.probe = ctypes.CDLL(str(lib))

    def test_build_and_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / build.LIB.name
            build.build(self.chelper, target)
            lib = ctypes.CDLL(str(target))
            for name in (
                "flow_log_position_alloc",
                "flow_init_ramp",
                "flow_ramp_alpha",
                "flow_reserve_alpha",
                "flow_set_alpha",
                "flow_transfer",
                "flow_free",
            ):
                self.assertIsNotNone(getattr(lib, name))

    def test_mismatched_headers_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for name in build.HEADERS:
                (folder / name).write_bytes((self.chelper / name).read_bytes())
            (folder / "trapq.h").write_text("different layout")
            with self.assertRaisesRegex(ValueError, "trapq.h"):
                build.check_headers(folder)

    def log_profile(
        self,
        phases,
        chunk=10.0,
        alpha=0.462,
        smooth=0.015,
        q_min=LOG_Q_MIN,
        changes=None,
        ramp=(0.0, 0.0, 0.0),
    ):
        probe = self.probe.log_profile
        probe.argtypes = [
            ctypes.c_double,
            ctypes.c_double,
            ctypes.c_double,
            ctypes.c_int,
            np.ctypeslib.ndpointer(np.float64, ndim=2, flags="C_CONTIGUOUS"),
            np.ctypeslib.ndpointer(np.float64, ndim=1, flags="C_CONTIGUOUS"),
            np.ctypeslib.ndpointer(np.float64, shape=(3,), flags="C_CONTIGUOUS"),
            ctypes.c_int,
            ctypes.c_double,
            np.ctypeslib.ndpointer(np.float64, ndim=1, flags="C_CONTIGUOUS"),
        ]
        probe.restype = ctypes.c_int
        data = np.asarray(phases, dtype=float)
        values = np.zeros(len(data))
        for phase, value in (changes or {}).items():
            values[phase] = value
        size = round((data[:, 0].sum() + smooth) * 8000) + 1
        volume = np.empty(size)
        result = probe(
            alpha,
            q_min,
            smooth,
            len(data),
            data,
            values,
            np.asarray(ramp, dtype=float),
            size,
            chunk,
            volume,
        )
        nominal = sum(dt * (v + 0.5 * dt * a) for dt, v, a, _ in data)
        self.assertEqual(result, 0)
        self.assertAlmostEqual(volume[-1], nominal, places=10)
        return volume

    def test_continuous_alpha_within_a_move(self):
        # A symmetric smoothing window preserves a linear position function.
        # Leave one half-window around each clamp out of this comparison.
        for q in (0.75, 16.0):
            phases = [(0.05, q, 0, 1), (0.2, q, 0, 1), (0.05, q, 0, 1)]
            actual = self.log_profile(
                phases, alpha=0.9, ramp=(0.3, 0.05 * q, 0.25 * q), chunk=0.007
            )
            t = np.arange(len(actual)) / 8000
            alpha = 0.3 + 0.6 * np.clip((t - 0.05) / 0.2, 0, 1)
            expected = q * t + alpha * (q if q <= 1 else 1 + math.log(q))
            keep = (
                (t > 0.01)
                & (t < 0.29)
                & (abs(t - 0.05) > 0.01)
                & (abs(t - 0.25) > 0.01)
            )
            np.testing.assert_allclose(actual[keep], expected[keep], rtol=0, atol=1e-10)

    def test_continuous_alpha_during_acceleration(self):
        # For q(t) = 0.1 + 2.4 t, V(0.25) = 0.1 mm^3, alpha = 6 V.
        # Triangular smoothing of a cubic P gives P + half_window^2 P''/12.
        actual = self.log_profile(
            [(0.25, 0.1, 2.4, 1)], smooth=0.04, alpha=0.6, ramp=(0, 0, 0.1)
        )
        t = np.arange(161, 1840) / 8000
        q = 0.1 + 2.4 * t
        v = t * (0.1 + 1.2 * t)
        expected = v * (1 + 6 * q) + 0.02**2 / 12 * 2.4 * (1 + 18 * q)
        np.testing.assert_allclose(actual[161:1840], expected, rtol=0, atol=1e-10)

    def test_alpha_change_smoothed_across_moves(self):
        # A step at constant Q becomes the integral of the triangular kernel.
        for q in (0.75, 16.0):
            phases = [(0.025, 0, 0, 0), (0.1, q, 0, 1), (0.1, q, 0, 1)]
            fixed = self.log_profile(phases, smooth=0.040)
            changed = self.log_profile(phases, smooth=0.040, changes={2: 0.5})
            scale = q if q <= 1 else 1 + math.log(q)
            delta = (0.5 - 0.462) * scale
            for offset, weight in (
                (-160, 0),
                (-80, 0.125),
                (0, 0.5),
                (80, 0.875),
                (160, 1),
                (400, 1),
            ):
                i = 1000 + offset
                self.assertAlmostEqual(changed[i] - fixed[i], delta * weight)

    def test_many_alpha_changes_in_one_window_and_across_flushes(self):
        # Compare queued changes with batches that discard obsolete history.
        phases = [(0.03, 0, 0, 0)] + [(0.005, 8, 0, 1)] * 120
        changes = {i: (0.5 if i % 2 else 0.4) for i in range(1, len(phases))}
        baseline = self.log_profile(phases, smooth=0.04, alpha=0.45)
        changed = self.log_profile(phases, smooth=0.04, changes=changes)
        # Each half-window spans two full cycles at mean alpha=0.45.
        np.testing.assert_allclose(
            changed[400:4800], baseline[400:4800], atol=1e-10, rtol=0
        )
        for chunk in (0.0017, 0.017, 0.095):
            actual = self.log_profile(phases, chunk=chunk, smooth=0.04, changes=changes)
            np.testing.assert_allclose(actual, changed, atol=1e-10, rtol=0)

    def test_last_alpha_at_same_move_boundary_wins(self):
        phases = [(0.025, 0, 0, 0), (0.080, 12, 0, 1), (0.080, 12, 0, 1)]
        expected = self.log_profile(phases, changes={2: 0.3})
        phases.insert(2, (0.0, 0, 0, 0))
        actual = self.log_profile(phases, changes={2: 0.8, 3: 0.3})
        np.testing.assert_array_equal(actual, expected)

    def test_log_low_flow(self):
        phases = [
            (0.02, 0, 0, 0),
            (0.05, 0, 40, 1),
            (0.03, 2, 0, 1),
            (0.05, 2, -40, 1),
        ]
        for alpha in (0.462, 0.25):
            volume = self.log_profile(phases, alpha=alpha, q_min=2.5)
            rate = np.gradient(volume, 1 / 8000)
            cap = alpha / 2.5
            self.assertAlmostEqual(rate[360], 1 + cap * 40)
            self.assertAlmostEqual(rate[1000], 1 - cap * 40)
            self.assertAlmostEqual(volume[680], 0.08 + 2 * cap)
            self.assertAlmostEqual(volume[-1], 0.16)

    def test_log_target(self):
        for q_min in (0.7, 1.0, 2.5):
            for smooth in (0.015, 0.030, 0.040):
                with self.subTest(q_min=q_min, smooth=smooth):
                    self.check_log_target(q_min, smooth)

    def check_log_target(self, q_min, smooth):
        # Integrate nominal position + B over both sides of each ramp and knee.
        h = smooth / 2
        phases = [
            (0.02, 0, 0, 0),
            (0.05, 0, 320, 1),
            (0.1, 16, 0, 1),
            (0.05, 16, -320, 1),
            (0.05, 0, 0, 0),
        ]
        volume = self.log_profile(phases, q_min=q_min, smooth=smooth)
        for i in range(0, 1921, 11):
            t = i / 8000
            want = start = base = 0.0
            for dt, v, a, eligible in phases:
                lo, hi = max(start, t - h), min(start + dt, t + h)
                if lo < hi:

                    def weighted(s):
                        elapsed = s - start
                        nominal = base + elapsed * (v + 0.5 * a * elapsed)
                        q = v + a * elapsed
                        b = 0.462 * (
                            q / q_min if q <= q_min else 1 + math.log(q / q_min)
                        )
                        return (nominal + eligible * b) * (h - abs(s - t)) / h**2

                    points = [t] + ([start + (q_min - v) / a] if a else [])
                    want += quad(weighted, lo, hi, points=points, epsabs=1e-12)[0]
                start += dt
                base += dt * (v + 0.5 * dt * a)
            self.assertAlmostEqual(volume[i], want, delta=1e-6)

    def test_unlimited_log_step(self):
        # At a step exactly half the stock and a triangle's first moment
        # contribute to position. Check both edges, including >100 mm³/s.
        h = 0.0075
        for q_min in (0.7, 1.0, 2.5):
            for q in (0.0, q_min - 0.01, q_min, q_min + 0.01, 4.0, 16.0, 40.0):
                volume = self.log_profile(
                    [(0.02, 0, 0, 0), (0.1, q, 0, 1)], q_min=q_min
                )
                b = 0.462 * (q / q_min if q <= q_min else 1 + math.log(q / q_min))
                self.assertAlmostEqual(volume[160], q * h / 6 + b / 2)
                self.assertAlmostEqual(volume[960], q * (0.1 - h / 6) + b / 2)
                if q == 16:
                    speed = np.diff(volume) * 8000
                    # Mean speed in the first sample following the step.
                    r = 1 / (8000 * h)
                    expected = q * (0.5 + r / 2 - r * r / 6) + b / h * (1 - r / 2)
                    self.assertAlmostEqual(speed[160], expected, places=6)
                    self.assertAlmostEqual(speed[960], q - expected, places=6)
                    self.assertGreater(speed.max(), 100.0)
                    self.assertLess(speed.min(), -100.0)
                    self.assertGreater(max(abs(np.diff(speed))) * 8000, 6000.0)

    def test_smoothing_short_pulse(self):
        # The complete pulse is shorter than one 8 kHz sampling interval.
        h, center, width = 0.0075, 0.025, 0.00005
        peak, slope, k = 0.35, 7000.0, 0.462
        pos = self.log_profile(
            [
                (center - width, 0, 0, 0),
                (width, 0, slope, 1),
                (width, peak, -slope, 1),
            ],
            alpha=k,
            q_min=1.0,
        )
        for side in (-1, 1):
            i = round((center + side * h / 2) * 8000)
            want = peak * width * (h / 2 - side * k) / h**2
            self.assertAlmostEqual((pos[i + 1] - pos[i - 1]) * 4000, want, places=8)

    def test_unlimited_e_only(self):
        phases = [
            (0.025, 0, 0, 0),
            (1, 150, 0, 0),
            (2, -150, 0, 0),
        ]
        pos = self.log_profile(phases)
        speed = np.diff(pos) * 8000
        self.assertAlmostEqual(speed.min(), -150, places=7)
        self.assertAlmostEqual(speed.max(), 150, places=7)
        self.assertAlmostEqual(pos[-1], -150.0)
        self.assertAlmostEqual(speed[-1], 0)
        self.assertGreater(max(abs(np.diff(speed))) * 8000, 35000)
        np.testing.assert_array_equal(pos, self.log_profile(phases, alpha=0.1))

    def test_trident_retract(self):
        area = math.pi * 0.875**2
        speed = 40 * area
        ramp = speed / 9600
        phases = [
            (0.02, 0, 0, 0),
            (ramp, 0, -9600, 0),
            (1.5 / 40 - ramp, -speed, 0, 0),
            (ramp, -speed, 9600, 0),
        ]
        pos = self.log_profile(phases, chunk=0.0097)
        self.assertAlmostEqual(-pos[-1] / area, 1.5, places=9)
        self.assertGreater(max(abs(np.diff(pos, n=2))) * 8000**2, 6000)
        self.assertLessEqual(max(abs(np.diff(pos, n=2))) * 8000**2, 9600.001)

    def test_chunked_flush_and_idle_gap(self):
        phases = [
            (0.025, 0, 0, 0),
            (0.05, 0, 320, 1),
            (0.25, 16, 0, 1),
            (0.05, 16, -320, 1),
            (0.007, 0, 0, 0),
            (0.05, 0, 320, 1),
            (0.25, 16, 0, 1),
            (0.05, 16, -320, 1),
            (1.2, 0, 0, 0),
            (0.04, -75, 0, 0),
        ]
        pos = self.log_profile(phases)
        for chunk in (0.00317, 0.05192, 0.24):
            chunked = self.log_profile(phases, chunk)
            np.testing.assert_allclose(chunked, pos, atol=1e-10, rtol=0)
        stop = slice(round(0.32 * 8000), round(0.382 * 8000))
        self.assertTrue(np.any(np.diff(pos[stop]) < 0))
        self.assertAlmostEqual(pos[8000] - pos[-1], 3.0)

    def test_switch_preserves_fractional_step_and_queue_cursor(self):
        self.assertEqual(self.probe.switch_back(), 1)

    def test_below_threshold_matches_native_klipper(self):
        compare = self.probe.compare_linear
        compare.argtypes = [ctypes.c_double, ctypes.c_double]
        compare.restype = ctypes.c_double
        for k in (0.04, 0.08, 0.10, 0.20):
            for smooth in (0.005, 0.015, 0.04):
                with self.subTest(k=k, smooth=smooth):
                    self.assertLess(compare(k, smooth), 1e-10)
