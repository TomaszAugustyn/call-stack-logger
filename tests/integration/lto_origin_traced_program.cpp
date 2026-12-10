/*
 * Copyright © 2020-2026 Tomasz Augustyn
 * All rights reserved.
 *
 * Project Name: Call Stack Logger
 * GitHub: https://github.com/TomaszAugustyn/call-stack-logger
 * Contact Email: t.augustyn@poczta.fm
 */

/*
 * LTO-origin driver — compiled WITH -finstrument-functions, -O2 and -flto
 * (GCC only), against the default library.
 *
 * When GCC optimizes at link time, the debug information of a function's code
 * refers to the entry that the compilation wrote, and that entry refers on to
 * the function's abstract entry, which has the name: two references. For a
 * function with a linkage name the first of them has the name already. The
 * constructor of a type with internal linkage has no linkage name, and the
 * resolver's reader of the debug information stopped after the first
 * reference: the constructor's code had a file and a line and no function.
 *
 * The tracer finds the parent of a frame by the function its call site lies
 * in, as the debug information names it. Without a name it knows nothing. The
 * constructor below calls a function that is inlined into it and leaves by
 * longjmp. Its record is dead from then on, and the call the constructor
 * makes next is what reclaims it: that call lies in the constructor, so the
 * record above the constructor's has to go. Without the name it stayed, and
 * the call was drawn under the frame that had been left.
 */

#include <csetjmp>
#include <cstdio>

namespace {

std::jmp_buf g_back;
volatile int g_sink;

} // namespace

__attribute__((noinline)) void lto_marker(int value) {
    g_sink = g_sink + value;
}

__attribute__((noinline)) void lto_jumper(int value) {
    if (value < 2) {
        std::longjmp(g_back, 1);
    }
    g_sink = g_sink + value;
}

// Inlined into the constructor; left by the jump for values below two.
__attribute__((always_inline)) static inline void lto_step(int value) {
    lto_jumper(value);
    lto_marker(value);
}

namespace {

struct LtoSession {
    int value;
    // Not inlined: the out-of-line copy is the code whose name sits behind
    // two references.
    __attribute__((noinline)) explicit LtoSession(int v) : value(v) {
        if (setjmp(g_back) == 0) {
            lto_step(v);
        }
        // Called by the constructor itself: sits under it.
        lto_marker(v + 10);
    }
};

} // namespace

__attribute__((noinline)) int lto_host(int value) {
    LtoSession session(value);
    lto_marker(session.value + 20);
    return session.value;
}

int main() {
    // (The bound is read from a volatile so that the calls stay one call in a
    // loop.)
    volatile int rounds = 3;
    for (int value = 0; value < rounds; ++value) {
        lto_host(value);
    }
    lto_marker(100);
    std::puts("done");
    return 0;
}
