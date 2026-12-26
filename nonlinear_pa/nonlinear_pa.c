// SPDX-License-Identifier: MIT
// Logarithmic pressure advance. Smooth the corrected filament position once.
#include <math.h>
#include <stddef.h>  // offsetof in Klipper's list macros
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include "itersolve.h"
#include "trapq.h"

struct log_params {
    double area, half;  // Filament area (mm^2), half the smoothing window (s).
    double alpha, q_min;
    double low, e0, e1, slope;  // Only for the calibration helix.
};

struct alpha_change {
    double time, alpha;
};

struct log_advance {
    struct stepper_kinematics sk;
    struct log_params initial;
    struct alpha_change *changes;
    size_t count, pending, capacity;
};

// On a constant-pitch helix the nominal filament coordinate is affine in
// height. Both endpoints are at move boundaries (the two outermost stops).
// Use the nominal coordinate, never the PA-corrected motor position.
static inline double
alpha_at(const struct log_params *p, double e)
{
    if (!p->slope || e >= p->e1)
        return p->alpha;
    if (e <= p->e0)
        return p->low;
    return p->low + (e - p->e0)*p->slope;
}

int
flow_init_ramp(struct stepper_kinematics *sk, double low, double e0, double e1)
{
    struct log_advance *pa = (struct log_advance *)sk;
    struct log_params *p = &pa->initial;
    if (pa->pending || pa->count || p->slope || !(low >= 0. && low < p->alpha)
        || !isfinite(e0) || !isfinite(e1) || !(e1 > e0))
        return 0;
    double slope = (p->alpha - low) / (e1 - e0);
    if (!isfinite(slope) || slope <= 0.)
        return 0;
    p->low = low;
    p->e0 = e0;
    p->e1 = e1;
    p->slope = slope;
    return 1;
}

double
flow_ramp_alpha(struct stepper_kinematics *sk, double e)
{
    return alpha_at(&((struct log_advance *)sk)->initial, e);
}

// Count changes up to and including this move's start. The step solver can
// query earlier positions after later ones, even within a single flush.
static size_t
changes_through(const struct log_advance *pa, double time)
{
    size_t lo = 0, hi = pa->count;
    while (lo < hi) {
        size_t mid = lo + (hi - lo) / 2;
        if (pa->changes[mid].time <= time)
            lo = mid + 1;
        else
            hi = mid;
    }
    return lo;
}

// Reserve storage when accepting the G-code, not later in the planner.
// Several commands can be waiting for their move times at once.
int
flow_reserve_alpha(struct stepper_kinematics *sk)
{
    struct log_advance *pa = (struct log_advance *)sk;
    if (pa->initial.slope)
        return 0;
    // Keep the value needed by the left edge of the next smoothing window.
    size_t old = changes_through(pa, sk->last_flush_time - pa->initial.half);
    if (old) {
        pa->initial.alpha = pa->changes[old - 1].alpha;
        pa->count -= old;
        memmove(pa->changes, pa->changes + old, pa->count * sizeof(*pa->changes));
    }
    if (pa->count + pa->pending == pa->capacity) {
        size_t capacity = pa->capacity ? 2 * pa->capacity : 8;
        if (capacity <= pa->capacity || capacity > SIZE_MAX / sizeof(*pa->changes))
            return 0;
        void *changes = realloc(pa->changes, capacity * sizeof(*pa->changes));
        if (!changes)
            return 0;
        pa->changes = changes;
        pa->capacity = capacity;
    }
    pa->pending++;
    return 1;
}

// Called from lookahead, before Klipper generates steps for the new moves.
int
flow_set_alpha(struct stepper_kinematics *sk, double time, double alpha)
{
    struct log_advance *pa = (struct log_advance *)sk;
    double k = alpha / pa->initial.q_min;
    if (!pa->pending || !isfinite(time) || !(alpha > 0. && k > 0. && isfinite(k)))
        return 0;
    pa->pending--;
    if (pa->count) {
        struct alpha_change *last = &pa->changes[pa->count - 1];
        if (time < last->time)
            return 0;
        if (time == last->time) {
            last->alpha = alpha;
            return 1;
        }
    }
    pa->changes[pa->count++] = (struct alpha_change){ time, alpha };
    return 1;
}

// B(q) in mm^3 is the integral of alpha / max(q, q_min) from 0 to q.
static double
advance_volume(const struct log_params *pa, double q, double e)
{
    double alpha = alpha_at(pa, e);
    if (q <= pa->q_min)
        return (alpha / pa->q_min) * q;
    return alpha * (1. + log(q / pa->q_min));
}

static double
weighted_position(const struct log_params *pa, const struct move *m,
                  double base, double centre, double t)
{
    double v = m->start_v + t*m->half_accel;
    double pos = base + t*v;
    // Klipper marks printing moves in axes_r.y. Include the nominal
    // position of retracts and primes, but never add B to these moves.
    if (m->axes_r.y) {
        double e = m->start_pos.x + t*v;
        v += t*m->half_accel;
        pos += advance_volume(pa, v*pa->area, e) / pa->area;
    }
    return pos * (pa->half - fabs(t-centre));
}

// Integrate one side of the triangular window within a single Klipper move.
// A linear flow ramp can cross q_min only once, in either direction.
static double
integrate_half(const struct log_params *pa, const struct move *m,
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
        // Varying alpha during acceleration makes the low-flow integrand
        // quartic. Use four points there and on logarithmic intervals.
        int curved = ramp && (q > pa->q_min || pa->slope);
        if (ramp && q > pa->q_min) {
            // Keep the endpoint ratio at most 5:3.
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
    struct log_params params = pa->initial;
    double h = params.half, base = m->start_pos.x, total = 0.;
    if (!m->node.next)
        return base + t*(m->start_v + t*m->half_accel);
    // Keep all times relative to the start of the move being integrated
    // and all positions relative to the original move's starting position.
    while (t < h) {
        m = list_prev_entry(m, node);
        t += m->move_t;
    }
    for (;;) {
        // A window can straddle multiple ALPHA changes. Apply each before
        // smoothing, so the position stays continuous across the boundary.
        size_t n = changes_through(pa, m->print_time);
        params.alpha = n ? pa->changes[n - 1].alpha : pa->initial.alpha;
        double lo = fmax(0., t-h), hi = fmin(m->move_t, t+h);
        double b = m->start_pos.x - base;
        total += integrate_half(&params, m, b, t, lo, fmin(t, hi));
        total += integrate_half(&params, m, b, t, fmax(t, lo), hi);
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
    pa->initial = (struct log_params){
        .area = area, .half = smooth*.5, .alpha = alpha, .q_min = q_min,
    };
    pa->sk.active_flags = AF_X;
    pa->sk.calc_position_cb = smoothed_position;
    pa->sk.gen_steps_pre_active = pa->sk.gen_steps_post_active = pa->initial.half;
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
    if (sk)
        free(((struct log_advance *)sk)->changes);
    free(sk);
}
