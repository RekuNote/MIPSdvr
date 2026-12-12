#include <assert.h>
#include "../native/nexus_canvas_policy.h"

int main(void)
{
    struct otv_canvas_handover state = {0};
    const uint64_t base = UINT64_C(10000000000);

    assert(otv_canvas_accept(720, 480, 1280, 720, 7, base, &state));
    assert(state.pending_root == 0);

    /* A short 480-line animation frame must leave the HD menu selected. */
    assert(!otv_canvas_accept(1280, 720, 720, 480, 4, base, &state));
    assert(state.pending_root == 4);
    assert(!otv_canvas_accept(1280, 720, 720, 480, 4,
                              base + OTV_LOWRES_HANDOVER_NS - 1, &state));

    /* Returning to HD cancels the candidate immediately. */
    assert(otv_canvas_accept(1280, 720, 1280, 720, 7,
                             base + OTV_LOWRES_HANDOVER_NS / 2, &state));
    assert(state.pending_root == 0);

    /* A sustained, real SD screen is eventually selected. */
    assert(!otv_canvas_accept(1280, 720, 720, 480, 4,
                              base + OTV_LOWRES_HANDOVER_NS, &state));
    assert(otv_canvas_accept(1280, 720, 720, 480, 4,
                             base + 2 * OTV_LOWRES_HANDOVER_NS, &state));
    assert(state.pending_root == 0);

    /* A different low-resolution surface restarts the stability interval. */
    assert(!otv_canvas_accept(1280, 720, 720, 480, 4,
                              base + 3 * OTV_LOWRES_HANDOVER_NS, &state));
    assert(!otv_canvas_accept(1280, 720, 720, 480, 5,
                              base + 4 * OTV_LOWRES_HANDOVER_NS, &state));
    assert(!otv_canvas_accept(1280, 720, 720, 480, 5,
                              base + 4 * OTV_LOWRES_HANDOVER_NS + 1, &state));
    assert(otv_canvas_accept(1280, 720, 720, 480, 5,
                             base + 5 * OTV_LOWRES_HANDOVER_NS, &state));
    return 0;
}
