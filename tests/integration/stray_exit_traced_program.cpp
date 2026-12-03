/*
 * Copyright © 2020-2026 Tomasz Augustyn
 * All rights reserved.
 *
 * Project Name: Call Stack Logger
 * GitHub: https://github.com/TomaszAugustyn/call-stack-logger
 * Contact Email: t.augustyn@poczta.fm
 */

/*
 * Stray-exit driver — compiled WITH -finstrument-functions.
 *
 * An exit hook runs for a frame that has no record: here the program calls
 * __cyg_profile_func_exit by hand for a function that was never entered, which
 * is what the tracer also sees when one of its rules has reclaimed the record
 * of a frame that was still running. The exit must leave the records of the
 * other frames alone. Popping the record on top instead took the record of
 * stray_host, whose own exit then found none and took main's, and every later
 * line sat too shallow for the rest of the thread.
 */

#include <cstdio>

#define NOINLINE __attribute__((noinline))

extern "C" void __cyg_profile_func_exit(void* callee, void* caller);

// clang-format off

NOINLINE void stray_never_entered() {
    std::puts("stray_never_entered");
}

NOINLINE void stray_child() {
    std::puts("stray_child");
}

NOINLINE void stray_host() {
    // An exit without its enter, as hand-written instrumentation gone wrong makes it.
    __cyg_profile_func_exit(reinterpret_cast<void*>(&stray_never_entered), __builtin_return_address(0));
    stray_child();
}

NOINLINE void stray_marker() {
    std::puts("stray_marker");
}

// clang-format on

int main() {
    stray_host();
    stray_marker();
    stray_host();
    stray_marker();
    return 0;
}
