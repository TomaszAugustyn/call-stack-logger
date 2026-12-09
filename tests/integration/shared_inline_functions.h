/*
 * Copyright © 2020-2026 Tomasz Augustyn
 * All rights reserved.
 *
 * Project Name: Call Stack Logger
 * GitHub: https://github.com/TomaszAugustyn/call-stack-logger
 * Contact Email: t.augustyn@poczta.fm
 */

// Functions that several source files of one program use, for
// shared_inline_traced_program.cpp. An inline function is compiled into every
// source file that uses it, and the linker keeps one copy. With GNU ld the
// debug information of the other files then points at the kept copy as well,
// so several compilation units list its address range (see
// SharedInlineFunctionsTest).
//
// The copies have to be the same byte for byte, or the linker does not point
// the other units at the kept one. That is why shared_note() is defined in a
// file of its own: a file that saw its empty body would know that it cannot
// throw and compile the functions below without the code that runs their exit
// hook when an exception passes.
#pragma once

void shared_note(int value);

__attribute__((noinline)) inline int shared_first(int value) {
    shared_note(value);
    return value + 1;
}

__attribute__((noinline)) inline int shared_second(int value) {
    shared_note(value);
    return value + 2;
}

__attribute__((noinline)) inline int shared_third(int value) {
    shared_note(value);
    return value + 3;
}
