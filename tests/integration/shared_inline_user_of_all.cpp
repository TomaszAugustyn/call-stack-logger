/*
 * Copyright © 2020-2026 Tomasz Augustyn
 * All rights reserved.
 *
 * Project Name: Call Stack Logger
 * GitHub: https://github.com/TomaszAugustyn/call-stack-logger
 * Contact Email: t.augustyn@poczta.fm
 */

// Uses all three shared functions: this file's compilation unit lists them as
// one address range (see shared_inline_traced_program.cpp).
#include "shared_inline_functions.h"

int shared_user_of_all(int value) {
    int sum = shared_first(value);
    sum += shared_second(sum);
    sum += shared_third(sum);
    return sum;
}
