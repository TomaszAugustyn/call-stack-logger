/*
 * Copyright © 2020-2026 Tomasz Augustyn
 * All rights reserved.
 *
 * Project Name: Call Stack Logger
 * GitHub: https://github.com/TomaszAugustyn/call-stack-logger
 * Contact Email: t.augustyn@poczta.fm
 */

/*
 * Unit tests for the way the vendored libbacktrace finds the compilation unit
 * of an address. It keeps the address ranges of all units of a file in one
 * sorted list, and its search takes the last range that starts at or before
 * the address. Ranges of different units can lie inside each other: a function
 * that several source files share is listed by each of their units once the
 * linker has kept one copy. A step after the sorting makes such a list
 * searchable, and the library compiles that step from a function of its own,
 * cslg_resolve_unit_addrs_overlap() (third_party/libbacktrace). libbacktrace's
 * original step left three kinds of layout out, and for an address in them it
 * reported no file, no line and no function.
 *
 * The tests give made-up ranges to libbacktrace's own code through
 * unit_ranges_hook.c, which runs what libbacktrace runs when it reads a file
 * (the merging of a unit's adjacent ranges, the sorting, the step, the search)
 * and reports the unit the search chose. Nothing of that logic is repeated
 * here. The last test compares the answers with a search through all ranges,
 * for layouts made at random.
 */

#include <cstddef>
#include <cstdint>
#include <gtest/gtest.h>
#include <string>
#include <vector>

// tests/unit/unit_ranges_hook.c
extern "C" int cslg_test_units_for_addresses(
        const std::uintptr_t* lows,
        const std::uintptr_t* highs,
        const int* units,
        std::size_t range_count,
        std::size_t unit_count,
        std::uintptr_t load_address,
        const std::uintptr_t* pcs,
        long* chosen,
        std::size_t pc_count);

namespace {

// The addresses low <= address < high belong to compilation unit `unit`.
struct Range {
    std::uintptr_t low;
    std::uintptr_t high;
    int unit;
};

const long NO_UNIT = -1;

// A load address far from every range of the tests that are not about
// discarded sections: a range that starts at a file's load address is what a
// discarded section leaves behind, and is treated apart.
const std::uintptr_t ELSEWHERE = static_cast<std::uintptr_t>(1) << 40;

// The unit libbacktrace's search uses for each address, NO_UNIT where it finds
// none. The ranges are given in the order a file's units list them.
std::vector<long> units_for(const std::vector<Range>& ranges, const std::vector<std::uintptr_t>& addresses,
                            std::uintptr_t load_address = ELSEWHERE) {
    std::vector<std::uintptr_t> lows;
    std::vector<std::uintptr_t> highs;
    std::vector<int> units;
    int unit_count = 0;
    for (const Range& range : ranges) {
        lows.push_back(range.low);
        highs.push_back(range.high);
        units.push_back(range.unit);
        unit_count = range.unit + 1 > unit_count ? range.unit + 1 : unit_count;
    }
    std::vector<long> chosen(addresses.size(), NO_UNIT);
    const int ok = cslg_test_units_for_addresses(
            lows.data(), highs.data(), units.data(), ranges.size(), static_cast<std::size_t>(unit_count),
            load_address, addresses.data(), chosen.data(), addresses.size());
    EXPECT_EQ(ok, 1) << "the hook could not allocate";
    return chosen;
}

long unit_for(const std::vector<Range>& ranges, std::uintptr_t address,
              std::uintptr_t load_address = ELSEWHERE) {
    return units_for(ranges, { address }, load_address)[0];
}

// Units whose code lies side by side: the list needs nothing done to it.
TEST(UnitRangesTest, UnitsThatShareNoCode) {
    const std::vector<Range> ranges = { { 100, 200, 0 }, { 200, 300, 1 }, { 400, 500, 2 } };
    EXPECT_EQ(unit_for(ranges, 99), NO_UNIT);
    EXPECT_EQ(unit_for(ranges, 100), 0);
    EXPECT_EQ(unit_for(ranges, 199), 0);
    EXPECT_EQ(unit_for(ranges, 200), 1);
    EXPECT_EQ(unit_for(ranges, 299), 1);
    EXPECT_EQ(unit_for(ranges, 300), NO_UNIT); // the gap between two units
    EXPECT_EQ(unit_for(ranges, 399), NO_UNIT);
    EXPECT_EQ(unit_for(ranges, 400), 2);
    EXPECT_EQ(unit_for(ranges, 500), NO_UNIT);
}

// What libbacktrace does when it reads a unit's ranges: a range that starts
// where the one before it ended, or one byte behind that, becomes one range
// with it. The other tests and the random one count on this.
TEST(UnitRangesTest, AdjacentRangesOfAUnitAreOneRange) {
    const std::vector<Range> ranges = { { 100, 110, 0 }, { 110, 120, 0 }, { 121, 130, 0 }, { 132, 140, 0 } };
    EXPECT_EQ(unit_for(ranges, 119), 0);
    EXPECT_EQ(unit_for(ranges, 120), 0); // the one byte between two ranges is taken in
    EXPECT_EQ(unit_for(ranges, 129), 0);
    EXPECT_EQ(unit_for(ranges, 130), NO_UNIT); // two bytes are a gap
    EXPECT_EQ(unit_for(ranges, 131), NO_UNIT);
    EXPECT_EQ(unit_for(ranges, 132), 0);
}

// One range inside a longer one, with more of the file behind both: the case
// libbacktrace's own step was written for.
TEST(UnitRangesTest, ARangeInsideALongerOne) {
    const std::vector<Range> ranges = { { 10, 20, 0 }, { 20, 30, 0 }, { 12, 15, 1 }, { 50, 60, 2 } };
    EXPECT_EQ(unit_for(ranges, 11), 0);
    EXPECT_EQ(unit_for(ranges, 12), 1); // the range that started last answers
    EXPECT_EQ(unit_for(ranges, 14), 1);
    EXPECT_EQ(unit_for(ranges, 15), 0); // behind the inner range, the outer one again
    EXPECT_EQ(unit_for(ranges, 29), 0);
    EXPECT_EQ(unit_for(ranges, 30), NO_UNIT);
    EXPECT_EQ(unit_for(ranges, 55), 2);
}

// The layout of SharedInlineFunctionsTest. Unit 0 is the source file whose
// copies the linker kept: its range runs over three shared functions (200 to
// 290) and over a function of its own behind them. Unit 1 uses all three and
// lists them as one range, unit 2 uses the second. So a range lies inside a
// range that lies inside a range, and the function behind the three was not
// found: the original step inserted the rest of unit 1's range behind unit 2's
// and went on without the rest of unit 0's.
TEST(UnitRangesTest, TheRestBehindARangeThatHasRangesInside) {
    const std::vector<Range> ranges = {
        { 100, 200, 0 }, { 200, 230, 0 }, { 230, 260, 0 }, { 260, 290, 0 }, { 290, 320, 0 }, { 320, 400, 0 },
        { 400, 450, 1 }, { 200, 230, 1 }, { 230, 260, 1 }, { 260, 290, 1 },
        { 450, 500, 2 }, { 230, 260, 2 },
    };
    EXPECT_EQ(unit_for(ranges, 150), 0);
    EXPECT_EQ(unit_for(ranges, 210), 1);
    EXPECT_EQ(unit_for(ranges, 240), 2);
    EXPECT_EQ(unit_for(ranges, 270), 1); // behind unit 2's range, the rest of unit 1's
    EXPECT_EQ(unit_for(ranges, 290), 0); // the function behind the three: this was not found
    EXPECT_EQ(unit_for(ranges, 319), 0);
    EXPECT_EQ(unit_for(ranges, 399), 0);
    EXPECT_EQ(unit_for(ranges, 400), 1);
    EXPECT_EQ(unit_for(ranges, 450), 2);
    EXPECT_EQ(unit_for(ranges, 500), NO_UNIT);
}

// Ranges inside each other three deep: behind each, the one around it answers.
TEST(UnitRangesTest, BehindARangeTheOneAroundItAnswers) {
    const std::vector<Range> ranges = {
        { 0, 100, 0 }, { 10, 80, 1 }, { 20, 60, 2 }, { 30, 40, 3 }, { 200, 210, 4 }
    };
    EXPECT_EQ(unit_for(ranges, 5), 0);
    EXPECT_EQ(unit_for(ranges, 15), 1);
    EXPECT_EQ(unit_for(ranges, 25), 2);
    EXPECT_EQ(unit_for(ranges, 35), 3);
    EXPECT_EQ(unit_for(ranges, 45), 2);
    EXPECT_EQ(unit_for(ranges, 65), 1);
    EXPECT_EQ(unit_for(ranges, 85), 0);
    EXPECT_EQ(unit_for(ranges, 100), NO_UNIT);
    EXPECT_EQ(unit_for(ranges, 205), 4);
}

// The list ends inside a longer range. The original step then lost the entry
// it had inserted for the rest of that range: the walk that inserted it did
// not report where it had stopped, and its caller wrote over it.
TEST(UnitRangesTest, TheLastRangesOfAFile) {
    const std::vector<Range> ranges = { { 10, 100, 0 }, { 20, 30, 1 } };
    EXPECT_EQ(unit_for(ranges, 15), 0);
    EXPECT_EQ(unit_for(ranges, 25), 1);
    EXPECT_EQ(unit_for(ranges, 30), 0);
    EXPECT_EQ(unit_for(ranges, 99), 0);
    EXPECT_EQ(unit_for(ranges, 100), NO_UNIT);
}

// A shorter range starts at the very address the longer one starts at, and
// another range follows inside the longer one. The original step looked for a
// range that starts later and ends earlier than the one before it, found none
// here and left the list as it was.
TEST(UnitRangesTest, ARangeThatStartsWhereTheLongerOneStarts) {
    const std::vector<Range> ranges = { { 100, 200, 0 }, { 100, 120, 1 }, { 120, 140, 2 } };
    EXPECT_EQ(unit_for(ranges, 110), 1);
    EXPECT_EQ(unit_for(ranges, 130), 2);
    EXPECT_EQ(unit_for(ranges, 140), 0);
    EXPECT_EQ(unit_for(ranges, 199), 0);
    EXPECT_EQ(unit_for(ranges, 200), NO_UNIT);
}

// Two units list the same range, as two source files do for a function both
// use. Either unit describes it.
TEST(UnitRangesTest, SeveralUnitsWithOneRange) {
    const std::vector<Range> ranges = { { 0, 300, 0 }, { 100, 150, 1 }, { 100, 150, 2 }, { 400, 410, 3 } };
    const long chosen = unit_for(ranges, 120);
    EXPECT_TRUE(chosen == 1 || chosen == 2) << chosen;
    EXPECT_EQ(unit_for(ranges, 150), 0);
    EXPECT_EQ(unit_for(ranges, 299), 0);
    EXPECT_EQ(unit_for(ranges, 300), NO_UNIT);
}

// Ranges that overlap in part: each unit lists a run of functions, and the
// runs share their ends. A first correction of the original step, which only
// added the entries it had left out, hid the last range here behind an entry
// for the rest of an earlier one.
TEST(UnitRangesTest, RangesThatOverlapInPart) {
    const std::vector<Range> chain = { { 10, 50, 0 }, { 30, 70, 1 }, { 60, 90, 2 } };
    EXPECT_EQ(unit_for(chain, 20), 0);
    EXPECT_EQ(unit_for(chain, 40), 1);
    EXPECT_EQ(unit_for(chain, 55), 1);
    EXPECT_EQ(unit_for(chain, 65), 2);
    EXPECT_EQ(unit_for(chain, 89), 2);
    EXPECT_EQ(unit_for(chain, 90), NO_UNIT);

    const std::vector<Range> tangle = {
        { 49, 74, 4 }, { 52, 69, 0 }, { 52, 68, 1 }, { 53, 79, 0 }, { 56, 72, 2 }, { 63, 84, 3 },
        { 65, 89, 1 },
    };
    EXPECT_EQ(unit_for(tangle, 50), 4);
    EXPECT_EQ(unit_for(tangle, 70), 1); // the range that started last and still covers it
    EXPECT_EQ(unit_for(tangle, 85), 1);
    EXPECT_EQ(unit_for(tangle, 88), 1);
    EXPECT_EQ(unit_for(tangle, 89), NO_UNIT);
}

// An address that no unit covers gets no unit, also between ranges that lie
// inside a longer one's neighbourhood.
TEST(UnitRangesTest, AnAddressNoUnitCoversStaysUnknown) {
    const std::vector<Range> ranges = { { 100, 150, 0 }, { 110, 120, 1 }, { 200, 220, 2 }, { 205, 210, 3 } };
    EXPECT_EQ(unit_for(ranges, 149), 0);
    EXPECT_EQ(unit_for(ranges, 150), NO_UNIT);
    EXPECT_EQ(unit_for(ranges, 199), NO_UNIT);
    EXPECT_EQ(unit_for(ranges, 215), 2);
    EXPECT_EQ(unit_for(ranges, 220), NO_UNIT);
    EXPECT_EQ(unit_for({}, 100), NO_UNIT);
}

// What a discarded section leaves behind. The linker dropped two functions
// (--gc-sections, or copies of inline functions it did not keep) and wrote 0
// for their addresses, so units 0 and 1 each list a range that starts at the
// file's load address, 1000 here, over the first bytes of the file's image.
// Units 2 and 3 list real code. 1035 and 1060 are code that no unit
// describes: compiled without -g, say. A step that took unit 0's range for one
// that "started earlier and has not ended" gave both addresses to unit 0, and
// the trace named a function that is not in the program. They belong to no
// unit.
TEST(UnitRangesTest, RangesOfDiscardedSectionsFillNoGaps) {
    const std::uintptr_t load_address = 1000;
    const std::vector<Range> ranges = {
        { 1000, 1080, 0 }, { 1000, 1020, 1 }, { 1020, 1030, 2 }, { 1040, 1050, 3 }
    };
    EXPECT_EQ(unit_for(ranges, 1025, load_address), 2);
    EXPECT_EQ(unit_for(ranges, 1035, load_address), NO_UNIT);
    EXPECT_EQ(unit_for(ranges, 1045, load_address), 3);
    EXPECT_EQ(unit_for(ranges, 1060, load_address), NO_UNIT);
    EXPECT_EQ(unit_for(ranges, 1080, load_address), NO_UNIT);
    // The same ranges anywhere else are ranges of code, and then unit 0's
    // covers what lies behind the others.
    EXPECT_EQ(unit_for(ranges, 1035), 0);
    EXPECT_EQ(unit_for(ranges, 1060), 0);
}

// The four values linkers write for the address of a discarded section: 0
// (GNU ld, gold, lld), 1 (GNU ld and lld in .debug_ranges), -1 and -2 (lld
// when it is told to, or in certain versions). Each time a
// long range starts there and two units have real code inside its span, one
// of them with a range inside the other's, so that the list is rewritten.
TEST(UnitRangesTest, EveryLinkersMarkOfADiscardedSection) {
    const std::uintptr_t load_address = 5000;
    for (const std::uintptr_t mark : { std::uintptr_t(0), std::uintptr_t(1), ~std::uintptr_t(0),
                                       ~std::uintptr_t(0) - 1 }) {
        const std::uintptr_t start = load_address + mark;
        const std::vector<Range> ranges = {
            { start, start + 400, 0 }, { 5100, 5200, 1 }, { 5120, 5140, 2 }, { 5300, 5310, 1 }
        };
        EXPECT_EQ(unit_for(ranges, 5110, load_address), 1) << "mark " << mark;
        EXPECT_EQ(unit_for(ranges, 5130, load_address), 2) << "mark " << mark;
        EXPECT_EQ(unit_for(ranges, 5150, load_address), 1) << "mark " << mark; // behind the inner range
        EXPECT_EQ(unit_for(ranges, 5250, load_address), NO_UNIT) << "mark " << mark;
        EXPECT_EQ(unit_for(ranges, 5305, load_address), 1) << "mark " << mark;
        EXPECT_EQ(unit_for(ranges, 5350, load_address), NO_UNIT) << "mark " << mark;
    }
}

// A range that ends before it starts, or where it starts, covers nothing. It
// must not disturb the ranges around it either: the step counts on a range
// ending behind its start.
TEST(UnitRangesTest, ARangeThatEndsBeforeItStartsCoversNothing) {
    const std::vector<Range> ranges = {
        { 100, 200, 0 }, { 150, 120, 1 }, { 160, 160, 2 }, { 130, 140, 3 }, { 300, 400, 2 }
    };
    EXPECT_EQ(unit_for(ranges, 110), 0);
    EXPECT_EQ(unit_for(ranges, 135), 3);
    EXPECT_EQ(unit_for(ranges, 145), 0);
    EXPECT_EQ(unit_for(ranges, 150), 0);
    EXPECT_EQ(unit_for(ranges, 160), 0);
    EXPECT_EQ(unit_for(ranges, 199), 0);
    EXPECT_EQ(unit_for(ranges, 250), NO_UNIT);
    EXPECT_EQ(unit_for(ranges, 350), 2);
}

// A small generator of numbers, the same on every machine.
struct Numbers {
    std::uint64_t state = 88172645463325252ULL;
    unsigned next() {
        state ^= state << 13;
        state ^= state >> 7;
        state ^= state << 17;
        return static_cast<unsigned>(state >> 11);
    }
};

// What libbacktrace holds once it has read the ranges (see
// AdjacentRangesOfAUnitAreOneRange): the same ranges, a unit's adjacent ones
// joined.
std::vector<Range> as_libbacktrace_joins_them(const std::vector<Range>& ranges) {
    std::vector<Range> joined;
    for (const Range& range : ranges) {
        if (!joined.empty() && joined.back().unit == range.unit
            && (range.low == joined.back().high || range.low == joined.back().high + 1)) {
            if (range.high > joined.back().high) {
                joined.back().high = range.high;
            }
        } else {
            joined.push_back(range);
        }
    }
    return joined;
}

std::string describe(const std::vector<Range>& ranges) {
    std::string text;
    for (const Range& range : ranges) {
        text += " unit " + std::to_string(range.unit) + " [" + std::to_string(range.low) + ", "
                + std::to_string(range.high) + ")";
    }
    return text;
}

// Layouts made at random, of two kinds. In the first, functions lie one after
// the other and every unit lists some of them, as source files do that share
// functions of which the linker kept one copy; the first unit lists nearly
// all. In the second, the ranges have any start, any length and any unit. For
// the first and the last address of every range and the addresses next to
// them, the search has to find a unit exactly when some range covers the
// address, and the unit it finds has to have a range that covers it. With the
// original step about half of these layouts have an address that is not found.
TEST(UnitRangesTest, RandomLayoutsAgreeWithASearchThroughAllRanges) {
    Numbers numbers;
    for (int layout = 0; layout < 20000; ++layout) {
        std::vector<Range> ranges;
        const int unit_count = 2 + static_cast<int>(numbers.next() % 5);
        if (layout % 2 == 0) {
            const int functions = 4 + static_cast<int>(numbers.next() % 16);
            std::vector<std::uintptr_t> starts;
            std::vector<std::uintptr_t> ends;
            std::uintptr_t at = 100;
            for (int f = 0; f < functions; ++f) {
                const std::uintptr_t length = 4 + numbers.next() % 9;
                // a function ends where the next one starts, or a few bytes before
                const std::uintptr_t padding = numbers.next() % 4 == 0 ? 1 + numbers.next() % 3 : 0;
                starts.push_back(at);
                ends.push_back(at + length);
                at += length + padding;
            }
            for (int unit = 0; unit < unit_count; ++unit) {
                for (int f = 0; f < functions; ++f) {
                    const bool listed = unit == 0 ? numbers.next() % 8 != 0 : numbers.next() % 3 == 0;
                    if (listed) {
                        ranges.push_back({ starts[f], ends[f], unit });
                    }
                }
            }
        } else {
            const int count = 2 + static_cast<int>(numbers.next() % 14);
            for (int i = 0; i < count; ++i) {
                const std::uintptr_t low = 10 + numbers.next() % 60;
                const std::uintptr_t high = low + 1 + numbers.next() % 30;
                ranges.push_back({ low, high, static_cast<int>(numbers.next() % unit_count) });
            }
        }
        if (ranges.empty()) {
            continue;
        }

        std::vector<std::uintptr_t> addresses;
        for (const Range& range : ranges) {
            addresses.push_back(range.low - 1);
            addresses.push_back(range.low);
            addresses.push_back(range.high - 1);
            addresses.push_back(range.high);
        }
        const std::vector<long> chosen = units_for(ranges, addresses);
        const std::vector<Range> joined = as_libbacktrace_joins_them(ranges);
        for (std::size_t i = 0; i < addresses.size(); ++i) {
            bool covered = false;
            bool chosen_covers = false;
            for (const Range& range : joined) {
                if (range.low <= addresses[i] && addresses[i] < range.high) {
                    covered = true;
                    chosen_covers = chosen_covers || chosen[i] == range.unit;
                }
            }
            if (covered) {
                ASSERT_TRUE(chosen_covers)
                        << "address " << addresses[i] << " is covered, and the search answered " << chosen[i]
                        << " in layout " << layout << ":" << describe(ranges);
            } else {
                ASSERT_EQ(chosen[i], NO_UNIT)
                        << "no range covers address " << addresses[i] << " in layout " << layout << ":"
                        << describe(ranges);
            }
        }
    }
}

// Random layouts of real code with what discarded sections and damaged debug
// information add: one to four ranges that start at one of the linkers' marks
// (some longer than all the code), and now and then a range that ends before
// it starts. An address that a range of code covers has to be found in a unit
// with such a range. An address that none covers, behind the start of some
// range of code, has to stay unknown: nothing may be inserted for it from a
// discarded section's range. In front of all code the original list is left
// as it is, so there the search may still land in a discarded section's range
// that covers the address, as it does with the original step.
TEST(UnitRangesTest, RandomLayoutsWithDiscardedSections) {
    Numbers numbers;
    const std::uintptr_t load_address = 100000;
    // (A constant needs no capture, and Clang warns about one.)
    const auto discarded = [](const Range& range) { return range.low - load_address + 2 <= 3; };
    for (int layout = 0; layout < 20000; ++layout) {
        std::vector<Range> ranges;
        const int unit_count = 2 + static_cast<int>(numbers.next() % 5);
        const int count = 2 + static_cast<int>(numbers.next() % 12);
        for (int i = 0; i < count; ++i) {
            const std::uintptr_t low = load_address + 40 + numbers.next() % 60;
            const std::uintptr_t high = low + 1 + numbers.next() % 30;
            ranges.push_back({ low, high, static_cast<int>(numbers.next() % unit_count) });
        }
        const int marks = 1 + static_cast<int>(numbers.next() % 4);
        for (int i = 0; i < marks; ++i) {
            const std::uintptr_t low = load_address + numbers.next() % 4 - 2;
            const std::uintptr_t high = low + 1 + numbers.next() % 200;
            const Range range = { low, high, static_cast<int>(numbers.next() % unit_count) };
            ranges.insert(ranges.begin() + numbers.next() % (ranges.size() + 1), range);
        }
        if (numbers.next() % 3 == 0) {
            const std::uintptr_t low = load_address + 40 + numbers.next() % 60;
            const std::uintptr_t high = low - numbers.next() % 20;
            const Range range = { low, high, static_cast<int>(numbers.next() % unit_count) };
            ranges.insert(ranges.begin() + numbers.next() % (ranges.size() + 1), range);
        }

        std::vector<std::uintptr_t> addresses;
        for (const Range& range : ranges) {
            addresses.push_back(range.low - 1);
            addresses.push_back(range.low);
            addresses.push_back(range.high - 1);
            addresses.push_back(range.high);
        }
        const std::vector<long> chosen = units_for(ranges, addresses, load_address);
        const std::vector<Range> joined = as_libbacktrace_joins_them(ranges);
        for (std::size_t i = 0; i < addresses.size(); ++i) {
            bool covered_by_code = false;
            bool chosen_is_code_that_covers = false;
            bool chosen_is_a_discarded_range_that_covers = false;
            bool code_starts_at_or_before = false;
            for (const Range& range : joined) {
                if (range.high <= range.low) {
                    continue; // covers nothing
                }
                const bool covers = range.low <= addresses[i] && addresses[i] < range.high;
                if (discarded(range)) {
                    chosen_is_a_discarded_range_that_covers
                            = chosen_is_a_discarded_range_that_covers || (covers && chosen[i] == range.unit);
                } else {
                    code_starts_at_or_before = code_starts_at_or_before || range.low <= addresses[i];
                    covered_by_code = covered_by_code || covers;
                    chosen_is_code_that_covers
                            = chosen_is_code_that_covers || (covers && chosen[i] == range.unit);
                }
            }
            if (covered_by_code) {
                ASSERT_TRUE(chosen_is_code_that_covers)
                        << "address " << addresses[i] << " is covered by code, and the search answered "
                        << chosen[i] << " in layout " << layout << ":" << describe(ranges);
            } else if (code_starts_at_or_before) {
                ASSERT_EQ(chosen[i], NO_UNIT)
                        << "no range of code covers address " << addresses[i] << " in layout " << layout
                        << ":" << describe(ranges);
            } else {
                ASSERT_TRUE(chosen[i] == NO_UNIT || chosen_is_a_discarded_range_that_covers)
                        << "address " << addresses[i] << " in front of all code got unit " << chosen[i]
                        << " in layout " << layout << ":" << describe(ranges);
            }
        }
    }
}

} // namespace
