/* SPDX-License-Identifier: GPL-2.0-or-later */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "mec_image.h"
int main(int argc,char **argv) {
    if(argc!=3 || strlen(argv[1])!=384) return 2;
    uint8_t header[192];
    for(unsigned i=0;i<192;i++) {
        unsigned b;
        if(sscanf(argv[1]+2*i,"%2x",&b)!=1) return 2;
        header[i]=(uint8_t)b;
    }
    mec_image image;
    if(!mec_image_parse(header,(uint32_t)strtoul(argv[2],NULL,10),&image)) { puts("REJECT"); return 0; }
    printf("%lu %lu %lu %lu %u\n",(unsigned long)image.payload,(unsigned long)image.length,
           (unsigned long)image.end,(unsigned long)image.span,!!(image.flags&128));
    return 0;
}
