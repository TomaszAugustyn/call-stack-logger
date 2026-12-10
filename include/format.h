/*
 * Copyright © 2020-2026 Tomasz Augustyn
 * All rights reserved.
 *
 * Project Name: Call Stack Logger
 * GitHub: https://github.com/TomaszAugustyn/call-stack-logger
 * Contact Email: t.augustyn@poczta.fm
 */

#pragma once

#include "prettyTime.h"
#include "types.h"
#include <cinttypes>
#include <cstdio>
#include <cstring>
#include <string>

#ifndef NO_INSTRUMENT
    #define NO_INSTRUMENT __attribute__((no_instrument_function))
#endif

namespace utils {

// Capacity of the stack buffer a formatted trace line is built in. Longer lines
// are clamped (never overflow): the tail snprintf truncates and the result
// fills the buffer to capacity - 1 bytes (+ 1 for the optional newline).
inline constexpr std::size_t FORMAT_BUF_SIZE = 2048;

// Fixed widths of the prefix pieces that precede the tree on every line, for
// code that patches a line in place after it was written (LOG_ELAPSED,
// LOG_EXCEPTIONS): "[<timestamp>] " and the optional "addr: [0x<hex>] " column
// (9 characters, sizeof(void*) * 2 hex digits, "] ").
inline constexpr std::size_t TIMESTAMP_PREFIX_WIDTH = PRETTY_TIME_LENGTH + 3;
inline constexpr std::size_t ADDR_COLUMN_WIDTH = 9 + sizeof(void*) * 2 + 2;

// Width of one segment of the tree prefix: "|  " for each enclosing level, then
// "|_ " (call lines) or "!! " (event lines, include/eventFormat.h).
inline constexpr int TREE_SEGMENT_WIDTH = 3;

// The tree is drawn for at most this many levels. A deeper line keeps the
// indentation of this level and carries its depth as a number in front of its
// glyph: "(depth 300) |_ name". The prefix takes three bytes per level, so
// without a limit the line of a frame 700 levels deep needs more than the whole
// line buffer for its prefix alone. Such a line used to end inside the prefix:
// no glyph, no name, no call site. And a recursion 3,000 deep would write 13
// megabytes of prefixes. With the limit every line keeps more than half of the
// buffer for the name and the call site (see the static_assert below).
inline constexpr int MAX_DRAWN_DEPTH = 256;

// Markers the tree glyph of a frame's line is patched to once the frame is
// known to have ended abnormally (LOG_EXCEPTIONS): the '|' of its "|_ " becomes
// '!' when an exception left the frame, '~' when a non-local jump skipped its
// exit hook. With LOG_ELAPSED the same characters flag the duration field.
inline constexpr char FRAME_END_EXCEPTION = '!';
inline constexpr char FRAME_END_JUMP = '~';

// Width of the depth number a line deeper than MAX_DRAWN_DEPTH carries in front
// of its glyph, "(depth <depth>) "; 0 for every other line.
NO_INSTRUMENT
inline std::size_t depth_number_width(int depth) {
    if (depth <= MAX_DRAWN_DEPTH) {
        return 0;
    }
    std::size_t digits = 1;
    for (int rest = depth; rest >= 10; rest /= 10) {
        ++digits;
    }
    return sizeof("(depth ) ") - 1 + digits;
}

// Byte offset, within a formatted line, of the '|' of the "|_ " glyph that ends
// the tree prefix of a line written at `depth` (>= 1: depth-0 lines carry no
// glyph). `extra_prefix` is the width of everything the caller put between the
// timestamp and the tree: the duration column (DURATION_FIELD_WIDTH + 1 with
// LOG_ELAPSED) and the address column (ADDR_COLUMN_WIDTH with LOG_ADDR). Each
// depth above 1 adds one "|  " before the glyph, up to MAX_DRAWN_DEPTH; a deeper
// line has its depth number there.
NO_INSTRUMENT
inline std::size_t tree_glyph_offset(int depth, std::size_t extra_prefix) {
    const int drawn = depth < MAX_DRAWN_DEPTH ? depth : MAX_DRAWN_DEPTH;
    return TIMESTAMP_PREFIX_WIDTH + extra_prefix
           + static_cast<std::size_t>(TREE_SEGMENT_WIDTH) * static_cast<std::size_t>(drawn - 1)
           + depth_number_width(depth);
}

// The longest prefix a line can have: the timestamp, 64 bytes for the caller's
// columns (the tracer's two take 40), the deepest drawn level and the widest
// depth number. It must fit the line buffer with room to spare, or a deep line
// would lose its glyph again.
static_assert(TIMESTAMP_PREFIX_WIDTH + 64 + static_cast<std::size_t>(TREE_SEGMENT_WIDTH) * MAX_DRAWN_DEPTH
                              + sizeof("(depth 2147483647) ")
                      < FORMAT_BUF_SIZE / 2,
              "the tree prefix of the deepest line must leave half of the line buffer free");

// Writes the tree prefix of a line DEEPER than MAX_DRAWN_DEPTH into `buf`, which
// has room for `remaining` bytes, and returns the number of bytes written:
// MAX_DRAWN_DEPTH - 1 times "|  ", the depth number "(depth <depth>) ", then
// `glyph`. A piece that does not fit is left out. Kept out of line and marked
// cold: nearly no line is that deep, and without this code in it the formatter
// of a trace line stays small enough for the compiler to inline it into the
// enter hook, its one caller on the hot path.
NO_INSTRUMENT
__attribute__((noinline, cold)) inline int deep_tree_prefix_into(char* buf, int remaining, int depth,
                                                                 const char* glyph) {
    int pos = 0;
    for (int i = 1; i < MAX_DRAWN_DEPTH && remaining - pos > TREE_SEGMENT_WIDTH; ++i) {
        std::memcpy(buf + pos, "|  ", TREE_SEGMENT_WIDTH);
        pos += TREE_SEGMENT_WIDTH;
    }
    if (remaining - pos > 0) {
        const int n =
                std::snprintf(buf + pos, static_cast<std::size_t>(remaining - pos), "(depth %d) ", depth);
        if (n > 0 && n < remaining - pos) {
            pos += n;
        }
    }
    if (remaining - pos > TREE_SEGMENT_WIDTH) {
        std::memcpy(buf + pos, glyph, TREE_SEGMENT_WIDTH);
        pos += TREE_SEGMENT_WIDTH;
    }
    return pos;
}

// Writes the tree prefix of a line at `depth` into `buf`, which has room for
// `remaining` bytes, and returns the number of bytes written: "|  " for each
// enclosing level, then `glyph`, which is "|_ " for a call line and "!! " for an
// event line (include/eventFormat.h); for a line deeper than MAX_DRAWN_DEPTH
// what deep_tree_prefix_into writes. A piece that does not fit is left out; in
// the tracer's own buffer of FORMAT_BUF_SIZE bytes every piece fits.
NO_INSTRUMENT
inline int tree_prefix_into(char* buf, int remaining, int depth, const char* glyph) {
    if (depth > MAX_DRAWN_DEPTH) {
        return deep_tree_prefix_into(buf, remaining, depth, glyph);
    }
    int pos = 0;
    for (int i = 1; i < depth && remaining - pos > TREE_SEGMENT_WIDTH; ++i) {
        std::memcpy(buf + pos, "|  ", TREE_SEGMENT_WIDTH);
        pos += TREE_SEGMENT_WIDTH;
    }
    if (remaining - pos > TREE_SEGMENT_WIDTH) {
        std::memcpy(buf + pos, glyph, TREE_SEGMENT_WIDTH);
        pos += TREE_SEGMENT_WIDTH;
    }
    return pos;
}

// Where a mark for the frame of a call line goes: the offset of the '|' of the
// line's "|_ " glyph, read from the line as it was formatted (`size` bytes at
// `line`, written at `depth` with `extra_prefix` bytes between the timestamp and
// the tree), or -1 when the line has no glyph there. A depth-0 line has none,
// and a line that was cut before its glyph has none either. The tracer patches
// a mark into the file at this offset and nowhere else, so a mark can only ever
// replace the one byte it is meant for.
NO_INSTRUMENT
inline int written_glyph_offset(const char* line, std::size_t size, int depth, std::size_t extra_prefix) {
    if (depth < 1) {
        return -1;
    }
    const std::size_t offset = tree_glyph_offset(depth, extra_prefix);
    if (offset + 1 >= size || line[offset] != '|' || line[offset + 1] != '_') {
        return -1;
    }
    return static_cast<int>(offset);
}

// Formats a resolved frame into a trace log line with timestamp, optional address,
// tree indentation, function name, and caller location, written into `buf`
// (capacity `cap`). Returns the number of bytes written — at most `cap`, and the
// output is NOT NUL-terminated (the enter hook hands the byte count to fwrite).
// This is the allocation-free core: it takes the non-owning ResolvedFrameView so
// the hook never copies the cached strings, and it writes into the caller's
// stack buffer so the line never becomes a std::string. format() below wraps it
// for callers that want a std::string.
//
// `after_timestamp` is inserted verbatim immediately after the "[<timestamp>] "
// prefix and before everything else (addr / tree / name / caller). It exists so
// LOG_ELAPSED can splice a fixed-width "[  pending ] " duration placeholder into
// every line at a position whose byte offset is independent of LOG_ADDR.
// The default empty string preserves today's output byte-for-
// byte — all existing call sites are unaffected. This header stays flag-agnostic:
// the caller in trace.cpp decides what, if anything, to splice in.
//
// `append_newline` writes the terminating '\n' into the same buffer, so the
// enter hook gets a ready-to-write line in one go.
//
// NO_INSTRUMENT: this function is part of the instrumentation pipeline (called from
// __cyg_profile_func_enter) and must not be instrumented itself.
//
// always_inline: the enter hook is its one caller on the hot path. Left to the
// compiler, GCC stopped inlining it there once the hook had grown a little
// (counted with callgrind at RelWithDebInfo: 29 more instructions per traced
// call for the call and its seven arguments).
NO_INSTRUMENT
__attribute__((always_inline)) inline std::size_t format_into(char* buf, std::size_t cap,
                               const instrumentation::ResolvedFrameView& frame,
                               int current_stack_depth, const char* after_timestamp = "",
                               bool append_newline = false) {
    if (cap == 0) {
        return 0;
    }
    int pos = 0;
    int remaining = static_cast<int>(cap);

    // Timestamp
    int n = std::snprintf(buf, cap, "[%s] ", frame.timestamp);
    if (n > 0 && n < remaining) {
        pos += n;
        remaining -= n;
    }

    // Optional splice immediately after the timestamp (LOG_ELAPSED uses this
    // to reserve the fixed-width duration field). If `after_timestamp` is the
    // default empty string this is a no-op and incurs no bytes.
    if (after_timestamp && *after_timestamp && remaining > 0) {
        n = std::snprintf(buf + pos, remaining, "%s", after_timestamp);
        if (n > 0 && n < remaining) {
            pos += n;
            remaining -= n;
        }
    }

    // Optional address (when LOG_ADDR is defined)
    if (frame.callee_address && remaining > 0) {
        n = std::snprintf(
                buf + pos, remaining, "addr: [0x%0*" PRIxPTR "] ",
                static_cast<int>(sizeof(void*) * 2),
                reinterpret_cast<uintptr_t>(*frame.callee_address));
        if (n > 0 && n < remaining) {
            pos += n;
            remaining -= n;
        }
    }

    // Tree indentation: "|  " for each depth level above 1, then "|_ " for the last level
    // (and the depth as a number beyond MAX_DRAWN_DEPTH, see tree_prefix_into).
    // At depth 0 (top-level function like main), no indentation is added.
    if (current_stack_depth > 0) {
        n = tree_prefix_into(buf + pos, remaining, current_stack_depth, "|_ ");
        pos += n;
        remaining -= n;
    }

    // Function name and caller location
    if (remaining > 0) {
        if (frame.caller_line_number) {
            n = std::snprintf(
                    buf + pos, remaining, "%s  (called from: %s:%u)",
                    frame.callee_function_name->c_str(),
                    frame.caller_filename->c_str(),
                    *frame.caller_line_number);
        } else {
            n = std::snprintf(
                    buf + pos, remaining, "%s  (called from: %s:\?\?\?)",
                    frame.callee_function_name->c_str(),
                    frame.caller_filename->c_str());
        }
        if (n > 0) {
            // snprintf returns the count that WOULD be written; clamp to actual space.
            pos += (n < remaining) ? n : remaining - 1;
        }
    }

    if (append_newline) {
        // Every branch above keeps pos <= cap - 1 (each write requires
        // n < remaining, and the final clamp lands at remaining - 1), so this
        // write stays in bounds. A truncated line still ends with the newline.
        buf[pos++] = '\n';
    }

    return static_cast<std::size_t>(pos);
}

// std::string-returning wrapper around format_into() for an owning
// ResolvedFrame. The unit tests exercise the line layout through this
// function; the enter hook calls format_into() directly with its own stack
// buffer so a traced call allocates nothing.
//
// NO_INSTRUMENT: this function is part of the instrumentation pipeline (called from
// __cyg_profile_func_enter) and must not be instrumented itself.
NO_INSTRUMENT
inline std::string format(const instrumentation::ResolvedFrame& frame, int current_stack_depth,
                          const char* after_timestamp = "", bool append_newline = false) {
    instrumentation::ResolvedFrameView view;
    view.timestamp = frame.timestamp.c_str();
    view.callee_address = frame.callee_address;
    view.callee_function_name = &frame.callee_function_name;
    view.caller_filename = &frame.caller_filename;
    view.caller_line_number = frame.caller_line_number;

    char buf[FORMAT_BUF_SIZE];
    const std::size_t size =
            format_into(buf, sizeof(buf), view, current_stack_depth, after_timestamp, append_newline);
    return std::string(buf, size);
}

} // namespace utils
