/*
 * Copyright © 2020-2026 Tomasz Augustyn
 * All rights reserved.
 *
 * Project Name: Call Stack Logger
 * GitHub: https://github.com/TomaszAugustyn/call-stack-logger
 * Contact Email: t.augustyn@poczta.fm
 */

/* Hands a compressed debug section to the zlib inflater of the vendored
   libbacktrace, for test_zlib_inflate.cpp. The inflater is internal to elf.c.
   libbacktrace has one entry point to it for its own tests,
   backtrace_uncompress_zdebug(), which takes a section the way older
   toolchains wrote it: the four bytes "ZLIB", the unpacked size as eight
   bytes with the most significant first, then the zlib stream. It is declared
   in libbacktrace's internal.h, and this is a C file because that header is
   one. */

#include "config.h"

#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include <sys/types.h>

#include "backtrace.h"
#include "internal.h"

static void ignore_error(void* data, const char* message, int errnum) {
    (void)data;
    (void)message;
    (void)errnum;
}

/* Unpacks `section` into `out`. Returns the number of bytes written, or -1
   when the inflater did not accept the stream or `out` is too small. */
long cslg_test_unpack_zdebug_section(
        const unsigned char* section,
        size_t section_size,
        unsigned char* out,
        size_t out_capacity) {
    static struct backtrace_state* state;
    unsigned char* unpacked = NULL;
    size_t unpacked_size = 0;
    long written = -1;

    if (state == NULL) {
        /* No file name: nothing is looked up through this state, it only
           serves the allocator. */
        state = backtrace_create_state(NULL, 0, ignore_error, NULL);
        if (state == NULL) {
            return -1;
        }
    }
    /* The function reports a stream it cannot unpack by leaving the result
       empty, not by its return value. */
    if (!backtrace_uncompress_zdebug(
                state, section, section_size, ignore_error, NULL, &unpacked, &unpacked_size) ||
        unpacked == NULL) {
        return -1;
    }
    if (unpacked_size <= out_capacity) {
        memcpy(out, unpacked, unpacked_size);
        written = (long)unpacked_size;
    }
    backtrace_free(state, unpacked, unpacked_size, ignore_error, NULL);
    return written;
}
