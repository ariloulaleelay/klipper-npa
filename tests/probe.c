// SPDX-License-Identifier: MIT
// Probe the logarithmic position callback against Klipper's own kinematics.
#include <string.h>
#include "kin_extruder.c"
#include "../nonlinear_pa/nonlinear_pa.c"

double move_get_distance(struct move *m, double t)
{
    return t*(m->start_v+t*m->half_accel);
}

// Switching must preserve fractional steps and the queue cursor while
// leaving each solver's smoothing window and callback intact.
int
switch_back(void)
{
    struct stepper_kinematics native = {
        .commanded_pos = 15.7003, .last_flush_time = 1.1, .last_move_time = 1.2,
    };
    struct stepper_kinematics *sk = flow_log_position_alloc(2.4, .04, .462, 1.);
    if (!sk)
        return 0;
    flow_transfer(sk, &native);
    int ok = sk->gen_steps_pre_active == .02 && sk->calc_position_cb != NULL;
    sk->commanded_pos += 2.;
    sk->last_flush_time += 1.;
    sk->last_move_time += 1.;
    flow_transfer(&native, sk);
    flow_free(sk);
    return ok && native.commanded_pos == 15.7003 + 2.
        && native.last_flush_time == 1.1 + 1. && native.last_move_time == 1.2 + 1.
        && !native.gen_steps_pre_active && !native.calc_position_cb;
}

// Keep the entire move below q_min so the logarithmic law reduces to K*v.
double
compare_linear(double k, double smooth)
{
    struct stepper_kinematics *native = extruder_stepper_alloc();
    extruder_set_pressure_advance(native, 0., k, smooth);
    struct stepper_kinematics *sk = flow_log_position_alloc(2.4, smooth, 20.*k, 20.);
    if (!sk) {
        extruder_stepper_free(native);
        return INFINITY;
    }
    const double phases[][4] = {
        {1., 0., 0., 0.}, {.1, 7., 0., 1.}, {.05, 7., -136., 1.},
        {.0002, .2, 0., 1.}, {.05, .2, 136., 1.}, {.1, 7., 0., 1.},
        {.002, 0., 0., 0.}, {.05, -20., 0., 0.}, {.002, 0., 0., 0.},
        {.05, 20., 0., 0.}, {.01, 4., 0., 1.}, {1., 0., 0., 0.}
    };
    enum { N = sizeof(phases)/sizeof(*phases) };
    struct move moves[N] = {0};
    struct list_head head;
    list_init(&head);
    double time = 0., e = 0., worst = 0.;
    for (int i=0; i<N; ++i) {
        struct move *m = &moves[i];
        list_add_tail(&m->node, &head);
        m->print_time = time;
        m->start_pos.x = e;
        m->move_t = phases[i][0];
        m->start_v = phases[i][1];
        m->half_accel = .5*phases[i][2];
        m->axes_r.y = phases[i][3];
        time += m->move_t;
        e += move_get_distance(m, m->move_t);
    }
    for (int i=1; i<N-1; ++i) {
        struct move *m = &moves[i];
        for (int j=0; j<=1000; j++) {
            double t = m->move_t * (j / 1000.);
            double err = sk->calc_position_cb(sk, m, t)
                         - native->calc_position_cb(native, m, t);
            worst = isfinite(err) ? fmax(worst, fabs(err)) : INFINITY;
        }
    }
    struct move dummy = {.start_pos.x=37., .move_t=1000.};
    if (sk->calc_position_cb(sk, &dummy, 500.) != 37.)
        worst = INFINITY;
    flow_free(sk);
    extruder_stepper_free(native);
    return worst;
}

// Each phase is duration, initial volume rate, acceleration, PA eligibility.
// Query positions backwards within each simulated flush at 8 kHz.
int
log_profile(double alpha, double q_min, double smooth, int n,
            const double phases[][4], const double changes[], const double ramp[3],
            int count, double chunk, double result[])
{
    const double area = 2.4, origin = 123., e0 = 7.;
    struct stepper_kinematics *sk =
        flow_log_position_alloc(area, smooth, alpha, q_min);
    if (!sk || (ramp[2] > ramp[1]
                && !flow_init_ramp(sk, ramp[0], e0+ramp[1]/area, e0+ramp[2]/area))
        || sk->gen_steps_pre_active != smooth*.5
        || sk->gen_steps_post_active != smooth*.5) {
        flow_free(sk);
        return -1;
    }
    struct trapq tq = {0};
    sk->tq = &tq;
    list_init(&tq.moves);
    struct move moves[n+2];
    memset(moves, 0, sizeof(moves));
    struct move *head = moves, *tail = moves+n+1;
    list_add_tail(&head->node, &tq.moves);
    head->start_pos.x = e0;
    head->move_t = 1.;
    double time = origin, e = e0;
    for (int i = 0; i < n; ++i) {
        struct move *m = moves+i+1;
        list_add_tail(&m->node, &tq.moves);
        m->print_time = time;
        m->move_t = phases[i][0];
        m->start_pos.x = e;
        m->start_v = phases[i][1] / area;
        m->half_accel = .5*phases[i][2] / area;
        m->axes_r.x = m->start_v || m->half_accel;
        m->axes_r.y = phases[i][3];
        time += m->move_t;
        e += move_get_distance(m, m->move_t);
    }
    list_add_tail(&tail->node, &tq.moves);
    tail->start_pos.x = e;
    tail->print_time = time;
    tail->move_t = 1.;
    int from = 0, next = 0;
    for (double until = origin+chunk; from < count; until += chunk) {
        int ready = next;
        while (ready < n && moves[ready+1].print_time <= until + smooth*.5) {
            if (changes[ready] && !flow_reserve_alpha(sk)) {
                flow_free(sk);
                return -3;
            }
            ++ready;
        }
        while (next < ready) {
            double start = moves[next+1].print_time;
            if (changes[next] && !flow_set_alpha(sk, start, changes[next])) {
                flow_free(sk);
                return -2;
            }
            ++next;
        }
        struct move *first = list_next_entry(head, node);
        int to = (int)fmin(count-1, floor((until-origin)*8000.));
        struct move *m = tail;
        for (int i = to; i >= from; --i) {
            double t = origin+i/8000.;
            while (m != first && m->print_time > t)
                m = list_prev_entry(m, node);
            result[i] = area*(sk->calc_position_cb(sk, m, t-m->print_time) - e0);
        }
        from = to+1;
        sk->last_flush_time = until;
        while (first != tail && first->print_time + first->move_t
               <= until-sk->gen_steps_post_active) {
            list_del(&first->node);
            first = list_next_entry(head, node);
        }
    }
    flow_free(sk);
    return 0;
}
