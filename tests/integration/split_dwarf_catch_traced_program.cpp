/*
 * Copyright © 2020-2026 Tomasz Augustyn
 * All rights reserved.
 *
 * Project Name: Call Stack Logger
 * GitHub: https://github.com/TomaszAugustyn/call-stack-logger
 * Contact Email: t.augustyn@poczta.fm
 */

/*
 * Split-DWARF catch driver — compiled WITH -finstrument-functions and
 * -gsplit-dwarf, against the LOG_EXCEPTIONS + LOG_ELAPSED variant.
 *
 * With -gsplit-dwarf the line table stays in the program, so every call site
 * has its file and line, but the entries of the functions go to a .dwo file,
 * which the resolver does not read. The debug information then names no
 * function for an address, and the only name left is the symbol table's: the
 * PHYSICAL function, whatever is inlined into it at that place.
 *
 * A function that catches an exception and is inlined into its caller is what
 * shows it. At the catch the tracer reclaims the records that lie above the
 * record of the function that caught. Asked for that function, the resolver
 * answered with the symbol table's name, the caller's. So the record of the
 * inlined function, which had caught the exception and went on running, was
 * reclaimed: its line was marked as left by the exception, and the calls it
 * made afterwards were drawn one level too shallow.
 *
 * Two shapes: the function that catches has a name of its own, and it has the
 * base name of the function it is inlined into (another namespace).
 */

#include <cstdio>

#define NOINLINE __attribute__((noinline))
#define INLINED __attribute__((always_inline)) inline

namespace {

volatile int g_sink;

} // namespace

NOINLINE void split_marker(int value) {
    g_sink = g_sink + value;
}

NOINLINE void split_may_throw(int value) {
    if (value < 2) {
        throw value;
    }
    g_sink = g_sink + value;
}

// Catches what split_may_throw() throws, then goes on.
INLINED void split_inner_catcher(int value) {
    try {
        split_may_throw(value);
    } catch (int) {
        split_marker(value);
    }
    split_marker(value);
}

NOINLINE void split_outer_host(int value) {
    split_inner_catcher(value);
    split_marker(value);
}

// The same with one base name for both functions.
namespace first {

INLINED void split_work(int value) {
    try {
        split_may_throw(value);
    } catch (int) {
        split_marker(value);
    }
    split_marker(value);
}

} // namespace first

namespace second {

NOINLINE void split_work(int value) {
    first::split_work(value);
    split_marker(value);
}

} // namespace second

int main() {
    // (The bound is read from a volatile so that the calls stay one call in a
    // loop.)
    volatile int rounds = 3;
    for (int value = 0; value < rounds; ++value) {
        split_outer_host(value);
    }
    split_marker(100);
    for (int value = 0; value < rounds; ++value) {
        second::split_work(value);
    }
    split_marker(200);
    std::puts("done");
    return 0;
}
