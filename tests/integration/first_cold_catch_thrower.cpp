/*
 * Copyright © 2020-2026 Tomasz Augustyn
 * All rights reserved.
 *
 * Project Name: Call Stack Logger
 * GitHub: https://github.com/TomaszAugustyn/call-stack-logger
 * Contact Email: t.augustyn@poczta.fm
 */

/*
 * The function that throws for first_cold_catch_traced_program.cpp. It is in
 * a file of its own so that its unlikely code, the throw, belongs to another
 * compilation unit than the handler that catches it.
 */

void cold_catch_thrower(int value) {
    if (value >= 0) {
        throw value;
    }
}
