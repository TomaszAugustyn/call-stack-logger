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
 * the chains has to cope with. Scenarios G to J are two functions of one name
 * that the debug information cannot tell apart by their names: in G the one
 * that looks dead is running, in H, I and J it is dead. Scenario K is a retry
 * loop about which the chains say nothing, and the hook call does.
 *
 * The functions under test are inlined by the optimizer's own choice in A, B
 * and G (as in real code) and by always_inline in C, D, F, H, I, J and K. The
 * empty asm statement after a call keeps that call from becoming a tail call,
 * as in the other drivers.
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

// --- G. two types of one name with internal linkage, one a member of the other ---
// The member's constructor has nothing to do, so its exit hook follows its
// enter hook at once. GCC schedules the member stores of the outer constructor
// in front of that enter hook's call, and both chains read there, at the call
// and after it, then start at the OUTER constructor. GCC's DWARF has the bare
// name "ConPart" for both constructors, so the outer one was taken for the one
// that is entering, ConPartState::started for its host, and the record of the
// outer constructor went although that constructor was running.

namespace {

namespace con_inner {
struct ConPart {
    ConPart() {}
};
} // namespace con_inner

struct ConPart {
    explicit ConPart(int type_)
        : type(type_), flow{}, indent(0), count(0), long_key(false), part{} {}
    int type;
    int flow;
    std::size_t indent;
    std::size_t count;
    bool long_key;
    con_inner::ConPart part;
};

struct ConPartState {
    void started(int type);
    void after();
    std::vector<std::unique_ptr<ConPart>> parts;
};

NOINLINE void ConPartState::after() {
    std::puts("ConPartState::after");
}

NOINLINE void ConPartState::started(int type) {
    std::unique_ptr<ConPart> part(new ConPart(type));
    parts.push_back(std::move(part));
    after();
}

} // namespace

NOINLINE void con_marker_g() {
    std::puts("con_marker_g");
}

// --- H. a function of the same name that did jump out ---
// The two con_pace functions have internal linkage and one base name. The
// first is left by longjmp, then the second is entered in the same physical
// frame. The chains name con_pace_host as its host, and the record above the
// host's is dead. It has the entering function's name and belongs to another
// function, like the running constructor of G. What tells the two apart is
// where each inlined copy was called from: the chain entry taken for the
// second function is a copy called on another line than the first, so the
// first is not what that entry stood for, and its record goes.

NOINLINE void con_pace_child() {
    std::puts("con_pace_child");
}

namespace {

namespace con_first {
ALWAYS_INLINE void con_pace(int value) {
    if (value >= 0) {
        longjmp(con_jump_buffer, 1);
    }
}
} // namespace con_first

namespace con_second {
ALWAYS_INLINE void con_pace() { con_pace_child(); __asm__ volatile(""); }
} // namespace con_second

} // namespace

NOINLINE void con_pace_after() {
    std::puts("con_pace_after");
}

NOINLINE void con_pace_host(int value) {
    if (setjmp(con_jump_buffer) == 0) {
        con_first::con_pace(value);
    }
    con_second::con_pace();
    con_pace_after();
}

NOINLINE void con_marker_h() {
    std::puts("con_marker_h");
}

// --- I. a retry loop through two functions of one name ---
// The outer con_trial calls the inner one, which leaves by longjmp, and the
// host calls the outer one again from the same place. When it is entered the
// second time, the two dead records above the host's are its own earlier frame
// and a frame of its namesake. A function cannot be entered twice in one
// physical frame without having returned, unless it is inlined into itself,
// so its earlier frame is dead and the namesake above it with it: the three
// tries are siblings. Without that exception to the rule of scenario G each
// try was drawn under the one before.

namespace {

namespace con_deep {
ALWAYS_INLINE void con_trial(int value) {
    if (value >= 0) {
        longjmp(con_retry_buffer, 1);
    }
}
} // namespace con_deep

ALWAYS_INLINE void con_trial(int value) {
    con_sink = con_sink + value;
    con_deep::con_trial(value);
    __asm__ volatile("");
}

} // namespace

NOINLINE void con_trial_after() {
    std::puts("con_trial_after");
}

NOINLINE void con_trial_host(int value) {
    volatile int attempts = 0;
    setjmp(con_retry_buffer);
    if (attempts < 3) {
        attempts = attempts + 1;
        con_trial(value);
    }
    con_trial_after();
}

NOINLINE void con_marker_i() {
    std::puts("con_marker_i");
}

// --- J. what is left: the two functions are called on one source line ---
// Scenario H with both calls on one line. The debug information records a
// file and a line for every inlined copy and no column, so the dead con_lap
// may be the very copy the second one's chain starts with, as far as anyone
// can tell, and that is what the running constructor of G looks like. Its
// record stays: with GCC the second function is drawn under the first. The
// host's next call reclaims it. Clang's DWARF has a signature for each of the
// two functions, and the record goes at once.

NOINLINE void con_lap_child() {
    std::puts("con_lap_child");
}

namespace {

namespace con_one {
ALWAYS_INLINE void con_lap(int value) {
    if (value >= 0) {
        longjmp(con_jump_buffer, 1);
    }
}
} // namespace con_one

namespace con_two {
ALWAYS_INLINE void con_lap() { con_lap_child(); __asm__ volatile(""); }
} // namespace con_two

} // namespace

NOINLINE void con_lap_after() {
    std::puts("con_lap_after");
}

NOINLINE void con_lap_host(int value) {
    // Both calls on one line, on purpose.
    if (setjmp(con_jump_buffer) == 0) { con_one::con_lap(value); } con_two::con_lap();
    con_lap_after();
}

NOINLINE void con_marker_j() {
    std::puts("con_marker_j");
}

// --- K. a retry loop in which one overload only calls another of its name ---
// con_attempt(int) does nothing but call con_attempt(long), which is inlined
// into it and leaves by longjmp; the host calls con_attempt(int) again from the
// same place. The chain read behind the hook call of con_attempt(int) starts
// inside the inlined callee, and GCC's DWARF has one bare name for the two
// functions, so con_attempt reads as if it were inlined into itself: the
// chains cannot say that the earlier frame is dead, and each try was drawn
// under the one before. The hook call says it without them. A frame that
// enters through the hook call an earlier record came through, in the same
// physical frame, is the same code run again, and that record never reached
// its exit hook.

namespace {

ALWAYS_INLINE void con_attempt(long value) {
    con_sink = con_sink + static_cast<int>(value);
    if (value >= 0) {
        longjmp(con_retry_buffer, 1);
    }
}

NOINLINE void con_attempt(int value) {
    con_attempt(static_cast<long>(value));
    __asm__ volatile("");
}

} // namespace

NOINLINE void con_attempt_after() {
    std::puts("con_attempt_after");
}

NOINLINE void con_attempt_host(int value) {
    volatile int attempts = 0;
    setjmp(con_retry_buffer);
    if (attempts < 3) {
        attempts = attempts + 1;
        con_attempt(value);
    }
    con_attempt_after();
}

NOINLINE void con_marker_k() {
    std::puts("con_marker_k");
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
    {
        ConPartState state;
        for (int i = 0; i < 2; ++i) {
            state.started(i);
        }
        con_marker_g();
    }
    con_pace_host(argc);
    con_marker_h();
    con_trial_host(argc);
    con_marker_i();
    con_lap_host(argc);
    con_marker_j();
    con_attempt_host(argc);
    con_marker_k();
    return 0;
}
