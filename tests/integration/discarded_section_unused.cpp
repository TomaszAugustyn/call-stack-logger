/*
 * Copyright © 2020-2026 Tomasz Augustyn
 * All rights reserved.
 *
 * Project Name: Call Stack Logger
 * GitHub: https://github.com/TomaszAugustyn/call-stack-logger
 * Contact Email: t.augustyn@poczta.fm
 */

/*
 * Part of the discarded-section driver (see
 * discarded_section_traced_program.cpp): two functions with debug information
 * that nothing calls. The linker discards both (--gc-sections), and their
 * address ranges stay in the debug information with the address 0. The long
 * one is longer than the distance from the start of the file to the program's
 * code, and the two differ in length, which is what a list of address ranges
 * needs to look as if one range lay inside another. Hidden, so that a build
 * that exports every symbol discards them as well.
 */

#define TWO(statements) statements statements
#define STEPS_8 TWO(TWO(TWO(discarded_sink = discarded_sink * 31 + 7;)))
#define STEPS_64 TWO(TWO(TWO(STEPS_8)))
#define STEPS_512 TWO(TWO(TWO(STEPS_64)))
#define STEPS_4096 TWO(TWO(TWO(STEPS_512)))

__attribute__((visibility("hidden"))) volatile unsigned long discarded_sink;

__attribute__((visibility("hidden"), noinline)) unsigned long long_unused(unsigned long seed) {
    discarded_sink = seed;
    STEPS_4096
    STEPS_4096
    return discarded_sink;
}

__attribute__((visibility("hidden"), noinline)) unsigned long short_unused(unsigned long seed) {
    return seed + 1;
}
