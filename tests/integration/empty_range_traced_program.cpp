/*
 * Copyright © 2020-2026 Tomasz Augustyn
 * All rights reserved.
 *
 * Project Name: Call Stack Logger
 * GitHub: https://github.com/TomaszAugustyn/call-stack-logger
 * Contact Email: t.augustyn@poczta.fm
 */

/*
 * Empty-range driver — compiled WITH -finstrument-functions at -O2, once
 * against the default library and once against the LOG_EXCEPTIONS +
 * LOG_ELAPSED variant.
 *
 * empty_load() calls empty_convert(), which is inlined into it and makes a
 * call of its own, to empty_leaf(). The argument of empty_convert() is built
 * by a constructor that does nothing but store a number. The compiler inlines
 * that constructor too and optimizes it away, and GCC's debug information
 * then describes it as an inlined function with an EMPTY address range. In
 * this program that range lies inside the address range of the inlined
 * empty_convert(), behind its first instructions.
 *
 * libbacktrace keeps the functions inlined into a function in a list sorted
 * by start address. For an address it looks at the last entry that starts at
 * or before it, and at earlier ones with the same start. An entry with an
 * empty range covers nothing, but it starts at or before every address behind
 * it: for the rest of empty_convert()'s range the search stopped at it and
 * reported no inlined function at all. The call site of empty_leaf() was then
 * said to lie in empty_load() itself. The tracer took empty_load() for the
 * calling frame's parent and reclaimed the record of empty_convert(), which
 * was running: its line was marked as left by a jump, and empty_leaf() was
 * drawn beside it.
 *
 * Nothing throws or jumps in this program. The try block, and the count of the
 * depth that every function keeps and prints, are there because the shape of
 * the compiled code depends on them: without them GCC 16 puts the empty range
 * at the very start of empty_convert()'s range, where it hides nothing. Clang
 * writes no entry with an empty range here; the driver is plain there and has
 * to give the same tree.
 */

#include <cstdio>

#define NOINLINE __attribute__((noinline))
#define NOT_TRACED __attribute__((no_instrument_function))

static int g_depth = -1;

NOINLINE void empty_marker(int) {
    const int depth = ++g_depth;
    std::printf("enter empty_marker %d\n", depth);
    g_depth = depth - 1;
    std::printf("leave empty_marker %d\n", depth);
}

__attribute__((always_inline)) static inline void empty_small(int) {
    const int depth = ++g_depth;
    std::printf("enter empty_small %d\n", depth);
    g_depth = depth - 1;
    std::printf("leave empty_small %d\n", depth);
}

static void empty_leaf(int) {
    const int depth = ++g_depth;
    std::printf("enter empty_leaf %d\n", depth);
    g_depth = depth - 1;
    std::printf("leave empty_leaf %d\n", depth);
}

struct EmptyInner {
    int value;
    NOT_TRACED explicit EmptyInner(int x) : value(x) {}
};

struct EmptyOuter {
    int value;
    NOT_TRACED explicit EmptyOuter(int x) : value(x) {}
};

__attribute__((always_inline)) inline void empty_convert(EmptyInner inner) {
    const int a = inner.value;
    const int depth = ++g_depth;
    std::printf("enter empty_convert %d\n", depth);
    empty_small(a + 1);
    empty_leaf(a + 1);
    g_depth = depth - 1;
    std::printf("leave empty_convert %d\n", depth);
}

NOINLINE void empty_load(EmptyOuter outer) {
    const int a = outer.value;
    const int depth = ++g_depth;
    std::printf("enter empty_load %d\n", depth);
    for (int round = 0; round < 4; ++round) {
        try {
            empty_convert(static_cast<EmptyInner>(a + 1));
        } catch (int) {
            g_depth = depth;
        }
        empty_marker(a);
    }
    g_depth = depth - 1;
    std::printf("leave empty_load %d\n", depth);
}

int main() {
    const int depth = ++g_depth;
    std::printf("enter main %d\n", depth);
    for (int i = 0; i < 2; ++i) {
        empty_load(static_cast<EmptyOuter>(i));
    }
    empty_marker(0);
    g_depth = depth - 1;
    return 0;
}
