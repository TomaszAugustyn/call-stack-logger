/*
 * Copyright © 2020-2026 Tomasz Augustyn
 * All rights reserved.
 *
 * Project Name: Call Stack Logger
 * GitHub: https://github.com/TomaszAugustyn/call-stack-logger
 * Contact Email: t.augustyn@poczta.fm
 */

/*
 * Discarded-section driver — compiled WITH -finstrument-functions as a
 * position-independent executable and linked with --gc-sections.
 *
 * Three source files. This one has complete debug information.
 * discarded_section_plain_caller.cpp is compiled without it: its
 * run_callback() is code that no compilation unit describes.
 * discarded_section_unused.cpp has debug information and two functions that
 * nothing calls, one of them very long; the linker discards both.
 *
 * A discarded function keeps its place in the debug information, with the
 * address 0 where its section was. In a position-independent file that is the
 * start of the file's own image, so the long function's address range lies
 * over the first bytes of the program, run_callback() among them. A symbolizer
 * that takes such a range for code gives run_callback() the name of the long
 * function and the calls it makes a line of that function's source: a function
 * that is not in the program. The trace must name run_callback() from the
 * symbol table and print its call sites without a line.
 */

#include <cstdio>

// discarded_section_plain_caller.cpp
void run_callback(void (*callback)());

__attribute__((noinline)) void on_event() {
    std::puts("on_event");
}

int main() {
    run_callback(on_event);
    return 0;
}
