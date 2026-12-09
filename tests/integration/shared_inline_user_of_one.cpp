/*
 * Copyright © 2020-2026 Tomasz Augustyn
 * All rights reserved.
 *
 * Project Name: Call Stack Logger
 * GitHub: https://github.com/TomaszAugustyn/call-stack-logger
 * Contact Email: t.augustyn@poczta.fm
 */

// Uses the second of the three shared functions: this file's compilation unit
// lists a range that lies inside the range of shared_inline_user_of_all.cpp's
// unit (see shared_inline_traced_program.cpp).
#include "shared_inline_functions.h"

int shared_user_of_one(int value) {
    return shared_second(value);
}
