/*
 * Copyright © 2020-2026 Tomasz Augustyn
 * All rights reserved.
 *
 * Project Name: Call Stack Logger
 * GitHub: https://github.com/TomaszAugustyn/call-stack-logger
 * Contact Email: t.augustyn@poczta.fm
 */

/*
 * Exception-unwind driver — compiled WITH -finstrument-functions.
 *
 * Throws through two instrumented frames (exception_thrower, exception_mid)
 * and catches in exception_catcher. On GCC, -finstrument-functions emits
 * __cyg_profile_func_exit on the exceptional path too (as a cleanup), so
 * enter/exit stay paired and the depth counter is intact after the catch —
 * post_catch_marker() must trace at the same depth as exception_catcher.
 *
 * On Clang the exit hooks of unwound frames never run; the frame
 * reconciliation (include/frameReconcile.h, on in every build) reclaims their
 * stale records at the marker's enter, so the integration test asserts the
 * same depth on both compilers.
 *
 * Then a loop that catches what its body throws: exception_loop() calls
 * loop_parse() three times from one place, and every call ends in an exception
 * thrown by loop_checked(), which is inlined into loop_parse() at every
 * optimization level. On Clang neither runs its exit hook. When loop_parse()
 * is called again, its earlier record has the level and the caller of the new
 * frame, which is also what a running inline host looks like, and it lies
 * under the record of loop_checked(). The hook call tells them apart: a frame
 * that enters through the hook call an earlier record came through is the same
 * code run again, so that record and what lies above it are dead, and the
 * three tries are siblings.
 */

#include <cstdio>
#include <stdexcept>

void exception_thrower() {
    throw std::runtime_error("probe");
}

void exception_mid() {
    exception_thrower();
}

void exception_catcher() {
    try {
        exception_mid();
    } catch (const std::exception&) {
        std::puts("caught");
    }
}

void post_catch_marker() {
    std::puts("post_catch_marker done");
}

__attribute__((always_inline)) inline int loop_checked(int value) {
    if (value < 100) {
        throw std::runtime_error("too small");
    }
    return value;
}

__attribute__((noinline)) int loop_parse(int value) {
    const int checked = loop_checked(value);
    // Keeps the compiler from turning the return into anything but a return.
    __asm__ volatile("");
    return checked;
}

__attribute__((noinline)) void after_loop_marker() {
    std::puts("after_loop_marker done");
}

__attribute__((noinline)) void exception_loop() {
    // Not a constant, so that the loop is not unrolled and keeps one call site.
    volatile int tries = 3;
    for (int i = 0; i < tries; ++i) {
        try {
            loop_parse(i);
        } catch (const std::exception&) {
        }
    }
    after_loop_marker();
}

void post_loop_marker() {
    std::puts("post_loop_marker done");
}

int main() {
    exception_catcher();
    post_catch_marker();
    exception_loop();
    post_loop_marker();
    return 0;
}
