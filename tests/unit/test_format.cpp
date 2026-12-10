/*
 * Copyright © 2020-2026 Tomasz Augustyn
 * All rights reserved.
 *
 * Project Name: Call Stack Logger
 * GitHub: https://github.com/TomaszAugustyn/call-stack-logger
 * Contact Email: t.augustyn@poczta.fm
 */

/*
 * Unit tests for utils::format() in include/format.h
 *
 * Tests the trace line formatting function with various ResolvedFrame
 * configurations and nesting depths.
 */

#include "format.h"
#include "prettyTime.h"
#include "types.h"
#include <gtest/gtest.h>
#include <string>

namespace {

// Helper to create a ResolvedFrame with common defaults.
instrumentation::ResolvedFrame make_frame(
        const std::string& func_name,
        const std::string& caller_file = "test.cpp",
        std::optional<unsigned int> caller_line = 42,
        std::optional<void*> address = std::nullopt) {
    instrumentation::ResolvedFrame frame;
    frame.timestamp = "01-01-2025 12:00:00.000";
    frame.callee_function_name = func_name;
    frame.caller_filename = caller_file;
    frame.caller_line_number = caller_line;
    frame.callee_address = address;
    return frame;
}

} // namespace

// Depth 0: top-level function, no tree indentation.
TEST(FormatTest, DepthZeroNoIndentation) {
    auto frame = make_frame("main");
    std::string result = utils::format(frame, 0);

    EXPECT_NE(result.find("[01-01-2025 12:00:00.000]"), std::string::npos);
    EXPECT_NE(result.find("main"), std::string::npos);
    EXPECT_NE(result.find("(called from: test.cpp:42)"), std::string::npos);
    // No tree prefix at depth 0
    EXPECT_EQ(result.find("|_ "), std::string::npos);
    EXPECT_EQ(result.find("|  "), std::string::npos);
}

// Depth 1: single |_ prefix.
TEST(FormatTest, DepthOnePrefix) {
    auto frame = make_frame("A::foo()");
    std::string result = utils::format(frame, 1);

    EXPECT_NE(result.find("|_ A::foo()"), std::string::npos);
    // Should not have continuation prefix
    EXPECT_EQ(result.find("|  "), std::string::npos);
}

// Depth 3: two continuation prefixes + one branch prefix.
TEST(FormatTest, DepthThreeNestedIndentation) {
    auto frame = make_frame("deep_func");
    std::string result = utils::format(frame, 3);

    EXPECT_NE(result.find("|  |  |_ deep_func"), std::string::npos);
}

// Depth 5: four continuation prefixes + one branch prefix.
TEST(FormatTest, DepthFiveDeeplyNested) {
    auto frame = make_frame("leaf");
    std::string result = utils::format(frame, 5);

    EXPECT_NE(result.find("|  |  |  |  |_ leaf"), std::string::npos);
}

// Line number absent: shows ??? instead.
TEST(FormatTest, MissingLineNumberShowsQuestionMarks) {
    auto frame = make_frame("unknown_loc", "lib.so", std::nullopt);
    std::string result = utils::format(frame, 1);

    EXPECT_NE(result.find("(called from: lib.so:\?\?\?)"), std::string::npos);
}

// Address present: addr: [0x...] appears before tree prefix.
TEST(FormatTest, AddressPresentWhenSet) {
    void* test_addr = reinterpret_cast<void*>(0xDEADBEEF);
    auto frame = make_frame("with_addr", "test.cpp", 10, test_addr);
    std::string result = utils::format(frame, 1);

    EXPECT_NE(result.find("addr: [0x"), std::string::npos);
    EXPECT_NE(result.find("deadbeef"), std::string::npos);
}

// Address absent: no addr: prefix.
TEST(FormatTest, NoAddressWhenNotSet) {
    auto frame = make_frame("no_addr");
    std::string result = utils::format(frame, 1);

    EXPECT_EQ(result.find("addr:"), std::string::npos);
}

// Timestamp appears in brackets.
TEST(FormatTest, TimestampInBrackets) {
    auto frame = make_frame("func");
    std::string result = utils::format(frame, 0);

    EXPECT_EQ(result.substr(0, 1), "[");
    EXPECT_NE(result.find("] "), std::string::npos);
}

// Long function name: should not crash, output is truncated gracefully.
TEST(FormatTest, LongFunctionNameHandled) {
    std::string long_name(1500, 'X');
    auto frame = make_frame(long_name);
    std::string result = utils::format(frame, 1);

    // Should produce non-empty output without crashing
    EXPECT_FALSE(result.empty());
    // The output should contain at least the timestamp
    EXPECT_NE(result.find("[01-01-2025"), std::string::npos);
}

// A line that exceeds format()'s 2048-byte stack buffer must be clamped to the
// buffer capacity — never overflow it, never produce garbage. With a 3000-char
// name the tail snprintf truncates, and the clamp arithmetic
// (`pos += remaining - 1`) must land the result at exactly buffer-size - 1
// bytes with the fixed prefix intact.
TEST(FormatTest, OversizedLineIsTruncatedSafely) {
    std::string long_name(3000, 'X');
    auto frame = make_frame(long_name);
    std::string result = utils::format(frame, 1);

    // Keep in sync with BUF_SIZE in include/format.h.
    constexpr std::size_t BUF_SIZE = 2048;
    EXPECT_EQ(result.size(), BUF_SIZE - 1)
            << "Truncated line should fill the buffer to capacity - 1";
    // Fixed prefix survives: "[<timestamp>] |_ " then name characters.
    EXPECT_EQ(result.substr(0, 26), "[01-01-2025 12:00:00.000] ");
    EXPECT_NE(result.find("|_ X"), std::string::npos);
    // Everything after the tree prefix is name payload — the truncation point
    // fell inside the 3000 X's, so the final byte must be one of them.
    EXPECT_EQ(result.back(), 'X');
}

// Empty function name: valid edge case.
TEST(FormatTest, EmptyFunctionName) {
    auto frame = make_frame("");
    std::string result = utils::format(frame, 0);

    EXPECT_NE(result.find("(called from: test.cpp:42)"), std::string::npos);
}

// Guards the LOG_ELAPSED byte-offset invariant. trace.cpp computes the
// placeholder's absolute file offset as `cursor + utils::PRETTY_TIME_LENGTH + 3`,
// which assumes `format()` emits the `after_timestamp` argument immediately after
// the "[<timestamp>] " prefix (= 1 + PRETTY_TIME_LENGTH + 2 bytes). If format()
// ever re-orders the prefix — e.g., by putting the address column before the
// splice — this test fails before LOG_ELAPSED ships a corrupted trace file.
TEST(FormatTest, AfterTimestampLandsAtExpectedOffset) {
    auto frame = make_frame("placeholder_offset_probe");
    std::string result = utils::format(frame, 1, "[  pending ] ");

    constexpr std::size_t EXPECTED_OFFSET = utils::PRETTY_TIME_LENGTH + 3;
    ASSERT_GE(result.size(), EXPECTED_OFFSET + 12)
            << "Output too short to contain the placeholder.";
    EXPECT_EQ(result.substr(EXPECTED_OFFSET, 12), "[  pending ]")
            << "Placeholder is not at byte offset " << EXPECTED_OFFSET
            << ". LOG_ELAPSED's pwrite offset derivation (PRETTY_TIME_LENGTH + 3) "
               "has drifted from what format() produces. Full line was:\n"
            << result;
    EXPECT_EQ(result.substr(0, EXPECTED_OFFSET), "[01-01-2025 12:00:00.000] ")
            << "The 26-byte prefix is not exactly \"[<timestamp>] \" as the "
               "offset math assumes.";
}

// append_newline=true terminates the line inside format()'s own buffer — the
// enter hook relies on this producing a ready-to-write line in one allocation
// (no separate push_back('\n') that would reallocate the exact-capacity string).
TEST(FormatTest, AppendNewlineTerminatesLine) {
    auto frame = make_frame("newline_probe");
    std::string with_nl = utils::format(frame, 1, "", true);
    std::string without_nl = utils::format(frame, 1);

    ASSERT_FALSE(with_nl.empty());
    EXPECT_EQ(with_nl.back(), '\n');
    // Only the terminator differs — the payload is byte-identical.
    EXPECT_EQ(with_nl.substr(0, with_nl.size() - 1), without_nl);
    // Default stays newline-free (unit-test and legacy call sites unaffected).
    EXPECT_EQ(without_nl.find('\n'), std::string::npos);
}

// The newline must also fit when the line was clamped to the buffer capacity:
// the truncated payload occupies BUF_SIZE - 1 bytes, and the '\n' lands in the
// last remaining byte — total exactly BUF_SIZE, never an overflow.
TEST(FormatTest, AppendNewlineFitsAfterTruncation) {
    std::string long_name(3000, 'X');
    auto frame = make_frame(long_name);
    std::string result = utils::format(frame, 1, "", true);

    // Keep in sync with BUF_SIZE in include/format.h.
    constexpr std::size_t BUF_SIZE = 2048;
    EXPECT_EQ(result.size(), BUF_SIZE);
    EXPECT_EQ(result.back(), '\n');
    EXPECT_EQ(result[result.size() - 2], 'X')
            << "Byte before the newline should be truncated name payload";
}

// Same guard combined with LOG_ADDR's address column: the address must land
// AFTER the after_timestamp splice, not before. trace.cpp relies on this
// ordering so the placeholder offset stays independent of LOG_ADDR.
TEST(FormatTest, AfterTimestampPrecedesAddressColumn) {
    void* addr = reinterpret_cast<void*>(0xDEADBEEF);
    auto frame = make_frame("func_with_addr", "f.cpp", 10, addr);
    std::string result = utils::format(frame, 1, "[  pending ] ");

    constexpr std::size_t EXPECTED_OFFSET = utils::PRETTY_TIME_LENGTH + 3;
    EXPECT_EQ(result.substr(EXPECTED_OFFSET, 12), "[  pending ]");
    // addr must come after the placeholder, not before.
    const auto addr_pos = result.find("addr:");
    ASSERT_NE(addr_pos, std::string::npos);
    EXPECT_GT(addr_pos, EXPECTED_OFFSET + 12)
            << "addr: column appears at offset " << addr_pos
            << " — should be AFTER the placeholder (which ends at "
            << (EXPECTED_OFFSET + 12) << "). LOG_ELAPSED layout has regressed.";
}

// -------- in-place patch layout (LOG_EXCEPTIONS markers) --------

// The tree glyph of a line must sit exactly where tree_glyph_offset() says, for
// every depth and every combination of the fixed-width columns that can precede
// the tree: the LOG_ELAPSED duration splice and the LOG_ADDR address column.
// The exit markers are pwritten at that offset, so a drift here would corrupt
// trace files instead of marking them.
TEST(FormatTest, TreeGlyphOffsetMatchesFormattedLines) {
    for (int with_addr = 0; with_addr <= 1; ++with_addr) {
        for (int with_duration = 0; with_duration <= 1; ++with_duration) {
            auto frame = make_frame("glyph_probe");
            if (with_addr) {
                frame.callee_address = reinterpret_cast<void*>(0x7fff12345678);
            }
            const char* splice = with_duration ? "[  pending ] " : "";
            const std::size_t extra = (with_duration ? 13u : 0u) + (with_addr ? utils::ADDR_COLUMN_WIDTH : 0u);
            // The first levels, the deepest level that is drawn, and lines beyond
            // it, whose depth number has three to six digits.
            for (int depth : { 1, 2, 3, 4, 5, 255, 256, 257, 300, 999, 1000, 3000, 100000 }) {
                const std::string line = utils::format(frame, depth, splice);
                const std::size_t offset = utils::tree_glyph_offset(depth, extra);
                ASSERT_LT(offset + 2, line.size()) << line;
                EXPECT_EQ(line.substr(offset, 3), "|_ ")
                        << "depth " << depth << " addr " << with_addr << " duration " << with_duration
                        << " offset " << offset << " line:\n" << line;
                // Everything after the glyph is the function name.
                EXPECT_EQ(line.substr(offset + 3, 11), "glyph_probe") << line;
                // The tracer reads the offset from the line it wrote.
                EXPECT_EQ(utils::written_glyph_offset(line.data(), line.size(), depth, extra),
                          static_cast<int>(offset));
            }
        }
    }
}

// The prefix width constants must describe what format() really writes.
TEST(FormatTest, PrefixWidthConstantsMatchOutput) {
    auto frame = make_frame("width_probe");
    const std::string plain = utils::format(frame, 0);
    EXPECT_EQ(plain.substr(0, utils::TIMESTAMP_PREFIX_WIDTH), "[01-01-2025 12:00:00.000] ");
    EXPECT_EQ(plain.substr(utils::TIMESTAMP_PREFIX_WIDTH, 11), "width_probe");

    frame.callee_address = reinterpret_cast<void*>(0x1234);
    const std::string with_addr = utils::format(frame, 0);
    const std::string column = with_addr.substr(utils::TIMESTAMP_PREFIX_WIDTH, utils::ADDR_COLUMN_WIDTH);
    EXPECT_EQ(column.substr(0, 9), "addr: [0x");
    EXPECT_EQ(column.substr(column.size() - 2), "] ");
    EXPECT_EQ(with_addr.substr(utils::TIMESTAMP_PREFIX_WIDTH + utils::ADDR_COLUMN_WIDTH, 11), "width_probe");
}

// The tree is drawn for MAX_DRAWN_DEPTH levels, each as before.
TEST(FormatTest, DeepestDrawnLevelHasOneSegmentPerLevel) {
    const auto frame = make_frame("deep");
    const std::string line = utils::format(frame, utils::MAX_DRAWN_DEPTH);
    std::string expected = "[01-01-2025 12:00:00.000] ";
    for (int i = 1; i < utils::MAX_DRAWN_DEPTH; ++i) {
        expected += "|  ";
    }
    expected += "|_ deep  (called from: test.cpp:42)";
    EXPECT_EQ(line, expected);
}

// A deeper line stays at that level's column and says its depth as a number.
TEST(FormatTest, LineBeyondTheDrawnLevelsCarriesItsDepthAsANumber) {
    const auto frame = make_frame("deep");
    std::string indentation;
    for (int i = 1; i < utils::MAX_DRAWN_DEPTH; ++i) {
        indentation += "|  ";
    }
    EXPECT_EQ(utils::format(frame, utils::MAX_DRAWN_DEPTH + 1),
              "[01-01-2025 12:00:00.000] " + indentation + "(depth 257) |_ deep  (called from: test.cpp:42)");
    EXPECT_EQ(utils::format(frame, 3000),
              "[01-01-2025 12:00:00.000] " + indentation + "(depth 3000) |_ deep  (called from: test.cpp:42)");
}

// A line used to end inside its tree prefix from a depth of about 660 on: no
// glyph, no name, no call site. Now the prefix stops growing, and a long name
// and its call site still fit at any depth.
TEST(FormatTest, DeepLineKeepsItsNameAndCallSite) {
    const std::string long_name(1000, 'N');
    const auto frame = make_frame(long_name, "/some/long/path/to/a/source/file.cpp", 1234);
    for (int depth : { 600, 663, 3000, 2000000000 }) {
        const std::string line = utils::format(frame, depth);
        EXPECT_LT(line.size(), utils::FORMAT_BUF_SIZE - 1) << "the line was cut at depth " << depth;
        EXPECT_NE(line.find("|_ " + long_name + "  (called from: /some/long/path/to/a/source/file.cpp:1234)"),
                  std::string::npos)
                << "depth " << depth << ":\n" << line;
    }
}

TEST(FormatTest, DepthNumberWidthCountsTheDigits) {
    EXPECT_EQ(utils::depth_number_width(1), 0u);
    EXPECT_EQ(utils::depth_number_width(utils::MAX_DRAWN_DEPTH), 0u);
    EXPECT_EQ(utils::depth_number_width(257), std::string("(depth 257) ").size());
    EXPECT_EQ(utils::depth_number_width(999), std::string("(depth 999) ").size());
    EXPECT_EQ(utils::depth_number_width(1000), std::string("(depth 1000) ").size());
    EXPECT_EQ(utils::depth_number_width(2147483647), std::string("(depth 2147483647) ").size());
}

// A mark is patched into the file at the offset written_glyph_offset() gives. It
// must say "none" for every line that has no glyph where the layout puts it.
TEST(FormatTest, WrittenGlyphOffsetIsNoneWhereTheLineHasNoGlyph) {
    const auto frame = make_frame("probe");
    // A depth-0 line has no glyph.
    const std::string top = utils::format(frame, 0);
    EXPECT_EQ(utils::written_glyph_offset(top.data(), top.size(), 0, 0), -1);

    // A line that was cut inside its prefix: 64 bytes are too few for the tree
    // of depth 20 (26 bytes of timestamp, 57 of tree). (Read from a volatile:
    // a size the compiler knows makes it warn about the cut, which is the
    // point here.)
    char buffer[256];
    volatile std::size_t small_size = 64;
    const std::size_t small = small_size;
    instrumentation::ResolvedFrameView view;
    view.timestamp = frame.timestamp.c_str();
    view.callee_function_name = &frame.callee_function_name;
    view.caller_filename = &frame.caller_filename;
    view.caller_line_number = frame.caller_line_number;
    const std::size_t size = utils::format_into(buffer, small, view, 20);
    ASSERT_LE(size, small);
    EXPECT_EQ(utils::written_glyph_offset(buffer, size, 20, 0), -1);

    // The right line read with the wrong layout (an address column that is not
    // there): the byte at that offset is not the glyph's.
    const std::string plain = utils::format(frame, 3);
    EXPECT_EQ(utils::written_glyph_offset(plain.data(), plain.size(), 3, 0),
              static_cast<int>(utils::TIMESTAMP_PREFIX_WIDTH + 6));
    EXPECT_EQ(utils::written_glyph_offset(plain.data(), plain.size(), 3, 1), -1);

    // An empty line.
    EXPECT_EQ(utils::written_glyph_offset("", 0, 1, 0), -1);
}
