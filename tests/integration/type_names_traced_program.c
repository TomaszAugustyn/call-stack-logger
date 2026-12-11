/*
 * Copyright © 2020-2026 Tomasz Augustyn
 * All rights reserved.
 *
 * Project Name: Call Stack Logger
 * GitHub: https://github.com/TomaszAugustyn/call-stack-logger
 * Contact Email: t.augustyn@poczta.fm
 */

/*
 * Type-name driver — C, compiled WITH -finstrument-functions.
 *
 * Its functions have names that are also manglings of TYPES in the Itanium
 * C++ ABI: f (float), i (int), Ss (std::string), Pi (int*). The tracer
 * demangled every name it printed, and abi::__cxa_demangle reads such a name
 * as the type: the trace said "float", "int", "std::string" and "int*" for
 * these functions. A name is demangled now only when the demangler reads it
 * as a name: a C++ name ("_Z...") or the old name of a file's global
 * constructors, which the last function has ("_GLOBAL__I_type_names", printed
 * "global constructors keyed to type_names" as before).
 */

#include <stdio.h>

__attribute__((noinline)) void f(void) {
    puts("f");
}

__attribute__((noinline)) void i(void) {
    f();
}

__attribute__((noinline)) void Ss(void) {
    i();
}

__attribute__((noinline)) void Pi(void) {
    Ss();
}

__attribute__((noinline)) void _GLOBAL__I_type_names(void) {
    puts("_GLOBAL__I_type_names");
}

int main(void) {
    Pi();
    _GLOBAL__I_type_names();
    return 0;
}
