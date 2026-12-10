/*
 * Copyright © 2020-2026 Tomasz Augustyn
 * All rights reserved.
 *
 * Project Name: Call Stack Logger
 * GitHub: https://github.com/TomaszAugustyn/call-stack-logger
 * Contact Email: t.augustyn@poczta.fm
 */

#pragma once

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <string>
#include <string_view>
#include <vector>

#ifndef NO_INSTRUMENT
    #define NO_INSTRUMENT __attribute__((no_instrument_function))
#endif

// Frame-stack reconciliation, on in every build (pure logic, unit-tested).
//
// The hooks keep one record per instrumented frame on a per-thread stack: every
// enter pushes, every exit pops. That pairing is positional, so it silently
// breaks whenever a frame leaves WITHOUT running its exit hook: Clang emits no
// exit hook on the exception-unwind path, and longjmp() skips the hooks of
// every frame it jumps over on both compilers. The stale record then makes the
// next exit pop the wrong record, one level off per skipped frame, for the
// rest of the thread's life (tree indentation drifts, and with LOG_ELAPSED the
// durations land on the wrong lines).
//
// The repair keys every record with the frame's LEVEL: its canonical frame
// address (CFA), the stack pointer's value just before the call that created
// the frame. Stacks grow downward, so a frame deeper than the one currently
// running always has a LOWER level, and a deeper frame cannot still be alive
// under a running shallower one. A record whose level lies below the running
// frame's therefore belongs to a frame that left without its exit hook: it is
// dead, and the tracer pops it (and, with LOG_EXCEPTIONS, marks its line)
// instead of letting it corrupt the pairing. The level is the CFA and not the hook's own frame
// address on purpose: the latter also depends on the callee's frame size, so
// two different functions called from the same place would not compare equal.
// trace.cpp derives the CFA from the hook's frame address with a per-hook-site
// offset measured once with the unwinder (see frame_level() there).
//
// The functions below only compute WHAT to pop; the hooks apply it. They are
// templates over the record type so the tracer's private FrameRecord stays
// private to trace.cpp (see the comment there) while the unit tests exercise
// every rule with a record type of their own.

namespace instrumentation {

// Identity of one instrumented frame as the hooks see it: the callee and
// caller addresses passed to __cyg_profile_func_enter/exit, plus the frame's
// level (its CFA, see above). `callee` and `caller` together identify an
// activation site (recursion repeats both, one record per level); `level`
// orders the frames.
struct FrameKey {
    const void* callee = nullptr;
    const void* caller = nullptr;
    const void* level = nullptr;
};

// Extent [lo, hi) of the current thread's own stack. Levels outside it belong
// to fibers, stackful coroutines or a sigaltstack handler: those stacks
// interleave in the one per-thread record stack today (a documented
// limitation), and comparing levels across stacks could only make that worse,
// so the rules below never touch records off the thread stack and never act
// on behalf of a frame that runs off it. `known == false` (pthread_getattr_np
// failed) treats every level as on-stack, i.e. assumes a single stack.
struct StackBounds {
    std::uintptr_t lo = 0;
    std::uintptr_t hi = 0;
    bool known = false;
};

NO_INSTRUMENT
inline std::uintptr_t stack_address(const void* p) {
    return reinterpret_cast<std::uintptr_t>(p);
}

NO_INSTRUMENT
inline bool on_thread_stack(const StackBounds& bounds, const void* p) {
    const std::uintptr_t a = stack_address(p);
    return !bounds.known || (a >= bounds.lo && a < bounds.hi);
}

template <class Record>
NO_INSTRUMENT inline bool same_activation_site(const Record& record, const FrameKey& key) {
    return record.callee == key.callee && record.caller == key.caller;
}

// Number of records at the TOP of the stack that belong to frames no longer
// alive when a frame identified by `key` is ENTERED. Scanning down from the
// top, a record is dead when
//   * its level lies BELOW key.level: that frame was deeper than the one now
//     running and cannot still be alive, so it left without its exit hook; or
//   * its level EQUALS key.level but its caller differs: the new frame was
//     called from the same place as a frame that left without its exit hook
//     (its stack slot is being reused). Equal level with an EQUAL caller is
//     kept: an inlined copy runs inside its host's frame, so it has the host's
//     level and reads the host's return address as `caller`; that shape is a
//     live inline host (or a recursive inlined copy). A dead frame re-called
//     from the very same call site (a setjmp/longjmp retry loop) has that
//     shape too and is kept here; the hook call it came through tells it
//     from the other two (see dead_records_from_same_hook_call).
// The scan stops at the first record that is neither, and does nothing at all
// when the entering frame or the record examined is off the thread stack.
template <class Record>
NO_INSTRUMENT inline std::size_t dead_records_on_enter(const Record* records, std::size_t count,
                                                       const FrameKey& key, const StackBounds& bounds) {
    if (!on_thread_stack(bounds, key.level)) {
        return 0;
    }
    std::size_t dead = 0;
    while (dead < count) {
        const Record& record = records[count - 1 - dead];
        if (!on_thread_stack(bounds, record.level)) {
            break;
        }
        const bool deeper = stack_address(record.level) < stack_address(key.level);
        const bool reused_slot = record.level == key.level && record.caller != key.caller;
        if (!deeper && !reused_slot) {
            break;
        }
        ++dead;
    }
    return dead;
}

// Number of records at the top that belong to frames unwound by an exception
// that is being CAUGHT in a frame at `catch_level` — the level of the frame
// whose landing pad called the tracer's __cxa_begin_catch interposer, i.e. the
// catcher's own level as its enter hook recorded it. Every record below that
// level is a frame the exception unwound. The catcher's own record has the
// same level and is kept, as is any frame inlined into the catcher; dead
// inlined frames are told apart from live ones by the inline chain of the
// catch site, not by level.
template <class Record>
NO_INSTRUMENT inline std::size_t dead_records_on_catch(const Record* records, std::size_t count,
                                                       const void* catch_level, const StackBounds& bounds) {
    if (!on_thread_stack(bounds, catch_level)) {
        return 0;
    }
    std::size_t dead = 0;
    while (dead < count) {
        const Record& record = records[count - 1 - dead];
        if (!on_thread_stack(bounds, record.level)
            || !(stack_address(record.level) < stack_address(catch_level))) {
            break;
        }
        ++dead;
    }
    return dead;
}

// Index of the record that belongs to the frame identified by `key` when that
// frame EXITS. Every record above the returned index is dead: a frame that
// exits is the innermost live one, so anything entered after it and still
// recorded left without its exit hook.
//
// Among the records that carry the frame's callee and caller (recursion
// produces a contiguous run, one per level, all called from the same site) the
// frame's own record is found as follows:
//   * a normally CALLED exit hook resolves to the frame's own level, so the
//     record with the identical level is the one (only the frame itself can
//     have exactly that level, dead deeper levels are lower);
//   * a TAIL-CALLED exit hook (`jmp __cyg_profile_func_exit`, which both
//     compilers emit at -O2 for functions returning void) runs after the frame
//     was popped, so it resolves to the CALLER's level and the frame's own
//     record is the closest one BELOW it: dead deeper levels are further
//     below, live outer levels are at or above it;
//   * when neither applies (the level could not be resolved for that hook
//     site, see frame_level() in trace.cpp), the topmost record of the run is
//     the frame, as the innermost live level.
//
// When NO record carries the callee and the caller, the topmost record with
// the same CALLEE whose level lies at or above the exit's is the frame. One
// frame can pass two different callers to its two hooks: GCC splits a function
// whose body starts with an early return (partial inlining, on at -O2), copies
// the start with the enter hook into the caller, and leaves the rest, with the
// exit hook, in a function of its own ("name.part.0"). The enter hook then
// reads the return address of the function it was copied into, the exit hook
// that of the split-off part, which points into that function. The record
// carries the level of the function the start was copied into: above the
// level of the split-off part, and equal to what a tail-called hook resolves
// to. A record of the callee BELOW the exit's level belongs to a deeper, dead
// activation and is not taken.
//
// Returns `count` — no record, nothing to pop — when that finds none either.
// Every enter pushes a record, so the frame's record is gone: it was reclaimed
// while the frame was still running (a rule misjudged it), or the hook was
// called by hand without its counterpart. The frame's depth was given back at
// that moment. Popping the record on top instead, as the positional pairing
// did, would take a record that belongs to another frame, and that frame's
// exit would then find none either: one wrong reclaim would shift every later
// line of the thread. Popping nothing keeps the damage to the one frame.
//
// Returns count - 1 (the plain positional pop) for a frame on a foreign stack
// or under a foreign record: levels cannot be compared across stacks, so the
// pairing there stays what it always was.
// `count` must be non-zero.
template <class Record>
NO_INSTRUMENT inline std::size_t exiting_record_index(const Record* records, std::size_t count,
                                                      const FrameKey& key, bool tail_called,
                                                      const StackBounds& bounds) {
    const std::size_t top = count - 1;
    if (!on_thread_stack(bounds, key.level) || !on_thread_stack(bounds, records[top].level)) {
        return top;
    }
    // The topmost record of the callee at or above the exit's level, for the
    // case that no record carries the caller as well; `count` while none.
    std::size_t same_callee = count;
    std::size_t first = top;
    while (!same_activation_site(records[first], key)) {
        const Record& record = records[first];
        if (same_callee == count && record.callee == key.callee && on_thread_stack(bounds, record.level)
            && !(stack_address(record.level) < stack_address(key.level))) {
            same_callee = first;
        }
        if (first == 0) {
            return same_callee;
        }
        --first;
    }
    std::size_t best = first;
    if (tail_called) {
        bool found_below = false;
        for (std::size_t i = first;; --i) {
            const Record& record = records[i];
            if (!same_activation_site(record, key)) {
                break;
            }
            const bool below = stack_address(record.level) < stack_address(key.level);
            if (below && (!found_below || stack_address(record.level) > stack_address(records[best].level))) {
                best = i;
                found_below = true;
            }
            if (i == 0) {
                break;
            }
        }
    } else {
        for (std::size_t i = first;; --i) {
            const Record& record = records[i];
            if (!same_activation_site(record, key)) {
                break;
            }
            if (record.level == key.level) {
                best = i;
                break;
            }
            if (i == 0) {
                break;
            }
        }
    }
    return best;
}

// ---- inline chains: telling dead inlined frames from live inline hosts ----
//
// Frames inlined into a host run in the host's physical frame, so they share
// its level and its caller, and the rules above cannot see whether such a
// record is a live host of the current frame or a dead inlined callee that an
// exception unwound (Clang) or a longjmp skipped. What can: the INLINE CHAIN of
// the current site, read from DWARF (the inline chain libbacktrace reports) — the
// list of functions inlined into each other at that address, innermost first.
// At a catch, the innermost entry is the function that caught. At an enter, the
// entry after the entering function is its inline host — but the chain read at
// a hook call does not always start at the entering function (see
// InlineEnterEvidence below). Records of the same level that sit ABOVE the
// record of the catcher, or of the host, are dead.
//
// Every name compared here is the one the DEBUG INFORMATION gives the function
// (a linkage name where it has one, a bare DW_AT_name otherwise; the symbol
// table's name only where the debug information has none): for a chain entry,
// for the function a call site lies in, and for the callee of a record, whose
// name is read at its entry address. The name a trace line PRINTS can differ.
// For a GCC function with internal linkage it comes from the symbol table,
// which spells a template instantiated with a lambda as
// "run<host(int)::{lambda()#1}>" where DWARF has "run<host(int)::<lambda()> >".
// Records carry their BASE NAME only: the last component, without namespaces,
// class scope, return type or parameter list.

// Index of the bracket closing the one at `open` (nesting counted), or npos.
NO_INSTRUMENT
inline std::size_t matching_bracket(std::string_view name, std::size_t open, char open_char, char close_char) {
    int depth = 0;
    for (std::size_t i = open; i < name.size(); ++i) {
        if (name[i] == open_char) {
            ++depth;
        } else if (name[i] == close_char && --depth == 0) {
            return i;
        }
    }
    return std::string_view::npos;
}

// The base name of a demangled function name: "ns::A::foo(int) const" -> "foo",
// "std::vector<int, std::allocator<int> >::at(unsigned long)" -> "at",
// "host(int)::{lambda(int)#1}::operator()(int) const" -> "operator()",
// "middle" -> "middle", "void run<int>(int)" -> "run<int>". The parameter list
// is cut at the first '(' outside template brackets that neither belongs to
// "operator()" nor opens a scope component — "(anonymous namespace)::", or the
// parameter list of the function enclosing a local entity, "host(int)::" — and
// a brace block ("{lambda(int)#1}", "{unnamed type#1}") is a scope component
// as a whole. The demangled name of a function template starts with its return
// type; what is left of it in front of the last component is dropped.
NO_INSTRUMENT
inline std::string_view function_base_name(std::string_view name) {
    int depth = 0;
    std::size_t cut = std::string_view::npos;
    for (std::size_t i = 0; i < name.size(); ++i) {
        const char c = name[i];
        if (c == '{') {
            const std::size_t close = matching_bracket(name, i, '{', '}');
            if (close == std::string_view::npos) {
                break;
            }
            i = close;
            continue;
        }
        constexpr std::string_view OPERATOR_KEYWORD = "operator";
        if (c == OPERATOR_KEYWORD.front()
            && name.compare(i, OPERATOR_KEYWORD.size(), OPERATOR_KEYWORD) == 0
            && (i == 0 || name[i - 1] == ':' || name[i - 1] == ' ')) {
            // An operator's own symbol ("operator<", "operator()", "operator new[]",
            // "operator int") runs up to the '(' of the parameter list; its '<' and
            // '>' characters are not template brackets.
            i += OPERATOR_KEYWORD.size();
            constexpr std::string_view CALL_OPERATOR = "()";
            if (name.compare(i, CALL_OPERATOR.size(), CALL_OPERATOR) == 0) {
                i += CALL_OPERATOR.size();
            }
            while (i < name.size() && name[i] != '(') {
                ++i;
            }
            cut = i;
            break;
        }
        if (c == '<') {
            ++depth;
        } else if (c == '>') {
            --depth;
        } else if (c == '(' && depth == 0) {
            const std::size_t close = matching_bracket(name, i, '(', ')');
            if (close != std::string_view::npos && name.compare(close + 1, 2, "::") == 0) {
                i = close + 1; // a scope component, not the parameter list
                continue;
            }
            cut = i;
            break;
        }
    }
    name = name.substr(0, cut);
    depth = 0;
    std::size_t last_scope = 0;
    for (std::size_t i = 0; i + 1 < name.size(); ++i) {
        const char c = name[i];
        if (c == '{') {
            const std::size_t close = matching_bracket(name, i, '{', '}');
            if (close == std::string_view::npos) {
                break;
            }
            i = close;
            continue;
        }
        if (c == '<') {
            ++depth;
        } else if (c == '>') {
            --depth;
        } else if (c == ':' && name[i + 1] == ':' && depth == 0) {
            last_scope = i + 2;
        }
    }
    name = name.substr(last_scope);
    // A return type ends at the last space outside brackets ("void run<int>",
    // "unsigned long get<int>"). An operator's name has spaces of its own
    // ("operator new", "operator< <int>") and starts at the keyword.
    depth = 0;
    std::size_t start = 0;
    for (std::size_t i = 0; i < name.size(); ++i) {
        const char c = name[i];
        if (c == '{') {
            const std::size_t close = matching_bracket(name, i, '{', '}');
            if (close == std::string_view::npos) {
                break;
            }
            i = close;
            continue;
        }
        constexpr std::string_view OPERATOR_KEYWORD = "operator";
        if (depth == 0 && c == OPERATOR_KEYWORD.front()
            && name.compare(i, OPERATOR_KEYWORD.size(), OPERATOR_KEYWORD) == 0
            && (i == 0 || name[i - 1] == ' ')) {
            start = i;
            break;
        }
        if (c == '<' || c == '(' || c == '[') {
            ++depth;
        } else if (c == '>' || c == ')' || c == ']') {
            --depth;
        } else if (c == ' ' && depth == 0) {
            start = i + 1;
        }
    }
    return name.substr(start);
}

// Number of records at the top of the stack that share `level` and sit ABOVE
// the first record (searching from the top) for which `matches` is true: those
// are inlined frames entered after the live one and never exited. 0 when no
// record of the group matches (then nothing is known and nothing is popped).
template <class Record, class Matches>
NO_INSTRUMENT inline std::size_t dead_records_above_match(const Record* records, std::size_t count,
                                                          const void* level, Matches matches) {
    std::size_t i = count;
    while (i > 0 && records[i - 1].level == level) {
        --i;
        if (matches(records[i])) {
            return count - 1 - i;
        }
    }
    return 0;
}

// Number of records at the top of the stack that a frame entering through the
// hook call of one of them proves dead: that record and every record above it.
//
// `from_this_hook_call(record)` says whether the record's enter hook was called
// from the place the entering frame's hook is being called from (the tracer
// compares the hooks' return addresses). Such a place belongs to one copy of
// one function: the function's own code, or one copy of it inlined into
// another function. A record from that place at the entering frame's level is
// an earlier run of the same code in the same physical frame. Its exit hook
// has not run, or the record would be gone, and it cannot be running still:
// from inside a function its first instruction is reached again only by a
// call, and a call makes a deeper frame with another level. (Where the
// compiler inlines a function into itself, every level is a copy of its own
// with a hook call of its own.) So the earlier run was left by a longjmp, or
// by an exception that ran no exit hook.
//
// The records above it are dead as well. A frame of this level that runs now
// contains this hook call, so its code ran when the earlier record was made,
// too. If that was the frame itself, its record lies below. If it was an
// earlier run of the frame's code, this rule reclaimed that run's record, and
// everything above it, when the frame was entered.
//
// All of this is about a hook call the COMPILER wrote for the entering
// function. A program may call the hooks itself, from one place, for frames
// of its own making (an interpreter that traces its script's functions, a
// loop that runs tasks): there a frame enters through the hook call of a
// frame that is still running. So the caller acts on the answer only where
// the hook call is known to be the entering function's own: the debug
// information's inline chains name the function there, or the symbol table
// puts the call inside the function (InlineEnterEvidence::names_function,
// hook_call_in_function). The second needs no debug information, which makes
// this the one rule for frames of one level that works without it, for a
// function that is not inlined. The caller also makes sure that key.level
// lies on the thread's own stack.
template <class Record, class FromThisHookCall>
NO_INSTRUMENT inline std::size_t dead_records_from_same_hook_call(const Record* records, std::size_t count,
                                                                  const FrameKey& key,
                                                                  FromThisHookCall from_this_hook_call) {
    std::size_t dead = 0;
    for (std::size_t i = count; i > 0 && records[i - 1].level == key.level; --i) {
        // The hook call first: it differs for nearly every record looked at.
        if (from_this_hook_call(records[i - 1]) && same_activation_site(records[i - 1], key)) {
            dead = count - (i - 1);
        }
    }
    return dead;
}

// One function as the debug information names it: an entry of an inline chain,
// or the function a hook reports as entered (named at its entry address).
struct ChainFunction {
    // The demangled name: a full signature ("ns::A::foo(int) const") when
    // `mangled`, else the bare name DWARF has ("foo"). Empty when nothing
    // names the function.
    std::string name;
    // function_base_name(name).
    std::string base;
    // The name was a linkage name, so `name` identifies one function among its
    // overloads. DWARF gives none to a C function (on either compiler) nor, on
    // GCC, to a C++ function with internal linkage (static, anonymous
    // namespace, lambda): those are known by `base` alone.
    bool mangled = false;
};

// True when the chain entry `entry` is `function`. Base names must agree; where
// both sides have a full signature those must agree too, which tells a
// function from an overload of it — a delegating constructor from the
// constructor it calls. (The linkage names themselves may differ for one
// function: GCC's DWARF names an inlined constructor "C4" and its out-of-line
// copy "C2". Demangled, both read the same.)
NO_INSTRUMENT
inline bool chain_names_function(const ChainFunction& entry, const ChainFunction& function) {
    if (function.base.empty() || entry.base != function.base) {
        return false;
    }
    return !(entry.mangled && function.mangled) || entry.name == function.name;
}

// True when a frame's record, whose function is `of_record`, belongs to the
// function `wanted`: the function a call site lies in, the function that caught
// an exception, an inline host. Null, or a function without a name, when
// nothing names one of them, and then the answer is no.
//
// Both come out of the resolver's one table of functions, so the same pointer
// is the same function, which is the usual case and costs no comparison of
// names. Otherwise the names decide:
//   * Both have a signature: the signatures have to agree. That tells two
//     functions of one base name apart, which matters when a function is
//     inlined into another of its name: a parse(text) that forwards to
//     detail::parse(text) or to parse(text, options), one lambda's operator()
//     that runs another's. The rules below take the first record from the top
//     that matches. Compared by base name alone, the inlined function's record
//     was taken for its host's, and once the inlined function had been left by
//     an exception or a longjmp, its dead record stayed and hid the host's:
//     nothing was reclaimed, and the host's next calls were drawn under the
//     dead frame.
//   * Neither has one (GCC's functions with internal linkage, C functions):
//     the base names have to agree, which is all there is.
//   * One has a signature and the other has none: two functions. Both names
//     are the debug information's, and it names one function one way, with a
//     linkage name or without. This matters for a wanted function that has no
//     record at all. With GCC the standard library is not instrumented, so
//     std::less<Key>::operator() is the function a call site lies in and has
//     no record; a lambda of the program further down, which GCC's debug
//     information knows as a bare "operator()", must not be taken for it, or
//     every record above the lambda's is reclaimed while its frame runs.
NO_INSTRUMENT
inline bool same_function(const ChainFunction* of_record, const ChainFunction* wanted) {
    if (of_record == nullptr || wanted == nullptr || wanted->base.empty()) {
        return false;
    }
    if (of_record == wanted) {
        return true;
    }
    return of_record->mangled == wanted->mangled && chain_names_function(*of_record, *wanted);
}

// What the debug information says about a function that is being ENTERED in
// the physical frame of another one, gathered from the inline chains read
// around its enter hook's call (add_inline_reading, once per chain).
//
// More than one chain is read, and each is searched for the entering function
// instead of trusting its first entry, because a hook call is not reliably
// attributed to the function it belongs to. Clang gives the call the function's
// own scope. GCC gives it none: the call counts as part of whatever block the
// instruction before it belongs to. That is the entering function as long as
// its inline-entry marker comes right before the call, and the function it was
// inlined into as soon as the scheduler moves one of that function's
// instructions in between — a constructor that sets a few members and then
// constructs one (the chain then starts at the host, and its second entry is
// the host's own host). The first instruction after the call belongs to the
// entering function's body in that case, so the chain read there starts where
// the chain at the call should have.
struct InlineEnterEvidence {
    // Some chain contains the entering function. False means nothing is known,
    // and no record is reclaimed on the strength of this evidence.
    bool names_function = false;
    // Some chain contains it twice: it may be inlined into itself (GCC inlines
    // recursion), so a record with its callee and caller may be its own live
    // outer activation.
    bool nested_in_itself = false;
    // The function that follows each occurrence of the entering function in a
    // chain: the candidates for its inline host. One entry when the chains
    // agree. Several when they differ, or when a same-named function is
    // involved (an overload known by its base name only); see
    // dead_records_above_hosts for how that is settled. The pointers are the
    // chain's own: entries of the resolver's table of functions, like the
    // function on a frame's record, so that a host's record is usually found
    // by comparing two pointers (same_function).
    std::vector<const ChainFunction*> hosts;
    // The entering function's base name when some chain entry was taken for it
    // on the strength of that name alone, because one of the two had no
    // signature to compare (GCC's functions with internal linkage, C
    // functions). Such an entry may be ANOTHER function of that name, and the
    // chain then says nothing about the entering one; see
    // namesake_may_be_running. Empty when every occurrence was found by its
    // signature.
    std::string found_by_base;
    // The enter hook's call stands in the entering function's own code: the
    // symbol table's function at the call starts at the callee. That is a
    // function that was not inlined there, and it needs no debug information
    // to know. With names_function it answers whether the hook call is the
    // one the compiler wrote for this function; a program that calls the
    // hooks by hand, from one place for frames of its own making, has
    // neither (see dead_records_from_same_hook_call).
    bool hook_call_in_function = false;
};

// Adds what one inline chain (innermost first) says about `function`, the
// function that is being entered, to `evidence`. The chain's entries have to
// stay where they are for as long as the evidence is used: it keeps pointers
// to the host candidates.
NO_INSTRUMENT
inline void add_inline_reading(InlineEnterEvidence& evidence, const std::vector<const ChainFunction*>& chain,
                               const ChainFunction& function) {
    std::size_t occurrences = 0;
    for (std::size_t i = 0; i < chain.size(); ++i) {
        if (!chain_names_function(*chain[i], function)) {
            continue;
        }
        ++occurrences;
        if (!(chain[i]->mangled && function.mangled)) {
            evidence.found_by_base = function.base;
        }
        if (i + 1 < chain.size()) {
            const ChainFunction* host = chain[i + 1];
            const auto known = std::find_if(evidence.hosts.begin(), evidence.hosts.end(),
                                            [host](const ChainFunction* candidate) {
                                                return candidate == host
                                                       || (candidate->mangled == host->mangled
                                                           && candidate->name == host->name);
                                            });
            if (known == evidence.hosts.end()) {
                evidence.hosts.push_back(host);
            }
        }
    }
    evidence.names_function = evidence.names_function || occurrences > 0;
    evidence.nested_in_itself = evidence.nested_in_itself || occurrences > 1;
}

// Number of records at the top of the stack that share `level` and are dead
// whichever of `hosts` is the entering function's real inline host: for each
// candidate, the records above its record (dead_records_above_match), and of
// those counts the SMALLEST. The records a wrong candidate would reclaim on
// top of that are exactly the ones that may be alive, and a candidate without
// a record says that nothing is known. 0 when there is no candidate.
// `function_of(record)` returns the record's function as a pointer to a
// ChainFunction, null when nothing names it; a record is a candidate's when
// same_function says so.
template <class Record, class FunctionOf>
NO_INSTRUMENT inline std::size_t dead_records_above_hosts(const Record* records, std::size_t count,
                                                          const void* level,
                                                          const std::vector<const ChainFunction*>& hosts,
                                                          FunctionOf function_of) {
    if (hosts.empty()) {
        return 0;
    }
    std::size_t dead = count;
    for (const ChainFunction* host : hosts) {
        const std::size_t above = dead_records_above_match(
                records, count, level, [host, &function_of](const Record& record) {
                    return same_function(function_of(record), host);
                });
        dead = std::min(dead, above);
    }
    return dead;
}

// Which inlined copies the chain entries taken for an entering function are.
// It is read only where the rule below needs it, not at every enter.
struct InlinedCopies {
    // One number per distinct copy, each standing for where that copy was
    // called from: the call site the debug information records for it, for
    // the copy around it, and so on outward to the physical function (the
    // resolver hashes them into one value). Two frames of one physical frame
    // with the same number are the same inlined copy, or two calls on one
    // source line. Usually one entry. Several when the function was found
    // more than once, which a function of the same name around it is enough
    // for.
    std::vector<std::uint64_t> numbers;
    // An occurrence came without its number (a call site is missing in the
    // debug information, or the entry is the physical function, which is no
    // copy), so `numbers` is not the whole list and nothing follows from a
    // number that is not in it.
    bool incomplete = false;
};

// Adds the copies that one inline chain (innermost first) has for `function`,
// the function that is being entered, to `copies`. `numbers` has one number
// per chain entry that tells which inlined copy the entry is, 0 where that is
// not known. The entries are found the way add_inline_reading finds them.
NO_INSTRUMENT
inline void add_inlined_copies(InlinedCopies& copies, const std::vector<const ChainFunction*>& chain,
                               const ChainFunction& function, const std::vector<std::uint64_t>& numbers) {
    for (std::size_t i = 0; i < chain.size(); ++i) {
        if (!chain_names_function(*chain[i], function)) {
            continue;
        }
        const std::uint64_t number = i < numbers.size() ? numbers[i] : 0;
        const std::vector<std::uint64_t>& known = copies.numbers;
        if (number == 0) {
            copies.incomplete = true;
        } else if (std::find(known.begin(), known.end(), number) == known.end()) {
            copies.numbers.push_back(number);
        }
    }
}

// True when the chain entries taken for two entering functions may be one and
// the same inlined copy: their lists share a number, or one of the lists is
// not known in full (nothing was read, no number, or an occurrence without
// one).
NO_INSTRUMENT
inline bool may_be_one_inlined_copy(const InlinedCopies* first, const InlinedCopies* second) {
    if (first == nullptr || second == nullptr || first->incomplete || second->incomplete
        || first->numbers.empty() || second->numbers.empty()) {
        return true;
    }
    for (const std::uint64_t number : first->numbers) {
        if (std::find(second->numbers.begin(), second->numbers.end(), number) != second->numbers.end()) {
            return true;
        }
    }
    return false;
}

// True when the `dead` records at the top of the stack must stay after all,
// because one of them belongs to a NAMESAKE of the entering function that may
// be running: a function with the same base name, `base`, that is not the
// entering one (`callee`).
//
// It matters where the entering function was found in a chain by its base name
// alone (InlineEnterEvidence::found_by_base): the entry may be such a namesake
// instead, and the likeliest one is the function the entering one was inlined
// into. GCC attributes a hook call to that host in some layouts, and the first
// instruction after the call too when the entering function's own code does
// not follow it (a constructor with nothing to do, whose exit hook comes
// next). Both chains then start at the host. The entry after the host is the
// host's own host, and the records above that one include the host's, which is
// running. Two types of one name in an anonymous namespace, one a member of
// the other, are enough for that.
//
// A namesake's record may also be what the rule is for, a dead frame (two
// lambdas of one function, the first left by longjmp). Two things tell the
// cases apart:
//   * WHICH inlined copy the chain entry is. `may_be_the_entry(record)` says
//     whether the record's frame may be the copy that was taken for the
//     entering function (the caller compares their InlinedCopies with
//     may_be_one_inlined_copy; it is asked for namesakes only). The running
//     host is that very copy. A dead namesake is another copy, called from
//     another place, unless it was called on the same source line.
//   * An earlier frame of the entering function itself among the dead
//     records. A function that is entered again in the physical frame it was
//     entered in before did not return in between, so that frame and the
//     frames entered inside it are dead (a retry loop). Then the function
//     returns false.
// When this returns true the caller reclaims nothing. A dead record that
// stays is reclaimed at the host's next call or return; a running one that
// goes loses its line's duration, gets the mark of a frame that was jumped out
// of, and its exit hook finds no record.
template <class Record, class BaseNameOf, class MayBeTheEntry>
NO_INSTRUMENT inline bool namesake_may_be_running(const Record* records, std::size_t count,
                                                  std::size_t dead, const std::string& base,
                                                  const void* callee, BaseNameOf base_name_of,
                                                  MayBeTheEntry may_be_the_entry) {
    bool may_be_running = false;
    for (std::size_t i = count - std::min(dead, count); i < count; ++i) {
        if (records[i].callee == callee) {
            return false;
        }
        const std::string* name = base_name_of(records[i]);
        if (!may_be_running && name != nullptr && !name->empty() && *name == base) {
            may_be_running = may_be_the_entry(records[i]);
        }
    }
    return may_be_running;
}

} // namespace instrumentation
