# SPDX-License-Identifier: MIT
"""Logarithmic pressure advance for Klippy extruder kinematics."""

import math
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

from .build import LIB, check_headers
from .calibration import Calibration

LOG_Q_MIN = 1.0  # mm³/s
MAX_SMOOTH_TIME = 0.2  # s, full width of the triangular window.


class LogAdvance(NamedTuple):
    alpha: float
    q_min: float = LOG_Q_MIN

    @property
    def k_max(self):
        return self.alpha / self.q_min

    @classmethod
    def from_command(cls, gcmd, default_q_min=LOG_Q_MIN):
        alpha = gcmd.get_float("ALPHA", None)
        if alpha is None or not math.isfinite(alpha) or alpha < 0:
            raise gcmd.error("Expected finite ALPHA >= 0")
        q_min = gcmd.get_float("Q_MIN", default_q_min)
        if q_min is None or not math.isfinite(q_min) or q_min <= 0:
            raise gcmd.error("Expected finite Q_MIN > 0 in mm^3/s")
        law = cls(alpha, q_min)
        if alpha and not 0 < law.k_max < math.inf:
            raise gcmd.error("Expected finite positive ALPHA / Q_MIN")
        return law


@lru_cache(maxsize=1)
def _library(ffi):
    ffi.cdef(
        """
        struct stepper_kinematics *flow_log_position_alloc(double, double,
                                                           double, double);
        int flow_init_ramp(struct stepper_kinematics *, double, double, double);
        double flow_ramp_alpha(struct stepper_kinematics *, double);
        int flow_reserve_alpha(struct stepper_kinematics *);
        int flow_set_alpha(struct stepper_kinematics *, double, double);
        void flow_transfer(struct stepper_kinematics *,
                           const struct stepper_kinematics *);
        void flow_free(struct stepper_kinematics *);
        """,
        override=True,
    )
    lib = ffi.dlopen(str(LIB))
    # Fail on a stale library at connect time, before the first move.
    lib.flow_log_position_alloc
    lib.flow_init_ramp
    lib.flow_ramp_alpha
    lib.flow_reserve_alpha
    lib.flow_set_alpha
    lib.flow_transfer
    lib.flow_free
    return lib


class FlowAdvance:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.name = config.get("extruder", "extruder")
        self.default_smooth_time = config.getfloat(
            "smooth_time", above=0.0, maxval=MAX_SMOOTH_TIME
        )
        self.default_q_min = config.getfloat("q_min", LOG_Q_MIN, above=0.0)
        if not all(map(math.isfinite, (self.default_smooth_time, self.default_q_min))):
            raise config.error("Non-finite nonlinear_pa coefficient")
        self.active = None
        self.ramp_active = False
        self.law = LogAdvance(0.0, self.default_q_min)
        self.smooth_time = self.default_smooth_time
        self.printer.register_event_handler("klippy:connect", self._connect)
        self.printer.lookup_object("gcode").register_command(
            "SET_NONLINEAR_PA",
            self.command,
            desc="Set ALPHA=mm^3 [Q_MIN=mm^3/s] [SMOOTH_TIME=seconds]. "
            "ALPHA=0 restores stock PA. Omit parameters to show status.",
        )
        self.calibration = Calibration(self)

    def _connect(self):
        import chelper

        self.extruder = self.printer.lookup_object(self.name)
        self.drive = self.extruder.extruder_stepper
        if self.drive is None:
            raise self.printer.config_error("nonlinear_pa needs an extruder stepper")
        self.toolhead = self.printer.lookup_object("toolhead")
        self.queuing = self.printer.lookup_object("motion_queuing")
        try:
            check_headers(Path(chelper.__file__).resolve().parent)
            self.ffi, _ = chelper.get_ffi()
            self.lib = _library(self.ffi)
        except (ValueError, OSError, AttributeError) as exc:
            raise self.printer.config_error("nonlinear_pa: %s" % exc) from exc

    def _check_ownership(self):
        stepper = self.drive.stepper
        native = self.drive.sk_extruder
        current = native if self.active is None else self.active
        if (
            stepper.get_stepper_kinematics() != current
            or stepper.get_trapq() != self.extruder.get_trapq()
        ):
            raise self.printer.command_error(
                "Another module owns the extruder or its queue"
            )
        return current

    def _switch(self, law, smooth_time, ramp=None):
        current = self._check_ownership()
        new = self.drive.sk_extruder
        if law.alpha:
            raw = self.lib.flow_log_position_alloc(
                self.extruder.filament_area, smooth_time, *law
            )
            if raw == self.ffi.NULL:
                raise self.printer.command_error("Cannot allocate nonlinear_pa solver")
            new = self.ffi.gc(raw, self.lib.flow_free)
            if ramp is not None and not self.lib.flow_init_ramp(new, *ramp):
                raise self.printer.command_error("Invalid NPA calibration ramp")
        self.toolhead.flush_step_generation()
        self.lib.flow_transfer(new, current)
        self.drive.stepper.set_stepper_kinematics(new)
        self.active = new if law.alpha else None
        self.ramp_active = ramp is not None
        self.law = law
        self.smooth_time = smooth_time
        self.queuing.check_step_generation_scan_windows()

    def start_ramp(self, gcmd):
        law = LogAdvance.from_command(gcmd)
        low = gcmd.get_float("ALPHA_MIN")
        smooth = gcmd.get_float("SMOOTH_TIME")
        e0, e1 = gcmd.get_float("E0"), gcmd.get_float("E1")
        if not (
            0 <= low < law.alpha
            and 0 < smooth <= MAX_SMOOTH_TIME
            and 0 < e0 < e1 < math.inf
        ):
            raise gcmd.error("Invalid NPA calibration ramp")
        # Use the nominal end of the last queued move, including any prime
        # from PRINT_START, regardless of the G-code E origin.
        e = self.toolhead.get_position()[3]
        self._switch(law, smooth, (low, e + e0, e + e1))

    def _current_law(self):
        if not self.ramp_active:
            return self.law
        e = self.toolhead.get_position()[3]
        return LogAdvance(self.lib.flow_ramp_alpha(self.active, e), self.law.q_min)

    def _update_alpha(self, law):
        solver = self._check_ownership()
        if not self.lib.flow_reserve_alpha(solver):
            raise self.printer.command_error(
                "Cannot allocate nonlinear_pa ALPHA change"
            )

        def apply(print_time):
            if not self.lib.flow_set_alpha(solver, print_time, law.alpha):
                raise RuntimeError("Invalid nonlinear_pa ALPHA schedule")

        # Klipper supplies the end time of the last move before the command.
        self.toolhead.register_lookahead_callback(apply)
        self.law = law

    def get_status(self, eventtime):
        law = self._current_law()
        return dict(
            model="log",
            supports_alpha_only=True,
            supports_smooth_time=True,
            supports_q_min=True,
            enabled=self.active is not None,
            extruder=self.name,
            alpha=law.alpha,
            q_min=law.q_min,
            k_max=law.k_max,
            smooth_time=self.smooth_time,
        )

    def command(self, gcmd):
        keys = set(gcmd.get_command_parameters())
        unknown = keys - {"ALPHA", "Q_MIN", "SMOOTH_TIME"}
        if unknown:
            raise gcmd.error(
                "Unsupported nonlinear_pa parameter: " + sorted(unknown)[0]
            )
        if keys:
            law = LogAdvance.from_command(gcmd, self.law.q_min)
            smooth = gcmd.get_float("SMOOTH_TIME", self.smooth_time)
            if not 0.0 < smooth <= MAX_SMOOTH_TIME:
                raise gcmd.error("Expected 0 < SMOOTH_TIME <= %g s" % MAX_SMOOTH_TIME)
            if not law.alpha:
                if self.active is not None:
                    self._switch(
                        LogAdvance(0.0, self.default_q_min), self.default_smooth_time
                    )
            elif self.active is None:
                self._switch(law, smooth)
            elif self.ramp_active:
                raise gcmd.error("Cannot change ALPHA during the calibration ramp")
            elif law.q_min != self.law.q_min or smooth != self.smooth_time:
                raise gcmd.error("Set ALPHA=0 before changing Q_MIN or SMOOTH_TIME")
            elif law.alpha != self.law.alpha:
                self._update_alpha(law)
            # A calibration SD file sets ALPHA once per layer. Keep console
            # queries available without broadcasting hundreds of updates.
            if (
                self.calibration.restore
                and self.printer.lookup_object("virtual_sdcard").is_cmd_from_sd()
            ):
                return

        info = "nonlinear_pa extruder=%s model=log enabled=%d stock_pa=%.6f" % (
            self.name,
            self.active is not None,
            self.drive.pressure_advance,
        )
        law = self._current_law()
        info += " alpha=%s q_min=%s k_max=%.12g" % (law.alpha, law.q_min, law.k_max)
        gcmd.respond_info("%s smooth_time=%s" % (info, self.smooth_time))


def load_config(config):
    return FlowAdvance(config)
