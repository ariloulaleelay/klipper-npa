# SPDX-License-Identifier: MIT
"""Logarithmic pressure advance for Klippy extruder kinematics."""

import math
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

from .build import LIB, check_headers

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
        if alpha is None or not math.isfinite(alpha) or alpha <= 0:
            raise gcmd.error("Expected finite ALPHA > 0")
        q_min = gcmd.get_float("Q_MIN", default_q_min)
        if q_min is None or not math.isfinite(q_min) or q_min <= 0:
            raise gcmd.error("Expected finite Q_MIN > 0 in mm^3/s")
        law = cls(alpha, q_min)
        if not 0 < law.k_max < math.inf:
            raise gcmd.error("Expected finite positive ALPHA / Q_MIN")
        return law


@lru_cache(maxsize=1)
def _library(ffi):
    ffi.cdef(
        """
        struct stepper_kinematics *flow_log_position_alloc(double, double,
                                                           double, double);
        void flow_transfer(struct stepper_kinematics *,
                           const struct stepper_kinematics *);
        void flow_free(struct stepper_kinematics *);
        """,
        override=True,
    )
    lib = ffi.dlopen(str(LIB))
    # Fail on a stale library at connect time, before the first move.
    lib.flow_log_position_alloc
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
        self.law = None
        self.smooth_time = self.default_smooth_time
        self.printer.register_event_handler("klippy:connect", self._connect)
        self.printer.lookup_object("gcode").register_command(
            "SET_NONLINEAR_PA",
            self.command,
            desc="Enable NPA with ENABLE=1 ALPHA=mm^3 [Q_MIN=mm^3/s] "
            "[SMOOTH_TIME=seconds]. Use ENABLE=0 to disable.",
        )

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

    def _switch(self, law, smooth_time):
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
        new = native
        if law is not None:
            raw = self.lib.flow_log_position_alloc(
                self.extruder.filament_area, smooth_time, *law
            )
            if raw == self.ffi.NULL:
                raise self.printer.command_error("Cannot allocate nonlinear_pa solver")
            new = self.ffi.gc(raw, self.lib.flow_free)
        self.toolhead.flush_step_generation()
        self.lib.flow_transfer(new, current)
        stepper.set_stepper_kinematics(new)
        self.active = new if law is not None else None
        self.law = (
            law if law is not None else self.law._replace(q_min=self.default_q_min)
        )
        self.smooth_time = smooth_time
        self.queuing.check_step_generation_scan_windows()

    def get_status(self, eventtime):
        return dict(
            model="log",
            supports_alpha_only=True,
            supports_smooth_time=True,
            supports_q_min=True,
            enabled=self.active is not None,
            extruder=self.name,
            alpha=self.law.alpha if self.law else None,
            q_min=self.law.q_min if self.law else self.default_q_min,
            k_max=self.law.k_max if self.law else None,
            smooth_time=self.smooth_time,
        )

    def command(self, gcmd):
        keys = set(gcmd.get_command_parameters())
        unknown = keys - {"ENABLE", "ALPHA", "Q_MIN", "SMOOTH_TIME"}
        if unknown:
            raise gcmd.error(
                "Unsupported nonlinear_pa parameter: " + sorted(unknown)[0]
            )
        if keys:
            enabled = gcmd.get_int("ENABLE", None, minval=0, maxval=1)
            if enabled:
                law = LogAdvance.from_command(gcmd, self.default_q_min)
                smooth = gcmd.get_float("SMOOTH_TIME", self.default_smooth_time)
                if not 0.0 < smooth <= MAX_SMOOTH_TIME:
                    raise gcmd.error(
                        "Expected 0 < SMOOTH_TIME <= %g s" % MAX_SMOOTH_TIME
                    )
                if self.active is None:
                    self._switch(law, smooth)
                elif self.law != law or self.smooth_time != smooth:
                    raise gcmd.error("Disable nonlinear_pa before changing settings")
            elif keys != {"ENABLE"}:
                raise gcmd.error("ALPHA, Q_MIN and SMOOTH_TIME require ENABLE=1")
            elif self.active is not None:
                self._switch(None, self.default_smooth_time)

        info = "nonlinear_pa extruder=%s model=log enabled=%d stock_pa=%.6f" % (
            self.name,
            self.active is not None,
            self.drive.pressure_advance,
        )
        if self.law:
            info += " alpha=%s q_min=%s k_max=%.12g" % (
                self.law.alpha,
                self.law.q_min,
                self.law.k_max,
            )
        gcmd.respond_info("%s smooth_time=%s" % (info, self.smooth_time))


def load_config(config):
    return FlowAdvance(config)
