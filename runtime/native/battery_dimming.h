/* Match the original black dimming plane's animated coverage. */
#ifndef OPENTE3_BATTERY_DIMMING_H
#define OPENTE3_BATTERY_DIMMING_H
#include <stdint.h>
static unsigned battery_dimming_level(uint32_t color, double alpha)
{
    if (!(alpha >= 0.0)) return 255;
    if (alpha > 1.0) alpha = 1.0;
    return (unsigned)(255.0 - (double)(color >> 24) * alpha + 0.5);
}
#endif
