/*
 * Copyright © 2020-2026 Tomasz Augustyn
 * All rights reserved.
 *
 * Project Name: Call Stack Logger
 * GitHub: https://github.com/TomaszAugustyn/call-stack-logger
 * Contact Email: t.augustyn@poczta.fm
 */

/*
 * Same-name driver — compiled WITH -finstrument-functions at -O2, once against
 * the default library and once against the LOG_EXCEPTIONS + LOG_ELAPSED
 * variant.
 *
 * A function that forwards to a function of its own name: a public
 * same_parse(int) that calls detail::same_parse(int), an overload that calls
 * another overload, one lambda that runs another (both are "operator()"). The
 * inner function is inlined into the outer one, so their frames share one
 * physical frame, and the inner one is left by an exception or a longjmp
 * while the outer one goes on and makes calls of its own.
 *
 * The tracer finds a frame's record by its function: the function a call site
 * lies in, the function that caught. Compared by base name alone ("same_parse"
 * for both), the inner function's dead record was taken for the outer one's.
 * Nothing was reclaimed, and the outer function's next calls were drawn under
 * the frame that had been left. The debug information has a signature for
 * both functions here (they have external linkage; Clang has one for the
 * lambdas too), and the signatures tell them apart.
 *
 * An exception leaves a dead record only under Clang, which runs no exit hook
 * while an exception unwinds; a longjmp leaves one with both compilers.
 *
 * The last scenario is the other side of the same comparison: a function that
 * is looked for and has no record at all. With GCC the standard library is not
 * instrumented, so std::less<SameKey>::operator() is the function a call site
 * lies in and nothing more. A lambda of the program, which GCC's debug
 * information knows by the bare name "operator()", must not be taken for it:
 * the functor that runs inside the lambda would be reclaimed while it runs.
 */

#include <csetjmp>
#include <cstdio>
#include <functional>
#include <stdexcept>

namespace {

jmp_buf g_jump_target;
volatile int g_tries;

} // namespace

__attribute__((noinline)) void same_marker(int value) {
    std::printf("same_marker %d\n", value);
}

__attribute__((noinline)) void same_recover(int value) {
    std::printf("same_recover %d\n", value);
}

__attribute__((noinline)) void same_may_throw(int value) {
    if (value < 2) {
        throw std::runtime_error("value below two");
    }
    std::printf("same_may_throw %d\n", value);
}

__attribute__((noinline)) void same_may_jump(int value) {
    if (value < 2) {
        longjmp(g_jump_target, 1);
    }
    std::printf("same_may_jump %d\n", value);
}

namespace detail {

__attribute__((always_inline)) inline void same_parse(int value) {
    same_may_throw(value);
    std::printf("detail::same_parse %d\n", value);
}

__attribute__((always_inline)) inline void same_load(int value) {
    same_may_jump(value);
    std::printf("detail::same_load %d\n", value);
}

} // namespace detail

// A: the function it forwards to is left by an exception, twice, and returns
// once. Each time same_parse() goes on with a call of its own.
__attribute__((noinline)) void same_parse(int value) {
    try {
        detail::same_parse(value);
    } catch (const std::exception&) {
        same_recover(value);
    }
    same_marker(value);
}

// B: the function it forwards to is left by a longjmp, twice.
__attribute__((noinline)) void same_load() {
    g_tries = 0;
    if (setjmp(g_jump_target) != 0) {
        g_tries = g_tries + 1;
        same_recover(g_tries);
    }
    same_marker(g_tries);
    if (g_tries < 2) {
        detail::same_load(g_tries);
    }
    same_marker(g_tries);
}

// C: an overload that forwards to another overload, which is left by a longjmp.
__attribute__((always_inline)) inline void same_convert(int value, int base) {
    same_may_jump(value + base);
    std::printf("same_convert %d %d\n", value, base);
}

__attribute__((noinline)) void same_convert(int value) {
    g_tries = 0;
    if (setjmp(g_jump_target) != 0) {
        g_tries = g_tries + 1;
        same_recover(g_tries);
    } else {
        same_convert(value, 0);
    }
    same_marker(g_tries);
}

// D: one lambda runs another, which is left by an exception. Both are called
// "operator()".
__attribute__((noinline)) void same_lambdas(int value) {
    const auto inner = [](int v) __attribute__((always_inline)) {
        same_may_throw(v);
        std::printf("inner lambda %d\n", v);
    };
    const auto outer = [&inner](int v) __attribute__((always_inline)) {
        try {
            inner(v);
        } catch (const std::exception&) {
            same_recover(v);
        }
        same_marker(v);
    };
    outer(value);
    same_marker(value);
}

// E: a lambda runs a functor, which compares two keys through std::less. The
// program's operator< is called from inside std::less<SameKey>::operator().
struct SameKey {
    int value;
};

__attribute__((noinline)) bool operator<(const SameKey& left, const SameKey& right) {
    std::printf("operator< %d %d\n", left.value, right.value);
    return left.value < right.value;
}

struct SameFunctor {
    __attribute__((always_inline)) inline bool operator()(int left, int right) const {
        same_marker(left);
        const bool less = std::less<SameKey>()(SameKey{ left }, SameKey{ right });
        same_marker(right);
        return less;
    }
};

__attribute__((noinline)) void same_functor_in_lambda(int value) {
    const auto task = [](int v) __attribute__((always_inline)) {
        SameFunctor functor;
        const bool less = functor(v, v + 1);
        same_marker(less ? 1 : 0);
    };
    task(value);
    same_marker(value);
}

int main() {
    // (The bound is read from a volatile so that the three calls stay one
    // call in a loop.)
    volatile int rounds = 3;
    for (int value = 0; value < rounds; ++value) {
        same_parse(value);
    }
    same_marker(100);
    same_load();
    same_marker(200);
    same_convert(1);
    same_marker(300);
    same_lambdas(0);
    same_marker(400);
    same_functor_in_lambda(5);
    same_marker(500);
    return 0;
}
