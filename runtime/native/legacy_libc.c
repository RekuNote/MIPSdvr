/* Bridge modern cross-toolchain symbol names to the firmware's original libc.
 * These adapters parse legacy decimal/hex settings; no C23 binary syntax is used.
 */
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
extern long firmware_strtol(const char *, char **, int) __asm__("strtol");
extern unsigned long firmware_strtoul(const char *, char **, int) __asm__("strtoul");
extern int firmware_vsscanf(const char *, const char *, va_list) __asm__("vsscanf");
extern int firmware_vfscanf(FILE *, const char *, va_list) __asm__("vfscanf");
long __isoc23_strtol(const char *s, char **end, int base) { return firmware_strtol(s,end,base); }
unsigned long __isoc23_strtoul(const char *s, char **end, int base) { return firmware_strtoul(s,end,base); }
int __isoc23_sscanf(const char *s, const char *format, ...) {
 va_list args; va_start(args,format); int result=firmware_vsscanf(s,format,args); va_end(args); return result;
}
int __isoc23_fscanf(FILE *stream, const char *format, ...) {
 va_list args; va_start(args,format); int result=firmware_vfscanf(stream,format,args); va_end(args); return result;
}
