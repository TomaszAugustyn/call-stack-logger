/*
 * Copyright © 2020-2026 Tomasz Augustyn
 * All rights reserved.
 *
 * Project Name: Call Stack Logger
 * GitHub: https://github.com/TomaszAugustyn/call-stack-logger
 * Contact Email: t.augustyn@poczta.fm
 */

/*
 * Part of the discarded-section driver, compiled WITHOUT debug information
 * (see discarded_section_traced_program.cpp): code that no compilation unit
 * describes.
 */

#include <cstdio>

__attribute__((noinline)) void run_callback(void (*callback)()) {
    callback();
    callback();
    // Keeps the second call from becoming a jump.
    std::puts("run_callback done");
}
