#ifndef OPENTE3_NEXUS_CANVAS_POLICY_H
#define OPENTE3_NEXUS_CANVAS_POLICY_H

#include <stdint.h>

/* Ignore brief SD-sized transition surfaces while an HD menu is selected.
 * A real SD menu is accepted after remaining stable for this interval. */
#define OTV_LOWRES_HANDOVER_NS UINT64_C(1250000000)

struct otv_canvas_handover {
    uint32_t pending_root;
    uint64_t pending_since_ns;
};

static inline int otv_canvas_accept(uint32_t current_width, uint32_t current_height,
                                   uint32_t next_width, uint32_t next_height,
                                   uint32_t next_root, uint64_t now_ns,
                                   struct otv_canvas_handover *state)
{
    if (!state || !next_root) return 0;
    if (next_width == 1280 && next_height == 720) {
        state->pending_root = 0;
        state->pending_since_ns = 0;
        return 1;
    }
    if (next_width != 720 || next_height != 480 ||
        current_width != 1280 || current_height != 720) {
        state->pending_root = 0;
        state->pending_since_ns = 0;
        return 1;
    }
    if (state->pending_root != next_root) {
        state->pending_root = next_root;
        state->pending_since_ns = now_ns;
        return 0;
    }
    if (now_ns < state->pending_since_ns ||
        now_ns - state->pending_since_ns < OTV_LOWRES_HANDOVER_NS)
        return 0;
    state->pending_root = 0;
    state->pending_since_ns = 0;
    return 1;
}

#endif
