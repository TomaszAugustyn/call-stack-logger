/*
 * Copyright © 2020-2026 Tomasz Augustyn
 * All rights reserved.
 *
 * Project Name: Call Stack Logger
 * GitHub: https://github.com/TomaszAugustyn/call-stack-logger
 * Contact Email: t.augustyn@poczta.fm
 */

/*
 * Unit tests for the frame-stack reconciliation rules in include/frameReconcile.h
 * (the LOG_EXCEPTIONS repair of positional enter/exit pairing after non-local
 * exits). The rules are pure functions over a record array, so every shape the
 * hooks can meet is built here from synthetic addresses: a stack growing
 * downward from STACK_TOP, one "frame" every 0x100 bytes.
 */

#include "frameReconcile.h"
#include <cstdint>
#include <deque>
#include <gtest/gtest.h>
#include <string>
#include <string_view>
#include <vector>

namespace {

// The record type the tests use; the tracer's own FrameRecord carries the same
// three fields (plus logging state the rules never look at).
struct Rec {
    const void* callee;
    const void* caller;
    const void* level;
};

const void* ptr(std::uintptr_t v) {
    return reinterpret_cast<const void*>(v);
}

// Synthetic code addresses (function entries and call sites).
const void* const FN_A = ptr(0x1000);
const void* const FN_B = ptr(0x2000);
const void* const FN_C = ptr(0x3000);
const void* const SITE_1 = ptr(0x1111);
const void* const SITE_2 = ptr(0x2222);
const void* const SITE_3 = ptr(0x3333);

// Synthetic stack: frame levels (canonical frame addresses) decreasing with depth.
constexpr std::uintptr_t STACK_TOP = 0x7fff'0000'0000;
const void* frame(int depth) {
    return ptr(STACK_TOP - static_cast<std::uintptr_t>(depth) * 0x100);
}

instrumentation::StackBounds whole_stack() {
    instrumentation::StackBounds b;
    b.lo = STACK_TOP - 0x10000;
    b.hi = STACK_TOP + 0x100;
    b.known = true;
    return b;
}

instrumentation::StackBounds unknown_stack() {
    return instrumentation::StackBounds{};
}

instrumentation::FrameKey key(const void* callee, const void* caller, const void* level) {
    instrumentation::FrameKey k;
    k.callee = callee;
    k.caller = caller;
    k.level = level;
    return k;
}

} // namespace

// -------- dead_records_on_enter --------

TEST(FrameReconcileTest, EnterWithNoRecordsPopsNothing) {
    std::vector<Rec> records;
    EXPECT_EQ(instrumentation::dead_records_on_enter(records.data(), 0, key(FN_A, SITE_1, frame(1)), whole_stack()),
              0u);
}

TEST(FrameReconcileTest, EnterOfDeeperFrameKeepsLiveAncestors) {
    // main at depth 0 calls A at depth 1: A is deeper (lower address), nothing is dead.
    std::vector<Rec> records = { { FN_A, SITE_1, frame(0) } };
    EXPECT_EQ(instrumentation::dead_records_on_enter(records.data(), records.size(),
                                                     key(FN_B, SITE_2, frame(1)), whole_stack()),
              0u);
}

TEST(FrameReconcileTest, EnterAboveRecordsReclaimsTheDeeperOnes) {
    // A(0) -> B(1) -> C(2); C longjmps back to A, which then enters D at depth 1:
    // C(2) is below D's level (dead); B(1) has the same level as D but a
    // different caller (its slot was reused): dead too. A(0) stays.
    std::vector<Rec> records = { { FN_A, SITE_1, frame(0) }, { FN_B, SITE_2, frame(1) },
                                 { FN_C, SITE_3, frame(2) } };
    EXPECT_EQ(instrumentation::dead_records_on_enter(records.data(), records.size(),
                                                     key(FN_C, SITE_1, frame(1)), whole_stack()),
              2u);
}

TEST(FrameReconcileTest, EnterWithEqualLevelAndEqualCallerIsAnInlineHost) {
    // B inlined into A: same level, same caller (A's return address).
    std::vector<Rec> records = { { FN_A, SITE_1, frame(1) } };
    EXPECT_EQ(instrumentation::dead_records_on_enter(records.data(), records.size(),
                                                     key(FN_B, SITE_1, frame(1)), whole_stack()),
              0u);
}

TEST(FrameReconcileTest, EnterFromTheSameCallSiteKeepsTheStaleRecord) {
    // A retry loop: leaf longjmps out, the loop calls it again from the SAME site
    // at the SAME level. Indistinguishable from an inlined recursive copy, so
    // the stale record is kept (reclaimed when the host exits).
    std::vector<Rec> records = { { FN_A, SITE_1, frame(0) }, { FN_B, SITE_2, frame(1) } };
    EXPECT_EQ(instrumentation::dead_records_on_enter(records.data(), records.size(),
                                                     key(FN_B, SITE_2, frame(1)), whole_stack()),
              0u);
}

TEST(FrameReconcileTest, EnterScanStopsAtTheFirstRecordItKeeps) {
    // A(0) -> B(1) -> C(2); C longjmps out and the SAME call site enters B again:
    // C is deeper (dead), B is equal with the same caller (kept), so exactly one
    // record is reclaimed even though A below it would also be "not deeper".
    std::vector<Rec> records = { { FN_A, SITE_1, frame(0) }, { FN_B, SITE_2, frame(1) },
                                 { FN_C, SITE_3, frame(2) } };
    EXPECT_EQ(instrumentation::dead_records_on_enter(records.data(), records.size(),
                                                     key(FN_B, SITE_2, frame(1)), whole_stack()),
              1u);
}

TEST(FrameReconcileTest, EnterNeverTouchesRecordsOffTheThreadStack) {
    // A fiber frame recorded at a level outside the thread stack, then the
    // thread stack resumes at depth 1: the fiber record is not "deeper", it is
    // foreign, and the scan stops there.
    const void* fiber_frame = ptr(0x5555'0000);
    std::vector<Rec> records = { { FN_A, SITE_1, frame(0) }, { FN_B, SITE_2, fiber_frame } };
    EXPECT_EQ(instrumentation::dead_records_on_enter(records.data(), records.size(),
                                                     key(FN_C, SITE_3, frame(1)), whole_stack()),
              0u);
}

TEST(FrameReconcileTest, EnterOffTheThreadStackPopsNothing) {
    // The entering frame itself runs on a fiber stack: no level reasoning.
    const void* fiber_frame = ptr(0x5555'0000);
    std::vector<Rec> records = { { FN_A, SITE_1, frame(0) }, { FN_B, SITE_2, frame(3) } };
    EXPECT_EQ(instrumentation::dead_records_on_enter(records.data(), records.size(),
                                                     key(FN_C, SITE_3, fiber_frame), whole_stack()),
              0u);
}

TEST(FrameReconcileTest, UnknownBoundsAssumeOneStack) {
    // pthread_getattr_np failed: every level counts as on-stack, the deeper
    // record is still reclaimed.
    std::vector<Rec> records = { { FN_A, SITE_1, frame(0) }, { FN_B, SITE_2, frame(2) } };
    EXPECT_EQ(instrumentation::dead_records_on_enter(records.data(), records.size(),
                                                     key(FN_C, SITE_3, frame(1)), unknown_stack()),
              1u);
}

// -------- dead_records_on_catch --------

TEST(FrameReconcileTest, CatchReclaimsEveryFrameBelowTheCatcher) {
    // catcher(1) -> mid(2) -> thrower(3); the exception is caught in catcher.
    std::vector<Rec> records = { { FN_A, SITE_1, frame(0) }, { FN_B, SITE_2, frame(1) },
                                 { FN_C, SITE_3, frame(2) }, { FN_C, SITE_3, frame(3) } };
    EXPECT_EQ(instrumentation::dead_records_on_catch(records.data(), records.size(), frame(1), whole_stack()),
              2u);
}

TEST(FrameReconcileTest, CatchKeepsTheCatcherAndItsInlinedFrames) {
    // Records at the catcher's own level (the catcher and functions inlined into
    // it) are never reclaimed by level.
    std::vector<Rec> records = { { FN_A, SITE_1, frame(1) }, { FN_B, SITE_1, frame(1) } };
    EXPECT_EQ(instrumentation::dead_records_on_catch(records.data(), records.size(), frame(1), whole_stack()),
              0u);
}

TEST(FrameReconcileTest, CatchOffTheThreadStackPopsNothing) {
    const void* fiber_frame = ptr(0x5555'0000);
    std::vector<Rec> records = { { FN_A, SITE_1, frame(0) }, { FN_B, SITE_2, frame(3) } };
    EXPECT_EQ(instrumentation::dead_records_on_catch(records.data(), records.size(), fiber_frame,
                                                     whole_stack()),
              0u);
}

// -------- exiting_record_index --------

TEST(FrameReconcileTest, ExitMatchesTheTopRecordExactly) {
    std::vector<Rec> records = { { FN_A, SITE_1, frame(0) }, { FN_B, SITE_2, frame(1) } };
    EXPECT_EQ(instrumentation::exiting_record_index(records.data(), records.size(),
                                                    key(FN_B, SITE_2, frame(1)), false, whole_stack()),
              1u);
}

TEST(FrameReconcileTest, ExitSkipsDeadRecordsAboveTheExitingFrame) {
    // B(1) -> C(2) -> C(3); the deep C frames longjmp'ed out and B returns first:
    // both C records sit above B's and are dead.
    std::vector<Rec> records = { { FN_A, SITE_1, frame(0) }, { FN_B, SITE_2, frame(1) },
                                 { FN_C, SITE_3, frame(2) }, { FN_C, SITE_3, frame(3) } };
    EXPECT_EQ(instrumentation::exiting_record_index(records.data(), records.size(),
                                                    key(FN_B, SITE_2, frame(1)), false, whole_stack()),
              1u);
}

TEST(FrameReconcileTest, ExitWithoutAnyRecordOfTheFramePopsNothing) {
    // No record carries the exiting frame's callee: its record was reclaimed
    // while it was still running, or the hook was called by hand. The answer
    // is "none" (the record count), not the top record, which belongs to
    // another frame.
    std::vector<Rec> records = { { FN_A, SITE_1, frame(0) }, { FN_B, SITE_2, frame(1) } };
    EXPECT_EQ(instrumentation::exiting_record_index(records.data(), records.size(),
                                                    key(FN_C, SITE_3, frame(2)), false, whole_stack()),
              records.size());
    // The same for a tail-called exit hook, for a frame at the level of a
    // record that is there, and with unknown stack bounds.
    EXPECT_EQ(instrumentation::exiting_record_index(records.data(), records.size(),
                                                    key(FN_C, SITE_3, frame(1)), true, whole_stack()),
              records.size());
    EXPECT_EQ(instrumentation::exiting_record_index(records.data(), records.size(),
                                                    key(FN_C, SITE_2, frame(1)), false, unknown_stack()),
              records.size());
}

TEST(FrameReconcileTest, ExitWithAnotherCallerTakesTheCalleesRecordAboveItsLevel) {
    // GCC split C: its start, with the enter hook, was copied into B (level 1),
    // so C's record has B's caller and B's level. The rest of C is a function
    // of its own at level 2, whose exit hook passes a return address inside B.
    const void* const inside_b = ptr(0x2040);
    std::vector<Rec> records = { { FN_A, SITE_1, frame(0) }, { FN_B, SITE_2, frame(1) },
                                 { FN_C, SITE_2, frame(1) } };
    EXPECT_EQ(instrumentation::exiting_record_index(records.data(), records.size(),
                                                    key(FN_C, inside_b, frame(2)), false, whole_stack()),
              2u);
    // A tail-called exit hook resolves to the level of B, the record's own.
    EXPECT_EQ(instrumentation::exiting_record_index(records.data(), records.size(),
                                                    key(FN_C, inside_b, frame(1)), true, whole_stack()),
              2u);
    // Records above it are dead, as for any exit: a frame the split-off part
    // called left by longjmp.
    records.push_back({ FN_A, inside_b, frame(3) });
    EXPECT_EQ(instrumentation::exiting_record_index(records.data(), records.size(),
                                                    key(FN_C, inside_b, frame(2)), false, whole_stack()),
              2u);
}

TEST(FrameReconcileTest, ExitWithAnotherCallerTakesTheInnermostActivationOfTheCallee) {
    // The split function is active twice (it calls itself through B): the
    // exit belongs to the activation entered last.
    const void* const inside_b = ptr(0x2040);
    std::vector<Rec> records = { { FN_B, SITE_1, frame(1) }, { FN_C, SITE_1, frame(1) },
                                 { FN_B, SITE_3, frame(3) }, { FN_C, SITE_3, frame(3) } };
    EXPECT_EQ(instrumentation::exiting_record_index(records.data(), records.size(),
                                                    key(FN_C, inside_b, frame(4)), false, whole_stack()),
              3u);
}

TEST(FrameReconcileTest, ExitWithAnotherCallerNeverTakesADeeperRecordOfTheCallee) {
    // The only record of the callee lies BELOW the exit's level: a deeper
    // activation that left without its exit hook, not the frame that exits.
    const void* const other_site = ptr(0x2040);
    std::vector<Rec> records = { { FN_A, SITE_1, frame(0) }, { FN_B, SITE_2, frame(1) },
                                 { FN_C, SITE_3, frame(3) } };
    EXPECT_EQ(instrumentation::exiting_record_index(records.data(), records.size(),
                                                    key(FN_C, other_site, frame(2)), false, whole_stack()),
              records.size());
    // With a live activation further out, that one is the frame.
    records.insert(records.begin() + 1, { FN_C, SITE_1, frame(1) });
    EXPECT_EQ(instrumentation::exiting_record_index(records.data(), records.size(),
                                                    key(FN_C, other_site, frame(2)), false, whole_stack()),
              1u);
}

TEST(FrameReconcileTest, ExitPrefersTheRecordWithItsOwnCaller) {
    // A record with the callee AND the caller is the frame, also when a
    // record with the callee alone lies above it (that one is dead then).
    const void* const other_site = ptr(0x2040);
    std::vector<Rec> records = { { FN_A, SITE_1, frame(0) }, { FN_C, SITE_3, frame(1) },
                                 { FN_C, other_site, frame(1) } };
    EXPECT_EQ(instrumentation::exiting_record_index(records.data(), records.size(),
                                                    key(FN_C, SITE_3, frame(1)), false, whole_stack()),
              1u);
}

TEST(FrameReconcileTest, ExitOfRecursionPicksTheInnermostLiveLevel) {
    // Three live levels of the same recursive call site; the innermost (top)
    // exits with its own address.
    std::vector<Rec> records = { { FN_A, SITE_1, frame(0) }, { FN_B, SITE_2, frame(1) },
                                 { FN_B, SITE_2, frame(2) }, { FN_B, SITE_2, frame(3) } };
    EXPECT_EQ(instrumentation::exiting_record_index(records.data(), records.size(),
                                                    key(FN_B, SITE_2, frame(3)), false, whole_stack()),
              3u);
}

TEST(FrameReconcileTest, ExitOfRecursionAfterLongjmpFindsTheLevelByAddress) {
    // Levels 2 and 3 longjmp'ed back into level 1, which now returns: its exit
    // hook resolves to level 1's own level, so the exact match is index 1 and
    // the two records above it are dead.
    std::vector<Rec> records = { { FN_A, SITE_1, frame(0) }, { FN_B, SITE_2, frame(1) },
                                 { FN_B, SITE_2, frame(2) }, { FN_B, SITE_2, frame(3) } };
    EXPECT_EQ(instrumentation::exiting_record_index(records.data(), records.size(),
                                                    key(FN_B, SITE_2, frame(1)), false, whole_stack()),
              1u);
}

TEST(FrameReconcileTest, TailCalledExitPicksTheClosestRecordBelow) {
    // void recursion at -O2: level 3's exit hook is tail-called, so it resolves
    // to level 2's level. Level 3's record is the closest one below it.
    std::vector<Rec> records = { { FN_A, SITE_1, frame(0) }, { FN_B, SITE_2, frame(1) },
                                 { FN_B, SITE_2, frame(2) }, { FN_B, SITE_2, frame(3) } };
    EXPECT_EQ(instrumentation::exiting_record_index(records.data(), records.size(),
                                                    key(FN_B, SITE_2, frame(2)), true, whole_stack()),
              3u);
}

TEST(FrameReconcileTest, TailCalledExitAfterLongjmpSkipsDeadDeeperLevels) {
    // Levels 2 and 3 are dead (longjmp into level 1); level 1's tail-called exit
    // hook resolves to level 0's level: level 1 is the closest below, levels 2
    // and 3 are further below and therefore dead.
    std::vector<Rec> records = { { FN_A, SITE_1, frame(0) }, { FN_B, SITE_2, frame(1) },
                                 { FN_B, SITE_2, frame(2) }, { FN_B, SITE_2, frame(3) } };
    EXPECT_EQ(instrumentation::exiting_record_index(records.data(), records.size(),
                                                    key(FN_B, SITE_2, frame(0)), true, whole_stack()),
              1u);
}

TEST(FrameReconcileTest, TailCalledExitWithNothingBelowKeepsTheTopmostMatch) {
    std::vector<Rec> records = { { FN_A, SITE_1, frame(0) }, { FN_B, SITE_2, frame(1) } };
    EXPECT_EQ(instrumentation::exiting_record_index(records.data(), records.size(),
                                                    key(FN_B, SITE_2, frame(1)), true, whole_stack()),
              1u);
}

TEST(FrameReconcileTest, ExitWithUnresolvedLevelTakesTheTopmostMatch) {
    // Neither an exact level (the exit hook site's level could not be resolved)
    // nor a tail call: the innermost live level of the run is the frame.
    std::vector<Rec> records = { { FN_A, SITE_1, frame(0) }, { FN_B, SITE_2, frame(1) },
                                 { FN_B, SITE_2, frame(2) } };
    EXPECT_EQ(instrumentation::exiting_record_index(records.data(), records.size(),
                                                    key(FN_B, SITE_2, ptr(STACK_TOP - 0x250)), false,
                                                    whole_stack()),
              2u);
}

TEST(FrameReconcileTest, ExitOnAForeignStackIsPositional) {
    // The exiting frame runs on a fiber stack: even though a matching record
    // exists further down, the tracer keeps its positional pop there.
    const void* fiber_frame = ptr(0x5555'0000);
    std::vector<Rec> records = { { FN_A, SITE_1, frame(0) }, { FN_B, SITE_2, frame(1) },
                                 { FN_C, SITE_3, fiber_frame } };
    EXPECT_EQ(instrumentation::exiting_record_index(records.data(), records.size(),
                                                    key(FN_B, SITE_2, ptr(0x5555'0100)), false,
                                                    whole_stack()),
              2u);
}

TEST(FrameReconcileTest, ExitWithForeignTopRecordIsPositional) {
    // A suspended fiber's record is on top while a thread-stack frame exits: the
    // positional pop of today is kept (that scenario is wrong today as well, and
    // stays exactly as wrong, never worse).
    const void* fiber_frame = ptr(0x5555'0000);
    std::vector<Rec> records = { { FN_A, SITE_1, frame(0) }, { FN_B, SITE_2, frame(1) },
                                 { FN_C, SITE_3, fiber_frame } };
    EXPECT_EQ(instrumentation::exiting_record_index(records.data(), records.size(),
                                                    key(FN_B, SITE_2, frame(1)), false, whole_stack()),
              2u);
}

// -------- helpers --------

TEST(FrameReconcileTest, OnThreadStackHonorsTheHalfOpenRange) {
    const instrumentation::StackBounds b = whole_stack();
    EXPECT_TRUE(instrumentation::on_thread_stack(b, ptr(b.lo)));
    EXPECT_TRUE(instrumentation::on_thread_stack(b, ptr(b.hi - 1)));
    EXPECT_FALSE(instrumentation::on_thread_stack(b, ptr(b.hi)));
    EXPECT_FALSE(instrumentation::on_thread_stack(b, ptr(b.lo - 1)));
    EXPECT_TRUE(instrumentation::on_thread_stack(unknown_stack(), ptr(0x1)));
}

// -------- inline chains --------

TEST(FrameReconcileTest, BaseNameStripsScopeParametersAndTemplates) {
    using instrumentation::function_base_name;
    EXPECT_EQ(function_base_name("exc_thrower()"), "exc_thrower");
    EXPECT_EQ(function_base_name("ns::A::foo(int) const"), "foo");
    EXPECT_EQ(function_base_name("std::vector<int, std::allocator<int> >::at(unsigned long)"), "at");
    EXPECT_EQ(function_base_name("middle"), "middle");
    EXPECT_EQ(function_base_name("host(int)"), "host");
    EXPECT_EQ(function_base_name("foo<int>(int)"), "foo<int>");
    EXPECT_EQ(function_base_name("ns::(anonymous namespace)::helper(char const*)"), "helper");
    EXPECT_EQ(function_base_name("A::operator()(int) const"), "operator()");
    EXPECT_EQ(function_base_name("A::operator<(A const&) const"), "operator<");
    EXPECT_EQ(function_base_name(""), "");
}

// A local entity — a lambda's operator(), a local class's member — is scoped by
// the enclosing function's full signature, whose parameter list is not the
// base name's cut point; a lambda's brace block is a scope component too.
// Before this rule the lambda's base name was the enclosing function's own.
TEST(FrameReconcileTest, BaseNameOfLocalEntitiesIsTheirOwn) {
    using instrumentation::function_base_name;
    EXPECT_EQ(function_base_name("host(int)::{lambda(int)#1}::operator()(int) const"), "operator()");
    EXPECT_EQ(function_base_name("main::{lambda(int)#1}::operator()(int) const"), "operator()");
    EXPECT_EQ(function_base_name("host(int)::$_0::operator()(int) const"), "operator()");
    EXPECT_EQ(function_base_name("host(int)::{lambda(auto:1)#2}::operator()<int>(int) const"),
              "operator()<int>");
    EXPECT_EQ(function_base_name("host(std::vector<int, std::allocator<int> >)::Local::method() const"),
              "method");
    EXPECT_EQ(function_base_name("host(void (*)(int))::{unnamed type#1}::method()"), "method");
    EXPECT_EQ(function_base_name("cooperator(int)"), "cooperator");
    EXPECT_EQ(function_base_name("std::operator<< <char>(std::ostream&, char const*)"), "operator<< <char>");
    EXPECT_EQ(function_base_name("broken(int"), "broken");
    EXPECT_EQ(function_base_name("{lambda"), "{lambda"); // unbalanced: returned as is
}

// The demangled name of a function template starts with its return type. With
// a scope in front of the name the last "::" already cuts it off; without one
// it used to stay ("void leave<int>"), and the name then matched nothing DWARF
// calls "leave<int>".
TEST(FrameReconcileTest, BaseNameDropsTheReturnTypeOfATemplate) {
    using instrumentation::function_base_name;
    EXPECT_EQ(function_base_name("void leave<int>(int)"), "leave<int>");
    EXPECT_EQ(function_base_name("unsigned long get<int>()"), "get<int>");
    EXPECT_EQ(function_base_name("std::vector<int, std::allocator<int> > make<int>(int)"), "make<int>");
    EXPECT_EQ(function_base_name("std::__cxx11::basic_string<char> ns::join<char>(char)"), "join<char>");
    EXPECT_EQ(function_base_name("void (anonymous namespace)::helper<int>(int)"), "helper<int>");
    EXPECT_EQ(function_base_name("void run_step<host(int)::{lambda()#1}>(host(int)::{lambda()#1})"),
              "run_step<host(int)::{lambda()#1}>");
    // An operator's own name keeps its spaces and starts at the keyword.
    EXPECT_EQ(function_base_name("bool operator==<int>(Box<int> const&, Box<int> const&)"),
              "operator==<int>");
    EXPECT_EQ(function_base_name("operator new(unsigned long)"), "operator new");
    EXPECT_EQ(function_base_name("A::operator unsigned long() const"), "operator unsigned long");
    EXPECT_EQ(function_base_name("std::ostream& operator<< <char>(std::ostream&, Box<char> const&)"),
              "operator<< <char>");
    // Names as DWARF has them for GCC's internal-linkage functions: no
    // parameter list, spaces only inside the template brackets.
    EXPECT_EQ(function_base_name("leave<int>"), "leave<int>");
    EXPECT_EQ(function_base_name("run_step<host(int)::<lambda()> >"), "run_step<host(int)::<lambda()> >");
    EXPECT_EQ(function_base_name("operator()"), "operator()");
}

TEST(FrameReconcileTest, DeadRecordsAboveMatchPopsOnlyAboveTheMatch) {
    // [A(0), H(1), X(1), Y(1)]: H is the live host at level 1, X and Y inlined
    // callees that never exited.
    std::vector<Rec> records = { { FN_A, SITE_1, frame(0) }, { FN_B, SITE_2, frame(1) },
                                 { FN_C, SITE_2, frame(1) }, { FN_C, SITE_2, frame(1) } };
    const auto is_host = [](const Rec& r) { return r.callee == FN_B; };
    EXPECT_EQ(instrumentation::dead_records_above_match(records.data(), records.size(), frame(1), is_host), 2u);
}

TEST(FrameReconcileTest, DeadRecordsAboveMatchIsZeroWithoutAMatchOrWhenTheMatchIsOnTop) {
    std::vector<Rec> records = { { FN_A, SITE_1, frame(0) }, { FN_B, SITE_2, frame(1) },
                                 { FN_C, SITE_2, frame(1) } };
    const auto never = [](const Rec&) { return false; };
    EXPECT_EQ(instrumentation::dead_records_above_match(records.data(), records.size(), frame(1), never), 0u);
    const auto top_is_it = [](const Rec& r) { return r.callee == FN_C; };
    EXPECT_EQ(instrumentation::dead_records_above_match(records.data(), records.size(), frame(1), top_is_it),
              0u);
    // The search never leaves the equal-level group: A at level 0 is not examined.
    const auto only_a = [](const Rec& r) { return r.callee == FN_A; };
    EXPECT_EQ(instrumentation::dead_records_above_match(records.data(), records.size(), frame(1), only_a), 0u);
}

// -------- a frame entered again through the same hook call --------

namespace {

// A record with the place its enter hook was called from. The tracer's own
// record has that field as well; the rule under test gets it through a
// predicate, so the three-field Rec above stays as it is.
struct HookRec {
    const void* callee;
    const void* caller;
    const void* level;
    const void* hook;
};

// Synthetic return addresses of enter hook calls: one per copy of a function.
const void* const HOOK_HOST = ptr(0x4010);
const void* const HOOK_LEAF = ptr(0x4110);
const void* const HOOK_LEAF_SECOND_COPY = ptr(0x4210);
const void* const HOOK_INNER = ptr(0x4310);
const void* const HOOK_OTHER = ptr(0x4410);

// What a frame of `callee`, called from `caller`, proves dead when it enters
// at `level` through the hook call that returns to `hook`.
std::size_t dead_from_same_hook_call(const std::vector<HookRec>& records, const void* callee,
                                     const void* caller, const void* level, const void* hook) {
    return instrumentation::dead_records_from_same_hook_call(
            records.data(), records.size(), key(callee, caller, level),
            [hook](const HookRec& record) { return record.hook == hook; });
}

} // namespace

TEST(FrameReconcileTest, SameHookCallWithNoRecordsPopsNothing) {
    EXPECT_EQ(dead_from_same_hook_call({}, FN_B, SITE_1, frame(1), HOOK_LEAF), 0u);
}

// A retry loop whose leaf is inlined into the host: [H(1), X(1)], and X is
// entered again through its own hook call in H's physical frame. The earlier
// X never reached its exit hook.
TEST(FrameReconcileTest, ARecordFromTheSameHookCallAtTheSameLevelIsDead) {
    const std::vector<HookRec> records = { { FN_A, SITE_1, frame(1), HOOK_HOST },
                                           { FN_B, SITE_1, frame(1), HOOK_LEAF } };
    EXPECT_EQ(dead_from_same_hook_call(records, FN_B, SITE_1, frame(1), HOOK_LEAF), 1u);
}

// The same loop with a leaf that is not inlined: [H(1), X(2)], and X is called
// again from the same place. The level rule keeps a record with the entering
// frame's level and caller, since a live inline host looks like that; the hook
// call tells the two apart.
TEST(FrameReconcileTest, AFrameCalledAgainFromTheSamePlaceLeavesItsEarlierRecordDead) {
    const std::vector<HookRec> records = { { FN_A, SITE_1, frame(1), HOOK_HOST },
                                           { FN_B, SITE_2, frame(2), HOOK_LEAF } };
    EXPECT_EQ(instrumentation::dead_records_on_enter(records.data(), records.size(),
                                                     key(FN_B, SITE_2, frame(2)), whole_stack()),
              0u);
    EXPECT_EQ(dead_from_same_hook_call(records, FN_B, SITE_2, frame(2), HOOK_LEAF), 1u);
}

// [H(1), X(1), Y(1), Z(1)]: Y ran inside X and Z inside Y when the jump left
// all three. X enters again: the records above its earlier one go with it.
TEST(FrameReconcileTest, EverythingAboveTheEarlierRecordIsDeadToo) {
    const std::vector<HookRec> records = { { FN_A, SITE_1, frame(1), HOOK_HOST },
                                           { FN_B, SITE_1, frame(1), HOOK_LEAF },
                                           { FN_C, SITE_1, frame(1), HOOK_INNER },
                                           { FN_C, SITE_1, frame(1), HOOK_OTHER } };
    EXPECT_EQ(dead_from_same_hook_call(records, FN_B, SITE_1, frame(1), HOOK_LEAF), 3u);
    // Entered through the hook call of the middle one, only that one and what
    // lies above it are known to be dead.
    EXPECT_EQ(dead_from_same_hook_call(records, FN_C, SITE_1, frame(1), HOOK_INNER), 2u);
}

// Two earlier records of the entering code cannot both be there where the rule
// ran at every entry. Should it happen all the same, the lower one decides.
TEST(FrameReconcileTest, TheLowestRecordFromTheHookCallDecides) {
    const std::vector<HookRec> records = { { FN_A, SITE_1, frame(1), HOOK_HOST },
                                           { FN_B, SITE_1, frame(1), HOOK_LEAF },
                                           { FN_C, SITE_1, frame(1), HOOK_INNER },
                                           { FN_B, SITE_1, frame(1), HOOK_LEAF } };
    EXPECT_EQ(dead_from_same_hook_call(records, FN_B, SITE_1, frame(1), HOOK_LEAF), 3u);
}

// The same function inlined at two places of the host, or inlined into itself:
// the record has the entering frame's callee, caller and level and came through
// ANOTHER hook call. It may be the running outer copy, so this rule says
// nothing; the inline chains decide.
TEST(FrameReconcileTest, AnotherCopyOfTheFunctionIsNotProvenDead) {
    const std::vector<HookRec> records = { { FN_A, SITE_1, frame(1), HOOK_HOST },
                                           { FN_B, SITE_1, frame(1), HOOK_LEAF } };
    EXPECT_EQ(dead_from_same_hook_call(records, FN_B, SITE_1, frame(1), HOOK_LEAF_SECOND_COPY), 0u);
}

// Recursion by calls: every level runs the same hook call in a frame of its
// own. A record of another level is a frame further out, and it is running.
TEST(FrameReconcileTest, TheSameHookCallAtAnotherLevelIsARunningFrame) {
    const std::vector<HookRec> records = { { FN_B, SITE_2, frame(1), HOOK_LEAF },
                                           { FN_B, SITE_2, frame(2), HOOK_LEAF } };
    EXPECT_EQ(dead_from_same_hook_call(records, FN_B, SITE_2, frame(3), HOOK_LEAF), 0u);
}

// Only the records of the entering frame's level at the top are looked at: a
// record below one of another level belongs to an outer physical frame.
TEST(FrameReconcileTest, TheSearchForTheHookCallStaysInTheTopGroupOfTheLevel) {
    const std::vector<HookRec> records = { { FN_B, SITE_1, frame(2), HOOK_LEAF },
                                           { FN_A, SITE_3, frame(1), HOOK_HOST },
                                           { FN_C, SITE_1, frame(2), HOOK_INNER } };
    EXPECT_EQ(dead_from_same_hook_call(records, FN_B, SITE_1, frame(2), HOOK_LEAF), 0u);
    // With the group's own records it is found.
    const std::vector<HookRec> group = { { FN_A, SITE_3, frame(1), HOOK_HOST },
                                         { FN_B, SITE_1, frame(2), HOOK_LEAF },
                                         { FN_C, SITE_1, frame(2), HOOK_INNER } };
    EXPECT_EQ(dead_from_same_hook_call(group, FN_B, SITE_1, frame(2), HOOK_LEAF), 2u);
}

// A hook call that two functions share (a compiler that moves identical call
// sequences into one place could make one), or a record whose caller differs:
// not the entering frame's code in the entering frame's physical frame.
TEST(FrameReconcileTest, TheHookCallAloneIsNotEnough) {
    const std::vector<HookRec> other_callee = { { FN_A, SITE_1, frame(1), HOOK_HOST },
                                                { FN_C, SITE_1, frame(1), HOOK_LEAF } };
    EXPECT_EQ(dead_from_same_hook_call(other_callee, FN_B, SITE_1, frame(1), HOOK_LEAF), 0u);
    const std::vector<HookRec> other_caller = { { FN_A, SITE_1, frame(1), HOOK_HOST },
                                                { FN_B, SITE_2, frame(1), HOOK_LEAF } };
    EXPECT_EQ(dead_from_same_hook_call(other_caller, FN_B, SITE_1, frame(1), HOOK_LEAF), 0u);
}

// The host of a retry loop called again from the same place after a jump left
// it and the leaf inlined into it: [C(0), H(1), X(1)], and H enters at level 1
// through its own hook call. Its earlier record and the leaf's go, so the
// leaf's next entry finds no record of an earlier run above the NEW host,
// which is running.
TEST(FrameReconcileTest, AHostCalledAgainTakesItsInlinedFramesAlong) {
    std::vector<HookRec> records = { { FN_C, SITE_3, frame(0), HOOK_OTHER },
                                     { FN_A, SITE_1, frame(1), HOOK_HOST },
                                     { FN_B, SITE_1, frame(1), HOOK_LEAF } };
    EXPECT_EQ(dead_from_same_hook_call(records, FN_A, SITE_1, frame(1), HOOK_HOST), 2u);
    records.resize(1);
    records.push_back({ FN_A, SITE_1, frame(1), HOOK_HOST });
    EXPECT_EQ(dead_from_same_hook_call(records, FN_B, SITE_1, frame(1), HOOK_LEAF), 0u);
}

// -------- the inline chains around an enter hook's call --------

namespace {

using instrumentation::ChainFunction;
using instrumentation::InlineEnterEvidence;

// A function DWARF names with a linkage name: the full signature is known.
ChainFunction with_signature(const std::string& name) {
    ChainFunction function;
    function.name = name;
    function.base = std::string(instrumentation::function_base_name(name));
    function.mangled = true;
    return function;
}

// A function DWARF names with a bare DW_AT_name (GCC's internal-linkage
// functions, C functions): only the base name is known.
ChainFunction bare(const std::string& name) {
    ChainFunction function;
    function.name = name;
    function.base = name;
    function.mangled = false;
    return function;
}

// The evidence two chains give about `function`, the function that is being
// entered as the debug information names it at its entry address: the chain
// inside the hook's call instruction and the chain at the first instruction
// after it.
// The library takes a chain as pointers to its entries (the resolver's are
// entries of its table of functions); the tests write chains as values. The
// chains have to outlive what is made from them.
std::vector<const ChainFunction*> pointers_to(const std::vector<ChainFunction>& chain) {
    std::vector<const ChainFunction*> pointers;
    for (const ChainFunction& entry : chain) {
        pointers.push_back(&entry);
    }
    return pointers;
}

InlineEnterEvidence evidence_for(const ChainFunction& function, const std::vector<ChainFunction>& at_call,
                                 const std::vector<ChainFunction>& after_call) {
    InlineEnterEvidence evidence;
    instrumentation::add_inline_reading(evidence, pointers_to(at_call), function);
    instrumentation::add_inline_reading(evidence, pointers_to(after_call), function);
    return evidence;
}

// add_inlined_copies for a chain written as values.
void add_copies(instrumentation::InlinedCopies& copies, const std::vector<ChainFunction>& chain,
                const ChainFunction& function, const std::vector<std::uint64_t>& numbers) {
    instrumentation::add_inlined_copies(copies, pointers_to(chain), function, numbers);
}

// A record that also has its function, as the tracer's FrameRecord does. The
// callee and the inlined copies matter to the namesake tests only.
struct NamedRec {
    const void* level;
    const ChainFunction* function;
    const void* callee = nullptr;
    const instrumentation::InlinedCopies* copies = nullptr;
};

const ChainFunction* function_of(const NamedRec& record) {
    return record.function;
}

// The base name of the record's function, null when nothing names it.
const std::string* name_of(const NamedRec& record) {
    return record.function == nullptr ? nullptr : &record.function->base;
}

// Host candidates known by their base names alone. The functions are kept for
// the life of the test program, like the resolver's.
std::vector<const ChainFunction*> bare_hosts(const std::vector<std::string>& names) {
    static std::deque<ChainFunction> kept;
    std::vector<const ChainFunction*> hosts;
    for (const std::string& name : names) {
        kept.push_back(bare(name));
        hosts.push_back(&kept.back());
    }
    return hosts;
}

// The base names of host candidates, in order.
std::vector<std::string> bases_of(const std::vector<const ChainFunction*>& hosts) {
    std::vector<std::string> bases;
    for (const ChainFunction* host : hosts) {
        bases.push_back(host->base);
    }
    return bases;
}

// Made-up numbers for inlined copies (see InlinedCopies::numbers).
constexpr std::uint64_t COPY_A = 0xa1;
constexpr std::uint64_t COPY_B = 0xb2;
constexpr std::uint64_t COPY_C = 0xc3;

instrumentation::InlinedCopies copies_of(std::vector<std::uint64_t> numbers) {
    instrumentation::InlinedCopies copies;
    copies.numbers = std::move(numbers);
    return copies;
}

const std::string NAME_STARTED = "started";
const std::string NAME_GROUP = "Group";
const std::string NAME_CHANGES = "Changes";
const std::string NAME_OTHER = "other";

// The same four as functions that are known by their base names alone, for
// the records.
const ChainFunction F_STARTED = bare(NAME_STARTED);
const ChainFunction F_GROUP = bare(NAME_GROUP);
const ChainFunction F_CHANGES = bare(NAME_CHANGES);
const ChainFunction F_OTHER = bare(NAME_OTHER);

} // namespace

TEST(FrameReconcileTest, ChainEntryNamesAFunctionByBaseNameAndSignature) {
    using instrumentation::chain_names_function;
    const ChainFunction group = with_signature("Group::Group(int)");
    EXPECT_TRUE(chain_names_function(with_signature("Group::Group(int)"), group));
    // An overload: same base name, another signature.
    EXPECT_FALSE(chain_names_function(with_signature("Group::Group(int, int)"), group));
    EXPECT_FALSE(chain_names_function(with_signature("State::started(int)"), group));
    // Bare DWARF names have no signature to compare: the base name decides.
    EXPECT_TRUE(chain_names_function(bare("helper"), bare("helper")));
    EXPECT_FALSE(chain_names_function(bare("other"), bare("helper")));
    // One side with a signature, one without (a function the debug information
    // does not name at its entry address is known by its symbol): base names.
    EXPECT_TRUE(chain_names_function(bare("helper"), with_signature("(anonymous namespace)::helper(int)")));
    EXPECT_TRUE(chain_names_function(with_signature("ns::helper(int)"), bare("helper")));
    // Nothing matches a function without a name.
    EXPECT_FALSE(chain_names_function(bare(""), bare("")));
    EXPECT_FALSE(chain_names_function(with_signature("Group::Group(int)"), ChainFunction{}));
}

TEST(FrameReconcileTest, ChainEntryNamesATemplateByTheNameDwarfHasForIt) {
    using instrumentation::chain_names_function;
    // GCC gives a function template with internal linkage a bare name with its
    // template arguments, at its entry address and in a chain alike. The
    // symbol table spells the two below "void leave<int>(int)" and
    // "void run_step<host(int)::{lambda()#1}>(host(int)::{lambda()#1})", which
    // is why the function is not searched for by the name a trace line prints.
    EXPECT_TRUE(chain_names_function(bare("leave<int>"), bare("leave<int>")));
    EXPECT_FALSE(chain_names_function(bare("leave<long>"), bare("leave<int>")));
    EXPECT_TRUE(chain_names_function(bare("run_step<host(int)::<lambda()> >"),
                                     bare("run_step<host(int)::<lambda()> >")));
}

TEST(FrameReconcileTest, ChainsThatStartAtTheFunctionNameItsHost) {
    // Both chains start at the entering function (Clang; GCC when nothing was
    // scheduled between the inline-entry marker and the hook call).
    const std::vector<ChainFunction> chain = { with_signature("Changes::Changes()"),
                                               with_signature("Group::Group(int)"),
                                               with_signature("State::started(int)") };
    const InlineEnterEvidence evidence = evidence_for(with_signature("Changes::Changes()"), chain, chain);
    EXPECT_TRUE(evidence.names_function);
    EXPECT_FALSE(evidence.nested_in_itself);
    EXPECT_EQ(bases_of(evidence.hosts), std::vector<std::string>({ "Group" }));
}

TEST(FrameReconcileTest, ChainAtTheCallThatStartsAtTheHostIsNotTakenForTheFunction) {
    // GCC, a constructor that sets members and then constructs one: the hook
    // call of the inner constructor counts as code of the outer one, so the
    // chain at the call lacks the entering function, and its second entry is
    // the host's host. Only the chain after the call names the function.
    const std::vector<ChainFunction> at_call = { with_signature("Group::Group(int)"),
                                                 with_signature("State::started(int)") };
    const std::vector<ChainFunction> after_call = { with_signature("Changes::Changes()"),
                                                    with_signature("Group::Group(int)"),
                                                    with_signature("State::started(int)") };
    const InlineEnterEvidence evidence =
            evidence_for(with_signature("Changes::Changes()"), at_call, after_call);
    EXPECT_TRUE(evidence.names_function);
    EXPECT_FALSE(evidence.nested_in_itself);
    EXPECT_EQ(bases_of(evidence.hosts), std::vector<std::string>({ "Group" }));
}

TEST(FrameReconcileTest, ChainThatStartsInsideAnInlinedCalleeStillNamesTheHost) {
    // The first instruction after the hook call already belongs to a function
    // inlined into the entering one.
    const std::vector<ChainFunction> at_call = { with_signature("Changes::Changes()"),
                                                 with_signature("Group::Group(int)") };
    const std::vector<ChainFunction> after_call = { with_signature("std::vector<int>::vector()"),
                                                    with_signature("Changes::Changes()"),
                                                    with_signature("Group::Group(int)") };
    const InlineEnterEvidence evidence =
            evidence_for(with_signature("Changes::Changes()"), at_call, after_call);
    EXPECT_TRUE(evidence.names_function);
    EXPECT_FALSE(evidence.nested_in_itself);
    EXPECT_EQ(bases_of(evidence.hosts), std::vector<std::string>({ "Group" }));
}

TEST(FrameReconcileTest, ChainsThatDoNotNameTheFunctionSayNothing) {
    const std::vector<ChainFunction> chain = { with_signature("Group::Group(int)"),
                                               with_signature("State::started(int)") };
    const InlineEnterEvidence evidence = evidence_for(with_signature("Changes::Changes()"), chain, chain);
    EXPECT_FALSE(evidence.names_function);
    EXPECT_FALSE(evidence.nested_in_itself);
    EXPECT_TRUE(evidence.hosts.empty());
    EXPECT_FALSE(evidence_for(with_signature("Changes::Changes()"), {}, {}).names_function);
}

TEST(FrameReconcileTest, FunctionThatIsNotInlinedHasNoHost) {
    const std::vector<ChainFunction> chain = { with_signature("State::started(int)") };
    const InlineEnterEvidence evidence = evidence_for(with_signature("State::started(int)"), chain, chain);
    EXPECT_TRUE(evidence.names_function);
    EXPECT_FALSE(evidence.nested_in_itself);
    EXPECT_TRUE(evidence.hosts.empty());
}

TEST(FrameReconcileTest, FunctionInlinedIntoItselfIsRecognized) {
    // GCC inlines recursion: the function follows itself in the chain.
    const std::vector<ChainFunction> chain = { with_signature("countdown(int)"),
                                               with_signature("countdown(int)"),
                                               with_signature("host()") };
    const InlineEnterEvidence evidence = evidence_for(with_signature("countdown(int)"), chain, chain);
    EXPECT_TRUE(evidence.names_function);
    EXPECT_TRUE(evidence.nested_in_itself);
    EXPECT_EQ(bases_of(evidence.hosts), std::vector<std::string>({ "countdown", "host" }));
}

TEST(FrameReconcileTest, DelegatingConstructorIsToldFromItsTargetBySignature) {
    // Deleg(int) delegates to Deleg(int, int); the target is being entered and
    // the chain at its hook call starts at the delegating constructor (GCC).
    const std::vector<ChainFunction> at_call = { with_signature("Deleg::Deleg(int)"),
                                                 with_signature("host(int)") };
    const std::vector<ChainFunction> after_call = { with_signature("Deleg::Deleg(int, int)"),
                                                    with_signature("Deleg::Deleg(int)"),
                                                    with_signature("host(int)") };
    const InlineEnterEvidence evidence =
            evidence_for(with_signature("Deleg::Deleg(int, int)"), at_call, after_call);
    EXPECT_TRUE(evidence.names_function);
    EXPECT_FALSE(evidence.nested_in_itself);
    EXPECT_EQ(bases_of(evidence.hosts), std::vector<std::string>({ "Deleg" }));
}

TEST(FrameReconcileTest, SameNamedFunctionsWithoutSignaturesLeaveSeveralCandidates) {
    // Two overloads with internal linkage under GCC: DWARF has the bare name
    // "twice" for both, so the chain at the call (which starts at the host)
    // looks as if it started at the entering function.
    const std::vector<ChainFunction> at_call = { bare("twice"), bare("host") };
    const std::vector<ChainFunction> after_call = { bare("twice"), bare("twice"), bare("host") };
    const InlineEnterEvidence evidence = evidence_for(bare("twice"), at_call, after_call);
    EXPECT_TRUE(evidence.names_function);
    EXPECT_TRUE(evidence.nested_in_itself);
    EXPECT_EQ(bases_of(evidence.hosts), std::vector<std::string>({ "host", "twice" }));
}

TEST(FrameReconcileTest, DeadRecordsAboveHostsCountsAboveTheOneHost) {
    // [started(1), Group(1), dead(1), dead(1)]: Group is the host.
    std::vector<NamedRec> records = { { frame(0), &F_OTHER },
                                      { frame(1), &F_STARTED },
                                      { frame(1), &F_GROUP },
                                      { frame(1), &F_CHANGES },
                                      { frame(1), &F_CHANGES } };
    EXPECT_EQ(instrumentation::dead_records_above_hosts(records.data(), records.size(), frame(1),
                                                        bare_hosts({ "Group" }), function_of),
              2u);
    // The host is on top: nothing above it.
    records.resize(3);
    EXPECT_EQ(instrumentation::dead_records_above_hosts(records.data(), records.size(), frame(1),
                                                        bare_hosts({ "Group" }), function_of),
              0u);
}

TEST(FrameReconcileTest, DeadRecordsAboveHostsTakesWhatEveryCandidateAgreesOn) {
    // [started(1), Group(1), Changes(1)]: "started" as the host would reclaim
    // Group and Changes, "Group" only Changes. Group may be alive, so one goes.
    std::vector<NamedRec> records = { { frame(1), &F_STARTED },
                                      { frame(1), &F_GROUP },
                                      { frame(1), &F_CHANGES } };
    EXPECT_EQ(instrumentation::dead_records_above_hosts(records.data(), records.size(), frame(1),
                                                        bare_hosts({ "started", "Group" }),
                                                        function_of),
              1u);
    EXPECT_EQ(instrumentation::dead_records_above_hosts(records.data(), records.size(), frame(1),
                                                        bare_hosts({ "Group", "started" }),
                                                        function_of),
              1u);
}

TEST(FrameReconcileTest, DeadRecordsAboveHostsIsZeroWhenACandidateHasNoRecordOrNoneExists) {
    const ChainFunction* const no_name = nullptr;
    std::vector<NamedRec> records = { { frame(1), &F_STARTED },
                                      { frame(1), no_name }, // an unlogged frame: no name
                                      { frame(1), &F_CHANGES } };
    // No candidate: nothing is known.
    EXPECT_EQ(instrumentation::dead_records_above_hosts(records.data(), records.size(), frame(1),
                                                        bare_hosts({}), function_of),
              0u);
    // One candidate has no record in the group: nothing is known either, even
    // though the other one would reclaim two records.
    EXPECT_EQ(instrumentation::dead_records_above_hosts(records.data(), records.size(), frame(1),
                                                        bare_hosts({ "started", "Group" }),
                                                        function_of),
              0u);
    EXPECT_EQ(instrumentation::dead_records_above_hosts(records.data(), records.size(), frame(1),
                                                        bare_hosts({ "started" }), function_of),
              2u);
    // The search stays inside the group of the level.
    EXPECT_EQ(instrumentation::dead_records_above_hosts(records.data(), records.size(), frame(2),
                                                        bare_hosts({ "started" }), function_of),
              0u);
}

// -------- a function found by its base name alone, and its namesakes --------

TEST(FrameReconcileTest, FunctionFoundByItsBaseNameAloneIsRemembered) {
    const std::vector<ChainFunction> bare_chain = { bare("Group"), bare("started") };
    const std::vector<ChainFunction> signed_chain = { with_signature("Group::Group(int)"),
                                                      with_signature("State::started(int)") };
    // Neither side has a signature (GCC, both functions with internal linkage).
    EXPECT_EQ(evidence_for(bare("Group"), bare_chain, bare_chain).found_by_base, "Group");
    // One side has none: the entering function, or the chain entry.
    EXPECT_EQ(evidence_for(bare("Group"), signed_chain, signed_chain).found_by_base, "Group");
    EXPECT_EQ(evidence_for(with_signature("Group::Group(int)"), bare_chain, bare_chain).found_by_base,
              "Group");
    // Both have one and they agree: the entry is the function, nothing to remember.
    const InlineEnterEvidence by_signature
            = evidence_for(with_signature("Group::Group(int)"), signed_chain, signed_chain);
    EXPECT_TRUE(by_signature.names_function);
    EXPECT_TRUE(by_signature.found_by_base.empty());
    // One chain is enough.
    EXPECT_EQ(evidence_for(with_signature("Group::Group(int)"), signed_chain, bare_chain).found_by_base,
              "Group");
    // Not found at all: nothing to remember either.
    EXPECT_TRUE(evidence_for(bare("Changes"), bare_chain, bare_chain).found_by_base.empty());
}

TEST(FrameReconcileTest, ChainsGiveTheInlinedCopiesTakenForTheFunction) {
    using instrumentation::InlinedCopies;
    const std::vector<ChainFunction> chain = { bare("Group"), bare("started"), bare("main") };
    const std::vector<std::uint64_t> numbers = { COPY_A, COPY_B, 0 };
    // Both chains start at the function and name the same copy.
    InlinedCopies copies;
    add_copies(copies, chain, bare("Group"), numbers);
    add_copies(copies, chain, bare("Group"), numbers);
    EXPECT_EQ(copies.numbers, std::vector<std::uint64_t>({ COPY_A }));
    EXPECT_FALSE(copies.incomplete);
    // The chain after the call starts inside an inlined callee: the function
    // is one entry further out, and it is still the same copy.
    const std::vector<ChainFunction> inside_callee = { bare("leaf"), bare("Group"), bare("started"),
                                                       bare("main") };
    add_copies(copies, inside_callee, bare("Group"), { COPY_C, COPY_A, COPY_B, 0 });
    EXPECT_EQ(copies.numbers, std::vector<std::uint64_t>({ COPY_A }));
    // A chain that does not name the function says nothing about its copy.
    add_copies(copies, { bare("started"), bare("main") }, bare("Group"), { COPY_B, 0 });
    EXPECT_EQ(copies.numbers, std::vector<std::uint64_t>({ COPY_A }));
    EXPECT_FALSE(copies.incomplete);
    // A function of that name inlined into another one: two occurrences, two copies.
    InlinedCopies nested;
    add_copies(nested, { bare("Group"), bare("Group"), bare("started") }, bare("Group"),
                       { COPY_C, COPY_A, 0 });
    EXPECT_EQ(nested.numbers, std::vector<std::uint64_t>({ COPY_C, COPY_A }));
    EXPECT_FALSE(nested.incomplete);
    // A function with a signature is found by it: the overload is not its copy.
    InlinedCopies by_signature;
    add_copies(by_signature,
                       { with_signature("Deleg::Deleg(int, int)"), with_signature("Deleg::Deleg(int)"),
                         bare("host") },
                       with_signature("Deleg::Deleg(int, int)"), { COPY_A, COPY_B, 0 });
    EXPECT_EQ(by_signature.numbers, std::vector<std::uint64_t>({ COPY_A }));
}

TEST(FrameReconcileTest, AnOccurrenceWithoutItsNumberLeavesTheCopiesIncomplete) {
    using instrumentation::InlinedCopies;
    const std::vector<ChainFunction> chain = { bare("Group"), bare("started"), bare("main") };
    // A copy whose call sites are not all known.
    InlinedCopies unknown;
    add_copies(unknown, chain, bare("Group"), { 0, COPY_B, 0 });
    EXPECT_TRUE(unknown.numbers.empty());
    EXPECT_TRUE(unknown.incomplete);
    // The physical function, the last entry, is no copy.
    InlinedCopies physical;
    add_copies(physical, chain, bare("main"), { COPY_A, COPY_B, 0 });
    EXPECT_TRUE(physical.incomplete);
    // Fewer numbers than entries.
    InlinedCopies short_list;
    add_copies(short_list, chain, bare("started"), { COPY_A });
    EXPECT_TRUE(short_list.incomplete);
    // One known and one unknown occurrence: the known one is kept, and the
    // list says that it is not all.
    InlinedCopies mixed;
    add_copies(mixed, chain, bare("Group"), { COPY_A, COPY_B, 0 });
    add_copies(mixed, chain, bare("Group"), { 0, COPY_B, 0 });
    EXPECT_EQ(mixed.numbers, std::vector<std::uint64_t>({ COPY_A }));
    EXPECT_TRUE(mixed.incomplete);
}

TEST(FrameReconcileTest, TwoListsMayBeOneInlinedCopyWhenTheyShareOneOrOneIsNotKnown) {
    using instrumentation::InlinedCopies;
    using instrumentation::may_be_one_inlined_copy;
    const InlinedCopies a = copies_of({ COPY_A });
    const InlinedCopies b = copies_of({ COPY_B });
    const InlinedCopies a_and_c = copies_of({ COPY_C, COPY_A });
    const InlinedCopies none = copies_of({});
    InlinedCopies incomplete = copies_of({ COPY_B });
    incomplete.incomplete = true;
    EXPECT_TRUE(may_be_one_inlined_copy(&a, &a));
    EXPECT_FALSE(may_be_one_inlined_copy(&a, &b));
    EXPECT_TRUE(may_be_one_inlined_copy(&a, &a_and_c));
    EXPECT_TRUE(may_be_one_inlined_copy(&a_and_c, &a));
    EXPECT_FALSE(may_be_one_inlined_copy(&b, &a_and_c));
    // Not known: nothing read, no copy, or not all of them.
    EXPECT_TRUE(may_be_one_inlined_copy(&a, nullptr));
    EXPECT_TRUE(may_be_one_inlined_copy(nullptr, &a));
    EXPECT_TRUE(may_be_one_inlined_copy(&a, &none));
    EXPECT_TRUE(may_be_one_inlined_copy(&none, &a));
    EXPECT_TRUE(may_be_one_inlined_copy(&a, &incomplete));
    EXPECT_TRUE(may_be_one_inlined_copy(&incomplete, &a));
}

namespace {

// namesake_may_be_running for a function named `base` (callee `callee`) whose
// chain entry is one of the copies `entering`: a record may be that entry
// when the two lists may be one copy.
bool may_run(const std::vector<NamedRec>& records, std::size_t dead, const std::string& base,
             const void* callee, const instrumentation::InlinedCopies* entering) {
    return instrumentation::namesake_may_be_running(
            records.data(), records.size(), dead, base, callee, name_of,
            [entering](const NamedRec& record) {
                return instrumentation::may_be_one_inlined_copy(entering, record.copies);
            });
}

} // namespace

TEST(FrameReconcileTest, NamesakeAmongTheDeadRecordsMayBeRunning) {
    // [other, started, Group of FN_B]: the entering function is another Group,
    // FN_C. Nothing is known about the inlined copies.
    std::vector<NamedRec> records = { { frame(0), &F_OTHER, FN_A },
                                      { frame(1), &F_STARTED, FN_A },
                                      { frame(1), &F_GROUP, FN_B } };
    EXPECT_TRUE(may_run(records, 1, NAME_GROUP, FN_C, nullptr));
    // Another name.
    EXPECT_FALSE(may_run(records, 1, NAME_CHANGES, FN_C, nullptr));
    // Nothing is about to be reclaimed.
    EXPECT_FALSE(may_run(records, 0, NAME_GROUP, FN_C, nullptr));
    // Only the records that are about to go are looked at.
    records.push_back({ frame(1), &F_CHANGES, FN_A });
    EXPECT_FALSE(may_run(records, 1, NAME_GROUP, FN_C, nullptr));
    EXPECT_TRUE(may_run(records, 2, NAME_GROUP, FN_C, nullptr));
    // A count beyond the stack is the whole stack.
    EXPECT_TRUE(may_run(records, 99, NAME_GROUP, FN_C, nullptr));
    // A record without a name is nobody's namesake.
    const ChainFunction* const no_name = nullptr;
    const std::vector<NamedRec> nameless = { { frame(1), &F_STARTED, FN_A }, { frame(1), no_name, FN_B } };
    EXPECT_FALSE(may_run(nameless, 1, NAME_GROUP, FN_C, nullptr));
}

TEST(FrameReconcileTest, OnlyNamesakesAreAskedWhichCopyTheyAre) {
    // The question costs lookups, so it must be put to namesakes only, and
    // not again once one of them may be running.
    const std::vector<NamedRec> records = { { frame(1), &F_STARTED, FN_A },
                                            { frame(1), &F_GROUP, FN_B },
                                            { frame(1), &F_CHANGES, FN_A },
                                            { frame(1), &F_GROUP, FN_A } };
    std::vector<const void*> asked;
    const bool running = instrumentation::namesake_may_be_running(
            records.data(), records.size(), 4, NAME_GROUP, FN_C, name_of, [&asked](const NamedRec& record) {
                asked.push_back(record.callee);
                return true;
            });
    EXPECT_TRUE(running);
    EXPECT_EQ(asked, std::vector<const void*>({ FN_B }));
    asked.clear();
    EXPECT_FALSE(instrumentation::namesake_may_be_running(
            records.data(), records.size(), 4, NAME_GROUP, FN_C, name_of, [&asked](const NamedRec& record) {
                asked.push_back(record.callee);
                return false;
            }));
    EXPECT_EQ(asked, std::vector<const void*>({ FN_B, FN_A }));
}

TEST(FrameReconcileTest, NamesakeThatIsAnotherInlinedCopyIsNotTheRunningHost) {
    using instrumentation::InlinedCopies;
    // [started, Group of FN_B, whose own enter found the copy COPY_B].
    const InlinedCopies of_record = copies_of({ COPY_B });
    const std::vector<NamedRec> records = { { frame(1), &F_STARTED, FN_A },
                                            { frame(1), &F_GROUP, FN_B, &of_record } };
    // The entry taken for the entering function is another copy: the record
    // is a dead frame of that name, not what the entry stood for.
    const InlinedCopies elsewhere = copies_of({ COPY_A });
    EXPECT_FALSE(may_run(records, 1, NAME_GROUP, FN_C, &elsewhere));
    // The same copy: the chain entry was this record's function, the host.
    const InlinedCopies same = copies_of({ COPY_B });
    const InlinedCopies same_among_two = copies_of({ COPY_A, COPY_B });
    EXPECT_TRUE(may_run(records, 1, NAME_GROUP, FN_C, &same));
    EXPECT_TRUE(may_run(records, 1, NAME_GROUP, FN_C, &same_among_two));
    // The entering side does not know its copy: it may be the host.
    EXPECT_TRUE(may_run(records, 1, NAME_GROUP, FN_C, nullptr));
    // The record does not know its copy: it may be the host.
    const std::vector<NamedRec> unknown = { { frame(1), &F_STARTED, FN_A },
                                            { frame(1), &F_GROUP, FN_B } };
    EXPECT_TRUE(may_run(unknown, 1, NAME_GROUP, FN_C, &elsewhere));
    // Two namesakes among the dead records: one that may be the host is enough.
    const InlinedCopies of_other = copies_of({ COPY_A });
    const std::vector<NamedRec> two = { { frame(1), &F_STARTED, FN_A },
                                        { frame(1), &F_GROUP, FN_B, &of_other },
                                        { frame(1), &F_GROUP, FN_A, &of_record } };
    EXPECT_TRUE(may_run(two, 2, NAME_GROUP, FN_C, &elsewhere));
    const InlinedCopies third = copies_of({ COPY_C });
    EXPECT_FALSE(may_run(two, 2, NAME_GROUP, FN_C, &third));
}

TEST(FrameReconcileTest, EarlierFrameOfTheEnteringFunctionMakesTheNamesakeDead) {
    // A retry loop through two functions named Group, the inner one (FN_B)
    // inlined into the outer one (FN_C): [started, outer Group, inner Group],
    // both left by longjmp, and the outer one is entered again. Its own
    // earlier frame is among the dead records, so the namesake above it is
    // dead too, whatever is known about the copies.
    const std::vector<NamedRec> records = { { frame(1), &F_STARTED, FN_A },
                                            { frame(1), &F_GROUP, FN_C },
                                            { frame(1), &F_GROUP, FN_B } };
    EXPECT_FALSE(may_run(records, 2, NAME_GROUP, FN_C, nullptr));
    // The earlier frame lies below the records that are about to go: it says
    // nothing about them.
    EXPECT_TRUE(may_run(records, 1, NAME_GROUP, FN_C, nullptr));
    // The dead record is the entering function's own and nothing else: no namesake.
    EXPECT_FALSE(may_run(records, 1, NAME_GROUP, FN_B, nullptr));
    // The earlier frame lies ABOVE a namesake that may be running: all go as well.
    const std::vector<NamedRec> above = { { frame(1), &F_STARTED, FN_A },
                                          { frame(1), &F_GROUP, FN_B },
                                          { frame(1), &F_GROUP, FN_C } };
    EXPECT_FALSE(may_run(above, 2, NAME_GROUP, FN_C, nullptr));
}

TEST(FrameReconcileTest, HostTakenForTheEnteringFunctionKeepsItsRecord) {
    using instrumentation::InlinedCopies;
    // Two types named Group with internal linkage, one a member of the other,
    // under GCC: both chains at the enter of the inner constructor start at the
    // OUTER one, whose bare name is the inner one's too. The entry that is
    // taken for the inner constructor is the outer one's own inlined copy.
    const std::vector<ChainFunction> chain = { bare("Group"), bare("started") };
    const InlineEnterEvidence evidence = evidence_for(bare("Group"), chain, chain);
    EXPECT_TRUE(evidence.names_function);
    EXPECT_FALSE(evidence.nested_in_itself);
    EXPECT_EQ(bases_of(evidence.hosts), std::vector<std::string>({ "started" }));
    EXPECT_EQ(evidence.found_by_base, "Group");
    InlinedCopies entering;
    add_copies(entering, chain, bare("Group"), { COPY_A, 0 });
    add_copies(entering, chain, bare("Group"), { COPY_A, 0 });
    // [started, outer Group]: the candidate "started" puts the outer
    // constructor's record among the dead ones. Its own enter read the same
    // chain and found the same copy for it.
    const InlinedCopies of_outer = entering;
    const std::vector<NamedRec> records = { { frame(1), &F_STARTED, FN_A },
                                            { frame(1), &F_GROUP, FN_B, &of_outer } };
    const std::size_t dead = instrumentation::dead_records_above_hosts(records.data(), records.size(),
                                                                       frame(1), evidence.hosts, function_of);
    EXPECT_EQ(dead, 1u);
    // It has the entering function's name, is another function and the same
    // copy: nothing goes.
    EXPECT_TRUE(may_run(records, dead, evidence.found_by_base, FN_C, &entering));
}

TEST(FrameReconcileTest, DeadNamesakeCalledFromAnotherPlaceStillGoes) {
    using instrumentation::InlinedCopies;
    // Two lambdas of one function, the first left by longjmp, the second
    // entered right after it: [host, first operator() (dead)]. The chains at
    // the second one's enter start at the second one, a copy called from
    // another line than the first.
    const ChainFunction name_host = bare("host");
    const ChainFunction name_call = bare("operator()");
    const std::vector<ChainFunction> chain = { bare("operator()"), bare("host") };
    const InlineEnterEvidence evidence = evidence_for(bare("operator()"), chain, chain);
    EXPECT_EQ(evidence.found_by_base, "operator()");
    InlinedCopies entering;
    add_copies(entering, chain, bare("operator()"), { COPY_B, 0 });
    const InlinedCopies of_first = copies_of({ COPY_A });
    const std::vector<NamedRec> records = { { frame(1), &name_host, FN_A },
                                            { frame(1), &name_call, FN_B, &of_first } };
    const std::size_t dead = instrumentation::dead_records_above_hosts(records.data(), records.size(),
                                                                       frame(1), evidence.hosts, function_of);
    EXPECT_EQ(dead, 1u);
    EXPECT_FALSE(may_run(records, dead, evidence.found_by_base, FN_C, &entering));
    // An outer lambda that called an inner one, both left by the jump, then
    // a third lambda of the host: [host, outer (dead), inner (dead)]. The
    // inner one's enter found two copies of that name, itself and the outer
    // one. Neither is the third lambda's.
    const InlinedCopies of_inner = copies_of({ COPY_C, COPY_A });
    const std::vector<NamedRec> nested = { { frame(1), &name_host, FN_A },
                                           { frame(1), &name_call, FN_B, &of_first },
                                           { frame(1), &name_call, FN_A, &of_inner } };
    EXPECT_FALSE(may_run(nested, 2, evidence.found_by_base, FN_C, &entering));
}

TEST(FrameReconcileTest, DeadRecordOfAnotherNameStillGoesForAFunctionKnownByItsBaseName) {
    // An inlined function with internal linkage entered right after another
    // one jumped out: [host, jumper(dead)]. The entering function is known by
    // its base name alone, but no record that is about to go has that name.
    const ChainFunction name_host = bare("host");
    const ChainFunction name_jumper = bare("jumper");
    const std::vector<ChainFunction> chain = { bare("next"), bare("host") };
    const InlineEnterEvidence evidence = evidence_for(bare("next"), chain, chain);
    EXPECT_EQ(evidence.found_by_base, "next");
    const std::vector<NamedRec> records = { { frame(1), &name_host, FN_A },
                                            { frame(1), &name_jumper, FN_B } };
    const std::size_t dead = instrumentation::dead_records_above_hosts(records.data(), records.size(),
                                                                       frame(1), evidence.hosts, function_of);
    EXPECT_EQ(dead, 1u);
    EXPECT_FALSE(may_run(records, dead, evidence.found_by_base, FN_C, nullptr));
}

// -------- two functions of one base name that both have a signature --------

TEST(FrameReconcileTest, SameFunctionIsTheSamePointerOrTheSameNameAsFarAsItIsKnown) {
    using instrumentation::same_function;
    const ChainFunction outer = with_signature("parse(int)");
    const ChainFunction inner = with_signature("detail::parse(int)");
    // The resolver hands out one object per function: the usual case.
    EXPECT_TRUE(same_function(&outer, &outer));
    // Another object with the same signature: GCC's debug information has two
    // linkage names for one constructor (inlined "C4", out of line "C2"), which
    // read the same once demangled.
    const ChainFunction outer_again = with_signature("parse(int)");
    EXPECT_TRUE(same_function(&outer_again, &outer));
    // One base name, two signatures: two functions.
    EXPECT_FALSE(same_function(&inner, &outer));
    EXPECT_FALSE(same_function(&outer, &inner));
    const ChainFunction overload = with_signature("parse(int, int)");
    EXPECT_FALSE(same_function(&overload, &outer));
    // Without a signature on either side the base name decides, as it always
    // did.
    const ChainFunction bare_parse = bare("parse");
    const ChainFunction bare_parse_again = bare("parse");
    EXPECT_TRUE(same_function(&bare_parse, &bare_parse));
    EXPECT_TRUE(same_function(&bare_parse_again, &bare_parse));
    // A signature on one side only: two functions. The debug information names
    // one function one way.
    EXPECT_FALSE(same_function(&bare_parse, &outer));
    EXPECT_FALSE(same_function(&inner, &bare_parse));
    // Another base name, or no name at all.
    const ChainFunction other = with_signature("load(int)");
    EXPECT_FALSE(same_function(&other, &outer));
    const ChainFunction nameless;
    EXPECT_FALSE(same_function(&nameless, &nameless));
    EXPECT_FALSE(same_function(nullptr, &outer));
    EXPECT_FALSE(same_function(&outer, nullptr));
    EXPECT_FALSE(same_function(nullptr, nullptr));
}

TEST(FrameReconcileTest, DeadRecordOfAnInlinedNamesakeDoesNotHideItsHost) {
    // parse(int) forwards to detail::parse(int), which is inlined into it and
    // was left by an exception: [main, parse, detail::parse (dead)]. Then
    // parse() catches, or makes a call of its own. The rule looks for the
    // record of the function the catch or the call site lies in, parse(int),
    // from the top. By base name alone it stopped at the dead record, found
    // nothing above it and reclaimed nothing.
    const ChainFunction f_main = with_signature("main");
    const ChainFunction outer = with_signature("parse(int)");
    const ChainFunction inner = with_signature("detail::parse(int)");
    const std::vector<NamedRec> records = { { frame(0), &f_main },
                                            { frame(1), &outer },
                                            { frame(1), &inner } };
    const ChainFunction wanted = with_signature("parse(int)");
    const auto is_wanted = [&wanted](const NamedRec& record) {
        return instrumentation::same_function(record.function, &wanted);
    };
    EXPECT_EQ(instrumentation::dead_records_above_match(records.data(), records.size(), frame(1), is_wanted), 1u);
    // The same for an inline host: something entered in parse()'s frame whose
    // chain names parse(int) as its host.
    EXPECT_EQ(instrumentation::dead_records_above_hosts(records.data(), records.size(), frame(1),
                                                        std::vector<const ChainFunction*>({ &wanted }),
                                                        function_of),
              1u);

    // Looked for from inside the inlined function while it runs, the record on
    // top is its own: nothing is dead.
    const ChainFunction wanted_inner = with_signature("detail::parse(int)");
    const auto is_inner = [&wanted_inner](const NamedRec& record) {
        return instrumentation::same_function(record.function, &wanted_inner);
    };
    EXPECT_EQ(instrumentation::dead_records_above_match(records.data(), records.size(), frame(1), is_inner), 0u);

    // Without signatures (GCC, both with internal linkage) the two cannot be
    // told apart, and the record on top is taken, as before.
    const ChainFunction bare_outer = bare("parse");
    const ChainFunction bare_inner = bare("parse");
    const std::vector<NamedRec> bare_records = { { frame(1), &bare_outer }, { frame(1), &bare_inner } };
    const auto is_bare = [&bare_outer](const NamedRec& record) {
        return instrumentation::same_function(record.function, &bare_outer);
    };
    EXPECT_EQ(instrumentation::dead_records_above_match(bare_records.data(), bare_records.size(), frame(1),
                                                        is_bare),
              0u);
}

TEST(FrameReconcileTest, HostCandidatesAreFunctionsAndOverloadsAreTwo) {
    // Both chains name one host: one candidate.
    const std::vector<ChainFunction> chain = { with_signature("leaf()"), with_signature("parse(int)"),
                                               with_signature("main") };
    const InlineEnterEvidence one = evidence_for(with_signature("leaf()"), chain, chain);
    ASSERT_EQ(one.hosts.size(), 1u);
    EXPECT_EQ(one.hosts[0]->name, "parse(int)");
    EXPECT_TRUE(one.hosts[0]->mangled);
    // Chains that name two overloads as the host: two candidates, where the
    // base name alone made them one.
    const std::vector<ChainFunction> other = { with_signature("leaf()"), with_signature("parse(int, int)"),
                                               with_signature("main") };
    const InlineEnterEvidence two = evidence_for(with_signature("leaf()"), chain, other);
    EXPECT_EQ(bases_of(two.hosts), std::vector<std::string>({ "parse", "parse" }));
    // Only what both agree on is dead: with a record for one overload alone,
    // the other candidate has none, and nothing is known.
    const ChainFunction f_parse = with_signature("parse(int)");
    const ChainFunction f_dead = with_signature("gone()");
    const std::vector<NamedRec> records = { { frame(1), &f_parse }, { frame(1), &f_dead } };
    EXPECT_EQ(instrumentation::dead_records_above_hosts(records.data(), records.size(), frame(1), one.hosts,
                                                        function_of),
              1u);
    EXPECT_EQ(instrumentation::dead_records_above_hosts(records.data(), records.size(), frame(1), two.hosts,
                                                        function_of),
              0u);
}

TEST(FrameReconcileTest, RecordWithABareNameIsNotAFunctionOfTheStandardLibrary) {
    // GCC, where the standard library is not instrumented: a lambda (a bare
    // "operator()" in the debug information) runs a functor with external
    // linkage, inlined into it, and the functor compares two keys through
    // std::less. The call of the program's operator< lies in
    // std::less<Key>::operator(), which has no record. The records of the
    // physical frame: [lambda, functor]. Neither is the wanted function, so
    // nothing is known and nothing is reclaimed. Taking the lambda for it,
    // because it has the base name and no signature to say otherwise,
    // reclaimed the functor while it ran.
    const ChainFunction lambda = bare("operator()");
    const ChainFunction functor = with_signature("Functor::operator()(int, int) const");
    const ChainFunction wanted = with_signature("std::less<Key>::operator()(Key const&, Key const&) const");
    const std::vector<NamedRec> records = { { frame(1), &lambda }, { frame(1), &functor } };
    const auto is_wanted = [&wanted](const NamedRec& record) {
        return instrumentation::same_function(record.function, &wanted);
    };
    EXPECT_EQ(instrumentation::dead_records_above_match(records.data(), records.size(), frame(1), is_wanted), 0u);
    EXPECT_EQ(instrumentation::dead_records_above_hosts(records.data(), records.size(), frame(1),
                                                        std::vector<const ChainFunction*>({ &wanted }),
                                                        function_of),
              0u);
    // The reverse: a wanted function with a bare name is no record that has a
    // signature.
    const ChainFunction wanted_bare = bare("operator()");
    const std::vector<NamedRec> only_functor = { { frame(1), &functor } };
    const auto is_bare = [&wanted_bare](const NamedRec& record) {
        return instrumentation::same_function(record.function, &wanted_bare);
    };
    EXPECT_EQ(instrumentation::dead_records_above_match(only_functor.data(), only_functor.size(), frame(1),
                                                        is_bare),
              0u);
    EXPECT_FALSE(instrumentation::same_function(&functor, &wanted_bare));
    // The lambda itself is found by its bare name.
    EXPECT_TRUE(instrumentation::same_function(&lambda, &wanted_bare));
}
