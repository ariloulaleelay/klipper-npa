// SPDX-License-Identifier: MIT
// Logarithmic pressure advance. Smooth the corrected filament position once.
#include <math.h>
#include <stddef.h>  // offsetof in Klipper's list macros
#include <stdlib.h>
#include "itersolve.h"
#include "trapq.h"

struct log_advance {
    struct stepper_kinematics sk;
    double area, half;  // Filament area (mm^2), half the smoothing window (s).
    double alpha, q_min, k_max;
};

// B(q) in mm^3 is the integral of alpha / max(q, q_min) from 0 to q.
static double
advance_volume(const struct log_advance *pa, double q)
{
    if (q <= pa->q_min)
        return pa->k_max * q;
    return pa->alpha * (1. + log(q / pa->q_min));
}

static double
weighted_position(const struct log_advance *pa, const struct move *m,
                  double base, double centre, double t)
{
    double v = m->start_v + t*m->half_accel;
    double pos = base + t*v;
    // Klipper marks printing moves in axes_r.y. Include the nominal
    // position of retracts and primes, but never add B to these moves.
    if (m->axes_r.y) {
        v += t*m->half_accel;
        pos += advance_volume(pa, v*pa->area) / pa->area;
    }
    return pos * (pa->half - fabs(t-centre));
}

// Integrate one side of the triangular window within a single Klipper move.
// A linear flow ramp can cross q_min only once, in either direction.
static double
integrate_half(const struct log_advance *pa, const struct move *m,
               double base, double centre, double lo, double hi)
{
    if (lo >= hi)
        return 0.;
    int ramp = m->axes_r.y && m->half_accel;
    double knee = ramp ? (pa->q_min/pa->area - m->start_v) / (2.*m->half_accel)
                       : hi;
    double total = 0.;
    while (lo < hi) {
        double end = lo < knee && knee < hi ? knee : hi;
        double mid = (lo+end)*.5, d = (end-lo)*.5;
        double q = (m->start_v + 2.*m->half_accel*mid)*pa->area;
        int curved = ramp && q > pa->q_min;
        // Two Gauss points integrate the cubic part exactly. Use four on
        // logarithmic intervals and keep their endpoint ratio at most 5:3.
        if (curved) {
            double slope = 2.*fabs(m->half_accel)*pa->area;
            while (slope*d > .25*q && lo < mid && mid < end) {
                end = mid;
                mid = (lo+end)*.5;
                d = (end-lo)*.5;
                q = (m->start_v + 2.*m->half_accel*mid)*pa->area;
            }
        }
        double off = d * (curved ? .3399810435848563 : 1./sqrt(3.));
        double pair = weighted_position(pa, m, base, centre, mid-off)
                      + weighted_position(pa, m, base, centre, mid+off);
        if (curved) {
            off = d * .8611363115940526;
            double outer = weighted_position(pa, m, base, centre, mid-off)
                           + weighted_position(pa, m, base, centre, mid+off);
            pair = .6521451548625461*pair + .3478548451374539*outer;
        }
        total += d * pair;
        lo = end;
    }
    return total;
}

static double
smoothed_position(struct stepper_kinematics *sk, struct move *m, double t)
{
    const struct log_advance *pa = (struct log_advance *)sk;
    double h = pa->half, base = m->start_pos.x, total = 0.;
    if (!m->node.next)
        return base + t*(m->start_v + t*m->half_accel);
    // Keep all times relative to the start of the move being integrated
    // and all positions relative to the original move's starting position.
    while (t < h) {
        m = list_prev_entry(m, node);
        t += m->move_t;
    }
    for (;;) {
        double lo = fmax(0., t-h), hi = fmin(m->move_t, t+h);
        double b = m->start_pos.x - base;
        total += integrate_half(pa, m, b, t, lo, fmin(t, hi));
        total += integrate_half(pa, m, b, t, fmax(t, lo), hi);
        if (t+h <= m->move_t)
            break;
        t -= m->move_t;
        m = list_next_entry(m, node);
    }
    return base + total / (h*h);
}

struct stepper_kinematics *
flow_log_position_alloc(double area, double smooth, double alpha, double q_min)
{
    if (!(isfinite(area) && area > 0. && smooth > 0. && smooth <= .2
          && isfinite(q_min) && q_min > 0. && isfinite(alpha) && alpha > 0.))
        return NULL;
    double k_max = alpha / q_min;
    if (!(isfinite(k_max) && k_max > 0.))
        return NULL;
    struct log_advance *pa = calloc(1, sizeof(*pa));
    if (!pa)
        return NULL;
    pa->area = area;
    pa->half = smooth*.5;
    pa->alpha = alpha;
    pa->q_min = q_min;
    pa->k_max = k_max;
    pa->sk.active_flags = AF_X;
    pa->sk.calc_position_cb = smoothed_position;
    pa->sk.gen_steps_pre_active = pa->sk.gen_steps_post_active = pa->half;
    return &pa->sk;
}

void
flow_transfer(struct stepper_kinematics *dst, const struct stepper_kinematics *src)
{
    dst->commanded_pos = src->commanded_pos;
    dst->last_flush_time = src->last_flush_time;
    dst->last_move_time = src->last_move_time;
}

void
flow_free(struct stepper_kinematics *sk)
{
    free(sk);
}
