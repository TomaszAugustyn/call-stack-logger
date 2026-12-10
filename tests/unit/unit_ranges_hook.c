/*
 * Copyright © 2020-2026 Tomasz Augustyn
 * All rights reserved.
 *
 * Project Name: Call Stack Logger
 * GitHub: https://github.com/TomaszAugustyn/call-stack-logger
 * Contact Email: t.augustyn@poczta.fm
 */

/* Builds libbacktrace's table of compilation-unit address ranges from ranges
   that a test makes up, and asks libbacktrace's own lookup which unit it
   chooses for an address. For test_unit_ranges.cpp. Further down, for
   test_discarded_sections.cpp: what libbacktrace's readers do with a made-up
   address range and a made-up line number program.

   The table, its sorting, the step that resolves ranges lying inside larger
   ones and the search are all internal to dwarf.c, so this file includes the
   copy of dwarf.c that the library compiles (the corrected one, see
   third_party/libbacktrace/CMakeLists.txt) and calls its static functions:
   add_unit_addr(), unit_addrs_compare(), cslg_resolve_unit_addrs_overlap()
   and dwarf_lookup_pc(), and for the readers add_ranges() and
   read_line_program(). Nothing of the logic is repeated here. */

#include "config.h"

/* dwarf.c has one function that other files call, and the library holds its
   own copy of it. The copy made here gets a name nothing uses, so that the two
   do not meet at link time. config.h is read once (#pragma once), so the name
   stays when dwarf.c includes it again. */
#undef backtrace_dwarf_add
#define backtrace_dwarf_add cslg_test_unused_copy_of_backtrace_dwarf_add

#include CSLG_CORRECTED_DWARF_C

#include <stdlib.h>

static void ignore_error(void* data, const char* message, int errnum) {
    (void)data;
    (void)message;
    (void)errnum;
}

struct chosen_unit {
    const struct unit* units;
    size_t unit_count;
    long index;
};

/* What dwarf_lookup_pc() calls back with for a unit whose line table is empty:
   the unit's file name, line 0, no function. The file name's address tells
   which unit it is. */
static int note_unit(void* data, uintptr_t pc, const char* filename, int lineno, const char* function) {
    struct chosen_unit* chosen = (struct chosen_unit*)data;
    size_t i;
    (void)pc;
    (void)lineno;
    (void)function;
    for (i = 0; i < chosen->unit_count; ++i) {
        if (chosen->units[i].abs_filename == filename) {
            chosen->index = (long)i;
        }
    }
    return 0;
}

/* The ranges `lows[i]` <= pc < `highs[i]` belong to the units `units[i]` (0 to
   `unit_count` - 1) and are added in the given order, as a compilation unit's
   DW_AT_ranges are read one after the other. `load_address` is where the
   file's address 0 lies: a range that starts there (or one byte behind, or
   one or two in front) is what a discarded section leaves behind. `chosen[j]`
   receives the unit the lookup uses for `pcs[j]`, or -1 when it finds none.
   Returns 0 when memory could not be allocated, else 1. */
int cslg_test_units_for_addresses(
        const uintptr_t* lows,
        const uintptr_t* highs,
        const int* units,
        size_t range_count,
        size_t unit_count,
        uintptr_t load_address,
        const uintptr_t* pcs,
        long* chosen,
        size_t pc_count) {
    static struct backtrace_state* state;
    static struct line no_lines;
    struct unit* all_units;
    struct unit_addrs_vector addrs_vec;
    struct unit_addrs* trailing;
    struct dwarf_data ddata;
    struct libbacktrace_base_address base_address;
    size_t i;

    if (state == NULL) {
        /* No file name: nothing is read through this state, it serves the allocator. */
        state = backtrace_create_state(NULL, 0, ignore_error, NULL);
        if (state == NULL) {
            return 0;
        }
    }
    all_units = (struct unit*)calloc(unit_count == 0 ? 1 : unit_count, sizeof(struct unit));
    if (all_units == NULL) {
        return 0;
    }
    for (i = 0; i < unit_count; ++i) {
        /* A line table that is there and empty: the lookup then answers with the
           unit's file name and reads nothing. unit_addrs_compare() orders equal
           ranges by lineoff, as units follow each other in a file. */
        all_units[i].lines = &no_lines;
        all_units[i].lines_count = 0;
        all_units[i].abs_filename = (const char*)&all_units[i];
        all_units[i].lineoff = (off_t)i;
    }

    memset(&addrs_vec, 0, sizeof addrs_vec);
    for (i = 0; i < range_count; ++i) {
        if (!add_unit_addr(state, &all_units[units[i]], lows[i], highs[i], ignore_error, NULL, &addrs_vec)) {
            free(all_units);
            return 0;
        }
    }
    /* The rest is what build_address_map() and build_dwarf_data() do with the
       ranges they have read: a trailing entry that is not counted, the sort,
       and the step under test. */
    trailing = (struct unit_addrs*)backtrace_vector_grow(
            state, sizeof(struct unit_addrs), ignore_error, NULL, &addrs_vec.vec);
    if (trailing == NULL) {
        free(all_units);
        return 0;
    }
    trailing->low = 0;
    --trailing->low;
    trailing->high = trailing->low;
    trailing->u = NULL;
    if (!backtrace_vector_release(state, &addrs_vec.vec, ignore_error, NULL)) {
        free(all_units);
        return 0;
    }
    backtrace_qsort((struct unit_addrs*)addrs_vec.vec.base, addrs_vec.count, sizeof(struct unit_addrs),
                    unit_addrs_compare);
    memset(&base_address, 0, sizeof base_address);
    base_address.m = load_address;
    if (!cslg_resolve_unit_addrs_overlap(state, base_address, ignore_error, NULL, &addrs_vec)) {
        free(all_units);
        return 0;
    }

    memset(&ddata, 0, sizeof ddata);
    ddata.addrs = (struct unit_addrs*)addrs_vec.vec.base;
    ddata.addrs_count = addrs_vec.count;
    for (i = 0; i < pc_count; ++i) {
        struct chosen_unit result;
        int found = 0;
        result.units = all_units;
        result.unit_count = unit_count;
        result.index = -1;
        dwarf_lookup_pc(state, &ddata, pcs[i], note_unit, ignore_error, &result, &found);
        chosen[i] = found ? result.index : -1;
    }

    backtrace_vector_free(state, &addrs_vec.vec, ignore_error, NULL);
    free(all_units);
    return 1;
}

/* What a caller of add_ranges() is handed. */
struct range_as_read {
    int received;
    uintptr_t low;
    uintptr_t high;
};

static int note_range(struct backtrace_state* state, void* rdata, uintptr_t lowpc, uintptr_t highpc,
                      backtrace_error_callback error_callback, void* data, void* vec) {
    struct range_as_read* seen = (struct range_as_read*)rdata;
    (void)state;
    (void)error_callback;
    (void)data;
    (void)vec;
    seen->received = 1;
    seen->low = lowpc;
    seen->high = highpc;
    return 1;
}

/* Gives add_ranges() the range `low` <= pc < `high`, addresses as a file has
   them in a function's or a unit's DW_AT_low_pc and DW_AT_high_pc, for a file
   loaded at `load_address`. Returns 1 when the range reached the caller's
   function, with what it received in `*read_low` and `*read_high`; 0 when it
   was dropped; -1 when add_ranges() failed. */
int cslg_test_range_as_read(uintptr_t low, uintptr_t high, uintptr_t load_address, uintptr_t* read_low,
                            uintptr_t* read_high) {
    struct pcrange pcrange;
    struct libbacktrace_base_address base_address;
    struct range_as_read seen;

    memset(&pcrange, 0, sizeof pcrange);
    pcrange.lowpc = low;
    pcrange.have_lowpc = 1;
    pcrange.highpc = high;
    pcrange.have_highpc = 1;
    memset(&base_address, 0, sizeof base_address);
    base_address.m = load_address;
    memset(&seen, 0, sizeof seen);
    /* A low/high pair needs none of the sections, the unit or the state. */
    if (!add_ranges(NULL, NULL, base_address, 0, NULL, 0, &pcrange, note_range, &seen, ignore_error, NULL,
                    NULL)) {
        return -1;
    }
    *read_low = seen.low;
    *read_high = seen.high;
    return seen.received;
}

/* Runs read_line_program() on `program`, the `size` bytes behind the header of
   a line table, for a file loaded at `load_address`. The header is the one
   compilers write: the first special opcode is 13, a special opcode advances
   the line by -5 to 8 (14 values), an instruction is at least one byte long,
   and an address is as wide as a pointer, in the byte order of this machine.
   Writes the address and the line of the first `capacity` rows that were kept
   to `pcs` and `lines` and their number to `*count`. Returns 1 on success, 0 on
   failure. */
int cslg_test_line_rows(const unsigned char* program, size_t size, uintptr_t load_address, uintptr_t* pcs,
                        int* lines, size_t capacity, size_t* count) {
    static struct backtrace_state* state;
    static const unsigned char opcode_lengths[12] = { 0, 1, 1, 1, 1, 0, 0, 0, 1, 0, 0, 1 };
    static const char* filenames[2] = { "", "made_up.c" };
    static const char* dirs[1] = { "" };
    const uint16_t one = 1;
    struct line_header hdr;
    struct dwarf_buf line_buf;
    struct dwarf_data ddata;
    struct line_vector vec;
    size_t i;
    int ok;

    if (state == NULL) {
        state = backtrace_create_state(NULL, 0, ignore_error, NULL);
        if (state == NULL) {
            return 0;
        }
    }
    memset(&hdr, 0, sizeof hdr);
    hdr.version = 4;
    hdr.addrsize = (int)sizeof(uintptr_t);
    hdr.min_insn_len = 1;
    hdr.max_ops_per_insn = 1;
    hdr.line_base = -5;
    hdr.line_range = 14;
    hdr.opcode_base = 13;
    hdr.opcode_lengths = opcode_lengths;
    hdr.dirs_count = 1;
    hdr.dirs = dirs;
    hdr.filenames_count = 2;
    hdr.filenames = filenames;

    memset(&line_buf, 0, sizeof line_buf);
    line_buf.name = ".debug_line";
    line_buf.start = program;
    line_buf.buf = program;
    line_buf.left = size;
    line_buf.is_bigendian = *(const unsigned char*)&one == 0;
    line_buf.error_callback = ignore_error;

    memset(&ddata, 0, sizeof ddata);
    ddata.base_address.m = load_address;
    memset(&vec, 0, sizeof vec);
    ok = read_line_program(state, &ddata, &hdr, &line_buf, &vec);
    *count = vec.count;
    for (i = 0; i < vec.count && i < capacity; ++i) {
        const struct line* row = (const struct line*)vec.vec.base + i;
        pcs[i] = row->pc;
        lines[i] = row->lineno;
    }
    /* Only a vector that has grown: libbacktrace frees a vector by adding its
       size to its base, and with no row kept the base is still null. */
    if (vec.vec.base != NULL) {
        backtrace_vector_free(state, &vec.vec, ignore_error, NULL);
    }
    return ok;
}
