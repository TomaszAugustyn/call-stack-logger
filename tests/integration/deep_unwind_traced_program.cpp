/*
 * Copyright © 2020-2026 Tomasz Augustyn
 * All rights reserved.
 *
 * Project Name: Call Stack Logger
 * GitHub: https://github.com/TomaszAugustyn/call-stack-logger
 * Contact Email: t.augustyn@poczta.fm
 */

/*
 * Deep frames that end without returning — compiled WITH -finstrument-functions.
 *
 * A recursion 1,000 levels deep is left by an exception, and another one by
 * longjmp. Beyond 256 levels a trace line no longer gets wider: it carries its
 * depth as a number in front of its glyph (utils::MAX_DRAWN_DEPTH in
 * include/format.h). With LOG_EXCEPTIONS the line of every frame that was left
 * gets a mark, patched into the file where the line's glyph is.
 *
 * What this pins: before the limit on the drawn levels, a line deeper than
 * about 660 levels ended inside its tree prefix, with no glyph, no name and no
 * call site, and the mark for such a frame was written where the glyph would
 * have been, which lay in a later line or behind the end of the file. A
 * recursion 800 deep left by an exception damaged nine timestamps of the
 * trace; one 3,000 deep left 4,929 NUL bytes in it.
 *
 * The functions are noinline so that every level is a frame of its own at any
 * optimization level.
 */

#include <csetjmp>
#include <cstdio>
#include <stdexcept>

namespace {

constexpr int DEPTH = 1000;
jmp_buf g_jump_target;
// Always true. Read through a volatile so that the compiler sees a way out of
// deep_jump() other than the jump and does not warn about endless recursion.
volatile bool g_leave_by_jump = true;

} // namespace

__attribute__((noinline)) void deep_marker() {
    std::puts("deep_marker");
}

// The `n % 7 +` behind the recursive call keeps it a real call at every level.
__attribute__((noinline)) int deep_throw(int n) {
    if (n <= 1) {
        throw std::runtime_error("bottom reached");
    }
    return n % 7 + deep_throw(n - 1);
}

__attribute__((noinline)) int deep_jump(int n) {
    if (n <= 1) {
        if (g_leave_by_jump) {
            longjmp(g_jump_target, 1);
        }
        return 1;
    }
    return n % 7 + deep_jump(n - 1);
}

__attribute__((noinline)) void catch_deep_throw() {
    try {
        (void)deep_throw(DEPTH);
    } catch (const std::exception&) {
    }
    deep_marker();
}

__attribute__((noinline)) void return_from_deep_jump() {
    if (setjmp(g_jump_target) == 0) {
        (void)deep_jump(DEPTH);
    }
    deep_marker();
}

int main() {
    catch_deep_throw();
    deep_marker();
    return_from_deep_jump();
    deep_marker();
    return 0;
}
