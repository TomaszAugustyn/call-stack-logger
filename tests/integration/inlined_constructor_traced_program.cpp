/*
 * Copyright © 2020-2026 Tomasz Augustyn
 * All rights reserved.
 *
 * Project Name: Call Stack Logger
 * GitHub: https://github.com/TomaszAugustyn/call-stack-logger
 * Contact Email: t.augustyn@poczta.fm
 */

/*
 * Inlined-constructor driver — compiled WITH -finstrument-functions at -O2,
 * once against the default library and once against the LOG_EXCEPTIONS +
 * LOG_ELAPSED variant.
 *
 * At -O2 the compiler copies small functions into their callers, hooks
 * included, so a function and the functions inlined into it share one physical
 * frame. The tracer then asks the debug information which of them contains the
 * function that is being entered (the inline chains around its enter hook's
 * call, see InlineEnterEvidence in frameReconcile.h). Scenarios A to C are
 * shapes in which the chain at the hook call does not say what one expects,
 * and in which nothing jumps or throws: every frame must stay unmarked and
 * every call must sit at its depth. Scenario D is the shape the chains are
 * read for. Scenarios E and F are functions that a trace line prints under
 * another name than the debug information has for them, which the search of
 * the chains has to cope with.
 *
 * The functions under test are inlined by the optimizer's own choice in A and
 * B (as in real code) and by always_inline in C, D and F. The empty asm
 * statement after a call keeps that call from becoming a tail call, as in
 * the other drivers.
 */

#include <csetjmp>
#include <cstddef>
#include <cstdio>
#include <memory>
#include <vector>

#define NOINLINE __attribute__((noinline))
#define ALWAYS_INLINE inline __attribute__((always_inline))

// clang-format off

// --- A. a constructor that sets members of its own and then constructs one ---
// GCC schedules one of ConGroup's member stores between the inline-entry marker
// of ConChanges::ConChanges() and that constructor's hook call. The call then
// counts as code of ConGroup::ConGroup(int), so the chain read there starts at
// the HOST of the function that is entering. Taking its second entry for the
// host reclaimed the live record of ConGroup::ConGroup(int): the line was
// marked as left by a jump, and every later exit popped the wrong record.

struct ConChanges {
    ConChanges() : items{} {}
    std::vector<std::unique_ptr<int>> items;
};

struct ConGroup {
    explicit ConGroup(int type_)
        : type(type_), flow{}, indent(0), count(0), long_key(false), changes{} {}
    int type;
    int flow;
    std::size_t indent;
    std::size_t count;
    bool long_key;
    ConChanges changes;
};

struct ConState {
    void started(int type);
    void after();
    std::vector<std::unique_ptr<ConGroup>> groups;
};

NOINLINE void ConState::after() {
    std::puts("ConState::after");
}

NOINLINE void ConState::started(int type) {
    std::unique_ptr<ConGroup> group(new ConGroup(type));
    groups.push_back(std::move(group));
    after();
}

NOINLINE void con_marker_a() {
    std::puts("con_marker_a");
}

// --- B. a delegating constructor: the host has its callee's base name ---

struct ConDeleg {
    ConDeleg(int first_, int second_) : first(first_), second(second_), values{} {}
    explicit ConDeleg(int first_) : ConDeleg(first_, 7) {}
    int first;
    int second;
    std::vector<int> values;
};

NOINLINE void con_deleg_after() {
    std::puts("con_deleg_after");
}

NOINLINE void con_deleg_host(std::vector<std::unique_ptr<ConDeleg>>& out, int first) {
    out.emplace_back(new ConDeleg(first));
    con_deleg_after();
}

NOINLINE void con_marker_b() {
    std::puts("con_marker_b");
}

// --- C. one overload forwards to another, both with internal linkage ---
// GCC's DWARF gives such functions a bare name, so the two overloads cannot be
// told apart by their signatures: the chains look as if con_twice were inlined
// into itself.

volatile int con_sink = 0;

namespace {
ALWAYS_INLINE int con_twice(long value) { return static_cast<int>(value * 2) + con_sink; }
ALWAYS_INLINE int con_twice(int value) { return con_twice(static_cast<long>(value)) + 1; }
} // namespace

NOINLINE void con_overload_after() {
    std::puts("con_overload_after");
}

NOINLINE int con_overload_host(int value) {
    const int result = con_twice(value);
    con_overload_after();
    return result;
}

NOINLINE void con_marker_c() {
    std::puts("con_marker_c");
}

// --- D. an inlined function is entered right after an inlined one jumped out ---
// con_jumper's record is dead when con_next is entered, in the same physical
// frame and with no real call in between. The chains at con_next's hook call
// name con_jump_host as its inline host, so the record above the host's goes
// and con_next sits beside con_jumper, not under it.

static jmp_buf con_jump_buffer;

NOINLINE void con_child() {
    std::puts("con_child");
}

ALWAYS_INLINE void con_jumper(int value) {
    if (value >= 0) {
        longjmp(con_jump_buffer, 1);
    }
}

ALWAYS_INLINE void con_next() { con_child(); __asm__ volatile(""); }

NOINLINE void con_jump_after() {
    std::puts("con_jump_after");
}

NOINLINE void con_jump_host(int value) {
    if (setjmp(con_jump_buffer) == 0) {
        con_jumper(value);
    }
    con_next();
    con_jump_after();
}

NOINLINE void con_marker_d() {
    std::puts("con_marker_d");
}

// --- E. a retry loop whose leaf is a function template with internal linkage ---
// The leaf leaves by longjmp and is called again from the same place, so its
// dead record has the callee, the caller and the level of the frame that is
// entering. The chains at the hook call tell that case from a function inlined
// into itself, and they are searched for the leaf. GCC's DWARF calls it
// "con_leave<int>"; the symbol table, from which its line is printed, has
// "void con_leave<int>(int)". Searched for under the printed name it was not
// found, and each retry was drawn under the one before.

static jmp_buf con_retry_buffer;

template <class T>
NOINLINE static void con_leave(T value) {
    con_sink = con_sink + static_cast<int>(value);
    longjmp(con_retry_buffer, 1);
}

NOINLINE void con_retry_after() {
    std::puts("con_retry_after");
}

NOINLINE void con_retry_host() {
    volatile int attempts = 0;
    setjmp(con_retry_buffer);
    if (attempts < 3) {
        attempts = attempts + 1;
        con_leave(attempts + 0);
    }
    con_retry_after();
}

NOINLINE void con_marker_e() {
    std::puts("con_marker_e");
}

// --- F. scenario D with a function template called with a lambda ---
// Such an instantiation has internal linkage. GCC's DWARF calls it
// "con_run_step<con_step_host(int)::<lambda()> >", the symbol table
// "void con_run_step<con_step_host(int)::{lambda()#1}>(...)".

NOINLINE void con_step_child() {
    std::puts("con_step_child");
}

ALWAYS_INLINE void con_leaper(int value) {
    if (value >= 0) {
        longjmp(con_jump_buffer, 1);
    }
}

template <class Step>
ALWAYS_INLINE void con_run_step(Step step) { step(); __asm__ volatile(""); }

NOINLINE void con_step_after() {
    std::puts("con_step_after");
}

NOINLINE void con_step_host(int value) {
    if (setjmp(con_jump_buffer) == 0) {
        con_leaper(value);
    }
    con_run_step([] { con_step_child(); });
    con_step_after();
}

NOINLINE void con_marker_f() {
    std::puts("con_marker_f");
}

// clang-format on

int main(int argc, char**) {
    {
        ConState state;
        for (int i = 0; i < 3; ++i) {
            state.started(i);
        }
        con_marker_a();
    }
    {
        std::vector<std::unique_ptr<ConDeleg>> made;
        con_deleg_host(made, argc);
        con_marker_b();
    }
    con_sink += con_overload_host(argc);
    con_marker_c();
    con_jump_host(argc);
    con_marker_d();
    con_retry_host();
    con_marker_e();
    con_step_host(argc);
    con_marker_f();
    return 0;
}
