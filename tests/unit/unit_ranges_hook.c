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
   chooses for an address. For test_unit_ranges.cpp.

   The table, its sorting, the step that resolves ranges lying inside larger
   ones and the search are all internal to dwarf.c, so this file includes the
   copy of dwarf.c that the library compiles (the corrected one, see
   third_party/libbacktrace/CMakeLists.txt) and calls its static functions:
   add_unit_addr(), unit_addrs_compare(), cslg_resolve_unit_addrs_overlap()
   and dwarf_lookup_pc(). Nothing of the logic is repeated here. */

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
