/*
 * Copyright © 2020-2026 Tomasz Augustyn
 * All rights reserved.
 *
 * Project Name: Call Stack Logger
 * GitHub: https://github.com/TomaszAugustyn/call-stack-logger
 * Contact Email: t.augustyn@poczta.fm
 */

// A program of four source files that share inline functions. This file is
// the first on the link line, so the linker keeps its copies of the shared
// functions, and its compilation unit has one address range over them and
// over only_here(), which lies right behind them. Of the other files, one
// uses all three shared functions and one only the second, so their units
// list a range inside this file's range and a range inside that one. The
// function behind the three is what libbacktrace did not find then: the
// call site inside only_here() lost its file and line.
#include "shared_inline_functions.h"

int shared_user_of_all(int value);
int shared_user_of_one(int value);

// Used by this file alone.
__attribute__((noinline)) inline int only_here(int value) {
    shared_note(value);
    return value * 2;
}

int main() {
    int sum = shared_first(1);
    sum += shared_second(sum);
    sum += shared_third(sum);
    sum += only_here(sum);
    sum += shared_user_of_all(sum);
    sum += shared_user_of_one(sum);
    return sum == 0 ? 1 : 0;
}
