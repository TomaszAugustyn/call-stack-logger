/*
 * Copyright © 2020-2026 Tomasz Augustyn
 * All rights reserved.
 *
 * Project Name: Call Stack Logger
 * GitHub: https://github.com/TomaszAugustyn/call-stack-logger
 * Contact Email: t.augustyn@poczta.fm
 */

/*
 * First-cold-catch driver — compiled WITH -finstrument-functions at -O2,
 * against the LOG_EXCEPTIONS + LOG_ELAPSED variant. Two source files: this
 * one and first_cold_catch_thrower.cpp.
 *
 * GCC moves a handler into the part of its function that it keeps with the
 * unlikely code, and the linker puts unlikely code in front of the other
 * code. The handler below is the first code with a line in this compilation
 * unit: the function is the first of the file, and the function that throws
 * is in a file of its own, so that its unlikely code, the throw, does not
 * come to lie in front of the handler.
 *
 * GCC 13 gives the entry of a catch-all handler, the call of
 * __cxa_begin_catch, no line of its own. No row of the unit lies before it
 * here, so the debug information has no line for the site of the catch at
 * all, and the catch line read "caught at: function:???". The resolver now
 * takes the handler's first statement for it, which is where that call
 * returns to.
 *
 * (A handler further back in a unit is covered by the row of the code before
 * it, a case the resolver has handled for longer. And until the rows that
 * discarded sections leave in the debug information were dropped, such a row
 * lay before every address of a unit that had one, which hid this case in
 * most programs.)
 *
 * GCC 16 and Clang give the entry the line of the catch clause, and the
 * driver is plain there. The handler is on the line of its catch clause, so
 * the catch line names that line with every compiler.
 */

#include <cstdio>

#define REPORT_LINE(tag) std::printf("%s=%d\n", tag, __LINE__)

void cold_catch_thrower(int value); // first_cold_catch_thrower.cpp
void cold_catch_marker(int value);

// The first function of the file: see above.
__attribute__((noinline)) int cold_catch_catcher(int value) {
    int caught = 0;
    try {
        cold_catch_thrower(value);
    } catch (...) { REPORT_LINE("CATCH_LINE"); cold_catch_marker(value); caught = 1; }
    return caught;
}

__attribute__((noinline)) void cold_catch_marker(int value) {
    std::printf("marker %d\n", value);
}

int main() {
    return cold_catch_catcher(1) == 1 ? 0 : 1;
}
