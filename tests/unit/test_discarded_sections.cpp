/*
 * Copyright © 2020-2026 Tomasz Augustyn
 * All rights reserved.
 *
 * Project Name: Call Stack Logger
 * GitHub: https://github.com/TomaszAugustyn/call-stack-logger
 * Contact Email: t.augustyn@poczta.fm
 */

/*
 * Unit tests for what the vendored libbacktrace does with the debug
 * information of a section that the linker discarded. The function's address
 * range and its rows of the line table stay in the file, with a fixed value
 * where the section's address was: 0 (GNU ld, gold, lld), 1 at both ends of
 * an entry of .debug_ranges (GNU ld, lld), -1 or -2 (lld when it is told to,
 * or in certain versions). libbacktrace read them like the description
 * of live code and added the file's load address, which puts them over the
 * first bytes of a position-independent file. The library compiles dwarf.c
 * from a copy that drops them where they are read
 * (third_party/libbacktrace/cslg_discarded_sections.h).
 *
 * The tests give a made-up range and made-up line number programs to
 * libbacktrace's own readers through unit_ranges_hook.c: add_ranges(), through
 * which the ranges of every unit and every function pass, and
 * read_line_program().
 */

#include <cstddef>
#include <cstdint>
#include <gtest/gtest.h>
#include <utility>
#include <vector>

// tests/unit/unit_ranges_hook.c
extern "C" int cslg_test_range_as_read(std::uintptr_t low, std::uintptr_t high, std::uintptr_t load_address,
                                       std::uintptr_t* read_low, std::uintptr_t* read_high);
extern "C" int cslg_test_line_rows(const unsigned char* program, std::size_t size, std::uintptr_t load_address,
                                   std::uintptr_t* pcs, int* lines, std::size_t capacity, std::size_t* count);

namespace {

// Where a position-independent executable is loaded, and where a file linked
// to a fixed address is: there the addresses of the file are the addresses of
// the process.
const std::uintptr_t LOADED_AT = static_cast<std::uintptr_t>(0x555555554000);
const std::uintptr_t NOT_MOVED = 0;

const std::uintptr_t HIGHEST = ~static_cast<std::uintptr_t>(0);

// A line number program, opcode by opcode.
class LineProgram {
public:
    // DW_LNE_set_address: the next row is at this address of the file.
    LineProgram& at(std::uintptr_t address) {
        bytes_.push_back(0);
        bytes_.push_back(static_cast<unsigned char>(1 + sizeof(address)));
        bytes_.push_back(2);
        const unsigned char* raw = reinterpret_cast<const unsigned char*>(&address);
        bytes_.insert(bytes_.end(), raw, raw + sizeof(address));
        return *this;
    }
    // A special opcode: advances the address by `bytes` (0 to 16) and the line
    // by one, and adds a row.
    LineProgram& row_after(unsigned bytes) {
        bytes_.push_back(static_cast<unsigned char>((1 + 5) + 14 * bytes + 13));
        return *this;
    }
    // DW_LNS_copy: adds a row at the address and line reached.
    LineProgram& row_here() {
        bytes_.push_back(1);
        return *this;
    }
    // DW_LNE_end_sequence.
    LineProgram& end() {
        bytes_.push_back(0);
        bytes_.push_back(1);
        bytes_.push_back(1);
        return *this;
    }
    const std::vector<unsigned char>& bytes() const { return bytes_; }

private:
    std::vector<unsigned char> bytes_;
};

using Rows = std::vector<std::pair<std::uintptr_t, int>>;

// The rows libbacktrace keeps of the program, as (address in the process,
// line).
Rows rows_of(const LineProgram& program, std::uintptr_t load_address) {
    std::uintptr_t pcs[64];
    int lines[64];
    std::size_t count = 0;
    const int ok = cslg_test_line_rows(program.bytes().data(), program.bytes().size(), load_address, pcs, lines,
                                       64, &count);
    EXPECT_EQ(ok, 1);
    EXPECT_LE(count, 64u);
    Rows rows;
    for (std::size_t i = 0; i < count && i < 64; ++i) {
        rows.emplace_back(pcs[i], lines[i]);
    }
    return rows;
}

// Whether add_ranges() hands the range on, and what it hands on.
struct AsRead {
    int kept;
    std::uintptr_t low;
    std::uintptr_t high;
};

AsRead range_as_read(std::uintptr_t low, std::uintptr_t high, std::uintptr_t load_address) {
    AsRead result{ 0, 0, 0 };
    result.kept = cslg_test_range_as_read(low, high, load_address, &result.low, &result.high);
    return result;
}

} // namespace

// A range of code is handed on with the load address added, as before.
TEST(DiscardedSectionsTest, RangeOfCodeIsReadWithTheLoadAddressAdded) {
    for (const std::uintptr_t load_address : { LOADED_AT, NOT_MOVED }) {
        const AsRead code = range_as_read(0x1040, 0x10a0, load_address);
        EXPECT_EQ(code.kept, 1);
        EXPECT_EQ(code.low, load_address + 0x1040);
        EXPECT_EQ(code.high, load_address + 0x10a0);
        // The lowest address that is not one of the four values.
        const AsRead low_code = range_as_read(2, 0x40, load_address);
        EXPECT_EQ(low_code.kept, 1);
        EXPECT_EQ(low_code.low, load_address + 2);
        // And the highest.
        EXPECT_EQ(range_as_read(HIGHEST - 2, HIGHEST, load_address).kept, 1);
    }
}

// A range that starts at one of the values a linker writes for a discarded
// section is not handed on: a long function at 0, the empty range at 1, and
// -1 and -2, where the end wraps around to a small address.
TEST(DiscardedSectionsTest, RangeOfADiscardedSectionIsDropped) {
    for (const std::uintptr_t load_address : { LOADED_AT, NOT_MOVED }) {
        EXPECT_EQ(range_as_read(0, 0x38000, load_address).kept, 0) << "load address " << load_address;
        EXPECT_EQ(range_as_read(0, 1, load_address).kept, 0);
        EXPECT_EQ(range_as_read(1, 1, load_address).kept, 0);
        EXPECT_EQ(range_as_read(HIGHEST, HIGHEST + 0x200, load_address).kept, 0);
        EXPECT_EQ(range_as_read(HIGHEST - 1, HIGHEST - 1, load_address).kept, 0);
    }
}

// A range that covers no address is not handed on either: an empty one, which
// is how the compiler describes an inlined function that it optimized away,
// and one that ends before it starts. In the sorted list of a function's
// inlined children an empty range hid the inlined function around it. A range
// of a single byte is a range like any other.
TEST(DiscardedSectionsTest, RangeThatCoversNothingIsDropped) {
    for (const std::uintptr_t load_address : { LOADED_AT, NOT_MOVED }) {
        EXPECT_EQ(range_as_read(0x1040, 0x1040, load_address).kept, 0) << "load address " << load_address;
        EXPECT_EQ(range_as_read(0x1040, 0x1030, load_address).kept, 0);
        const AsRead one_byte = range_as_read(0x1040, 0x1041, load_address);
        EXPECT_EQ(one_byte.kept, 1);
        EXPECT_EQ(one_byte.low, load_address + 0x1040);
        EXPECT_EQ(one_byte.high, load_address + 0x1041);
    }
}

// A sequence of the line table that describes code keeps its rows, with the
// load address added.
TEST(DiscardedSectionsTest, LineSequenceOfCodeKeepsItsRows) {
    LineProgram program;
    program.at(0x1040).row_after(0).row_after(4).row_after(7).end();
    EXPECT_EQ(rows_of(program, LOADED_AT),
              (Rows{ { LOADED_AT + 0x1040, 2 }, { LOADED_AT + 0x1044, 3 }, { LOADED_AT + 0x104b, 4 } }));
    EXPECT_EQ(rows_of(program, NOT_MOVED), (Rows{ { 0x1040, 2 }, { 0x1044, 3 }, { 0x104b, 4 } }));
}

// The rows of a discarded function start at address 0 of the file and would
// lie over the first bytes of the file's image, between the rows of the code
// there. None of them is kept, whichever of the two opcodes adds the row, and
// the sequences before and after are read as before.
TEST(DiscardedSectionsTest, LineSequenceOfADiscardedSectionIsDropped) {
    LineProgram program;
    program.at(0x1040).row_after(0).row_after(4).end();
    program.at(0).row_after(0).row_after(16).row_here().row_after(16).row_after(16).end();
    program.at(0x2000).row_after(0).row_after(3).end();
    EXPECT_EQ(rows_of(program, LOADED_AT), (Rows{ { LOADED_AT + 0x1040, 2 },
                                                    { LOADED_AT + 0x1044, 3 },
                                                    { LOADED_AT + 0x2000, 2 },
                                                    { LOADED_AT + 0x2003, 3 } }));
}

// The other values: 1, and -1 and -2, from which the addresses of the rows
// wrap around to the start of the image.
TEST(DiscardedSectionsTest, LineSequenceAtEveryValueALinkerWritesIsDropped) {
    for (const std::uintptr_t start : { static_cast<std::uintptr_t>(0), static_cast<std::uintptr_t>(1), HIGHEST,
                                        HIGHEST - 1 }) {
        LineProgram program;
        program.at(start).row_after(0).row_after(8).row_after(8).end();
        program.at(0x3000).row_after(0).end();
        EXPECT_EQ(rows_of(program, LOADED_AT), (Rows{ { LOADED_AT + 0x3000, 2 } })) << "start " << start;
        EXPECT_EQ(rows_of(program, NOT_MOVED), (Rows{ { 0x3000, 2 } })) << "start " << start;
    }
    // 2 and -3 are addresses like any other.
    LineProgram low;
    low.at(2).row_after(0).end();
    EXPECT_EQ(rows_of(low, LOADED_AT), (Rows{ { LOADED_AT + 2, 2 } }));
    LineProgram high;
    high.at(HIGHEST - 2).row_after(0).end();
    EXPECT_EQ(rows_of(high, LOADED_AT), (Rows{ { LOADED_AT + (HIGHEST - 2), 2 } }));
}

// A compiler that writes the address of every row (GCC without the
// assembler's help) repeats DW_LNE_set_address inside a sequence. Each one
// decides for the rows that follow it.
TEST(DiscardedSectionsTest, EachSetAddressDecidesForTheRowsBehindIt) {
    LineProgram discarded;
    discarded.at(0).row_here().at(0).row_here().at(0).row_here().end();
    EXPECT_EQ(rows_of(discarded, LOADED_AT), (Rows{}));

    LineProgram live;
    live.at(0x1040).row_here().at(0x1048).row_here().end();
    EXPECT_EQ(rows_of(live, LOADED_AT), (Rows{ { LOADED_AT + 0x1040, 1 }, { LOADED_AT + 0x1048, 1 } }));
}
