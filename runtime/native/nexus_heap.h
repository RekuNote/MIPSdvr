#ifndef OPENTE3_NEXUS_HEAP_H
#define OPENTE3_NEXUS_HEAP_H
/* Original HD UI caches and discovery transition surfaces exceed the old
 * 48 MiB software limit. All raster and presentation adapters share this
 * bound; pages are backed by RAM only when the firmware actually uses them. */
#define OPENTE3_NEXUS_HEAP_SIZE (128u * 1024u * 1024u)
#endif
