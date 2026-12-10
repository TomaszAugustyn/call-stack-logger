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
 * discarded_section_traced_program.cpp): one compilation unit with a function
 * that runs and a very long one that nothing calls. The linker discards the
 * long one (--gc-sections), and what the debug information says about it
 * stays behind with the address 0: its address range, and its rows of the
 * unit's line table. In a position-independent file those rows lie over the
 * first bytes of the file's image, between the rows of the function that runs.
 * A symbolizer that takes them for code gives the calls of the running
 * function lines of the discarded one.
 *
 * The function that runs comes first, so that its rows are the earlier ones in
 * the line table: where a row of each kind has the same address, a reader that
 * keeps both answers with the later one.
 */

#include <cstdio>

// discarded_section_traced_program.cpp
void on_event();

__attribute__((visibility("hidden"))) volatile unsigned long mixed_unit_sink;

// Sixteen calls, back to back and each on a line of its own. The first line is
// printed, so the test knows which lines the trace has to name.
__attribute__((visibility("hidden"), noinline)) void runs_beside_the_discarded_function() {
    std::printf("FIRST_CALL_LINE=%d\n", __LINE__ + 1);
    on_event();
    on_event();
    on_event();
    on_event();
    on_event();
    on_event();
    on_event();
    on_event();
    on_event();
    on_event();
    on_event();
    on_event();
    on_event();
    on_event();
    on_event();
    on_event();
}

// Two statements on two lines. The function below consists of 4,096 inlined
// copies of this one, so its rows of the line table change line every few
// bytes, all the way through its 130 KB of code.
__attribute__((always_inline, no_instrument_function)) inline void mixed_unit_step() {
    mixed_unit_sink = mixed_unit_sink * 31;
    mixed_unit_sink = mixed_unit_sink + 7;
}

#define TWO(statements) statements statements
#define STEPS_8 TWO(TWO(TWO(mixed_unit_step();)))
#define STEPS_64 TWO(TWO(TWO(STEPS_8)))
#define STEPS_512 TWO(TWO(TWO(STEPS_64)))
#define STEPS_4096 TWO(TWO(TWO(STEPS_512)))

// Nothing calls this.
__attribute__((visibility("hidden"), noinline)) unsigned long long_and_never_called(unsigned long seed) {
    mixed_unit_sink = seed;
    STEPS_4096
    return mixed_unit_sink;
}
