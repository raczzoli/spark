/* SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include <stdbool.h>
#include <stdint.h>
/* Microchip Everglades PHCM v1, verified against the vendor image generator.
 * These fields describe ROM-loaded images, not arbitrary OEM data partitions. */
#define MEC_IMAGE_HEADER 160u
typedef struct {
    uint32_t payload, length, end, span;
    uint8_t flags;
} mec_image;
static inline uint32_t mec_le32(const uint8_t *b) {
    return (uint32_t)b[0]|((uint32_t)b[1]<<8)|((uint32_t)b[2]<<16)|((uint32_t)b[3]<<24);
}
static inline bool mec_image_parse(const uint8_t *h, uint32_t available, mec_image *out) {
    if (h[0]!='P' || h[1]!='H' || h[2]!='C' || h[3]!='M' || h[4]!=1) return false;
    uint32_t load=mec_le32(h+8), entry=mec_le32(h+12);
    uint32_t length=(h[16]|((uint32_t)h[17]<<8))*64u, payload=mec_le32(h+20);
    uint32_t trailer=96u+((h[6]&128)?64u:0u);
    if (load<0xe0000u || load>=0x118000u || !length || length>0x118000u-load ||
        !(entry&1) || entry-1<load || entry-1>=load+length ||
        payload<192u || (payload&63u) || payload>available ||
        length>available-payload || trailer>available-payload-length) return false;
    uint32_t end=payload+length+trailer;
    if (end>0x8000000u) return false;
    *out=(mec_image){payload,length,end,(end+4095u)&~4095u,h[6]};
    return true;
}
static inline bool mec_image_owns(const mec_image *image,uint32_t offset) {
    return offset<MEC_IMAGE_HEADER || (offset>=image->payload && offset<image->end);
}
