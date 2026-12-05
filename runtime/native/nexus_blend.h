/* Nexus selectors traced in the original HPK BlitSurfaceLocked/FillSurfaceLocked
 * at 0x90e80/0x927ac. Operation 6 supplies two multiply/add terms per channel.
 * HPK distinguishes straight source alpha from an already premultiplied source.
 */
#ifndef OPENTE3_NEXUS_BLEND_H
#define OPENTE3_NEXUS_BLEND_H
#include <stdint.h>

/* These two exact selector combinations are used by the original HPK for
 * straight and premultiplied source-over. Choose once per blit, rather than
 * interpreting eight selectors for every output pixel under MIPS emulation.
 * Unknown rules still use the interpreter below.
 */
static unsigned int nexus_over_mode(const uint32_t *s)
{
    if (s[0x24/4] != 6 || s[0x28/4] != 6 ||
        s[0x2c/4] != 3 || s[0x38/4] != 7 || s[0x3c/4] != 6 ||
        s[0x48/4] != 5 || s[0x4c/4] != 2 ||
        s[0x54/4] != 9 || s[0x58/4] != 6)
        return 0;
    return s[0x30/4] == 5 ? 1 : s[0x30/4] == 2 ? 2 : 0;
}

static unsigned int nexus_round255(unsigned int value)
{
    value += 128;
    return (value + (value >> 8)) >> 8;
}

static uint32_t nexus_over_pixel(uint32_t source, uint32_t background, unsigned int mode)
{
    const unsigned int alpha = source >> 24, inverse = 255 - alpha;
    if (alpha == 255)
        return source;
    if (!source || (!alpha && mode == 1))
        return background;
    uint32_t output = (alpha + nexus_round255((background >> 24) * inverse)) << 24;
    if (mode == 1) {
        /* Red and blue products fit in separate 16-bit lanes. The rounding
         * identity is exact for the full 0..65025 numerator range.
         */
        uint32_t rb = (source & 0x00ff00ff) * alpha +
                      (background & 0x00ff00ff) * inverse + 0x00800080;
        rb = ((rb + ((rb >> 8) & 0x00ff00ff)) >> 8) & 0x00ff00ff;
        unsigned int green = nexus_round255(((source >> 8) & 255) * alpha +
                                            ((background >> 8) & 255) * inverse);
        return output | rb | (green << 8);
    }
    for (unsigned int shift = 0; shift <= 16; shift += 8) {
        unsigned int value = ((source >> shift) & 255) +
            nexus_round255(((background >> shift) & 255) * inverse);
        output |= (value > 255 ? 255 : value) << shift;
    }
    return output;
}

static unsigned int nexus_component(unsigned int selector, uint32_t source,
                                    uint32_t background, uint32_t constant, unsigned int shift)
{
    switch (selector) {
    case 0: case 1: return 0;
    case 2: return 255;
    case 3: return (source >> shift) & 255;
    case 4: return 255 - ((source >> shift) & 255);
    case 5: return source >> 24;
    case 6: return 255 - (source >> 24);
    case 7: return (background >> shift) & 255;
    case 8: return 255 - ((background >> shift) & 255);
    case 9: return background >> 24;
    case 10: return 255 - (background >> 24);
    case 11: return (constant >> shift) & 255;
    case 12: return 255 - ((constant >> shift) & 255);
    case 13: return constant >> 24;
    case 14: return 255 - (constant >> 24);
    default: return 0;
    }
}

static unsigned int nexus_custom_channel(const uint32_t *rule, uint32_t source,
                                         uint32_t background, uint32_t constant, unsigned int shift)
{
    unsigned int first = nexus_component(rule[0], source, background, constant, shift)
        * nexus_component(rule[1], source, background, constant, shift);
    unsigned int second = nexus_component(rule[3], source, background, constant, shift)
        * nexus_component(rule[4], source, background, constant, shift);
    unsigned int value = (first + second + 127) / 255;
    return value > 255 ? 255 : value;
}

static uint32_t nexus_blend_pixel(const uint32_t *settings, uint32_t source, uint32_t background)
{
    uint32_t output = 0;
    for (unsigned int shift = 0; shift <= 24; shift += 8) {
        const int alpha = shift == 24;
        const unsigned int operation = settings[(alpha ? 0x28 : 0x24) / 4];
        unsigned int value;
        if (operation == 0)
            value = (source >> shift) & 255;
        else if (operation == 1)
            value = (background >> shift) & 255;
        else if (operation == 6)
            value = nexus_custom_channel(settings + (alpha ? 0x48 : 0x2c) / 4,
                                          source, background, settings[0x64 / 4], shift);
        else
            value = (source >> shift) & 255;
        output |= value << shift;
    }
    return output;
}
#endif
