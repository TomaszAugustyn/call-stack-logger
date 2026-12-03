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
//     shape too and is kept as well; it is reclaimed when its host exits (see
//     exiting_record_index), costing one level of extra indentation until
//     then, never a wrong pairing.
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
    // The base name of the function that follows each occurrence of the
    // entering function in a chain: the candidates for its inline host. One
    // entry when the chains agree. Several when they differ, or when a
    // same-named function is involved (an overload known by its base name
    // only); see dead_records_above_hosts for how that is settled.
    std::vector<std::string> hosts;
};

// Adds what one inline chain (innermost first) says about `function`, the
// function that is being entered, to `evidence`.
NO_INSTRUMENT
inline void add_inline_reading(InlineEnterEvidence& evidence, const std::vector<ChainFunction>& chain,
                               const ChainFunction& function) {
    std::size_t occurrences = 0;
    for (std::size_t i = 0; i < chain.size(); ++i) {
        if (!chain_names_function(chain[i], function)) {
            continue;
        }
        ++occurrences;
        if (i + 1 < chain.size()) {
            const std::string& host = chain[i + 1].base;
            if (std::find(evidence.hosts.begin(), evidence.hosts.end(), host) == evidence.hosts.end()) {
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
// `base_name_of(record)` returns the record's base name as a pointer to a
// std::string, null when it has none.
template <class Record, class BaseNameOf>
NO_INSTRUMENT inline std::size_t dead_records_above_hosts(const Record* records, std::size_t count,
                                                          const void* level,
                                                          const std::vector<std::string>& hosts,
                                                          BaseNameOf base_name_of) {
    if (hosts.empty()) {
        return 0;
    }
    std::size_t dead = count;
    for (const std::string& host : hosts) {
        const std::size_t above = dead_records_above_match(
                records, count, level, [&host, &base_name_of](const Record& record) {
                    const std::string* base = base_name_of(record);
                    return base != nullptr && !base->empty() && *base == host;
                });
        dead = std::min(dead, above);
    }
    return dead;
}

} // namespace instrumentation
