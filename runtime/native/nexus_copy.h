#ifndef OPENTE3_NEXUS_COPY_H
#define OPENTE3_NEXUS_COPY_H
#include <stdint.h>
#include <string.h>

/* Exact unscaled ARGB copy. Overlap and clipping use source snapshot semantics. */
static inline void nexus_copy_argb(uint8_t *dst, int dp, int dw, int dh,
    const uint8_t *src, int sp, int sw, int sh, int dx, int dy, int sx, int sy, int w, int h)
{
    int trim;
    if (dx < 0) { trim = -dx; dx = 0; sx += trim; w -= trim; }
    if (sx < 0) { trim = -sx; sx = 0; dx += trim; w -= trim; }
    if (dy < 0) { trim = -dy; dy = 0; sy += trim; h -= trim; }
    if (sy < 0) { trim = -sy; sy = 0; dy += trim; h -= trim; }
    if (w > dw - dx) w = dw - dx;
    if (w > sw - sx) w = sw - sx;
    if (h > dh - dy) h = dh - dy;
    if (h > sh - sy) h = sh - sy;
    if (w <= 0 || h <= 0) return;
    dst += dy * dp + dx * 4;
    src += sy * sp + sx * 4;
    if ((uintptr_t)dst > (uintptr_t)src && (uintptr_t)dst < (uintptr_t)src + (h - 1) * sp + w * 4) {
        for (int y = h - 1; y >= 0; --y)
            memmove(dst + y * dp, src + y * sp, (size_t)w * 4);
    } else {
        for (int y = 0; y < h; ++y)
            memmove(dst + y * dp, src + y * sp, (size_t)w * 4);
    }
}
#endif
