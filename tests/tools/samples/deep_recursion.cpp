// Sample for the trace tools: a recursion 300 levels deep whose innermost call
// throws; main catches the exception and makes one more call. The library
// draws the call tree for 256 levels: a deeper line has `|  ` 255 times, then
// its depth as a number and its glyph, `(depth 300) !_ descend(int, int)`. The
// frames the exception left are marked `!_` (GCC runs their exit hooks while
// the exception unwinds; with Clang they read `~_`).
#include <cstdio>
#include <cstdlib>
#include <stdexcept>

#define NOINLINE __attribute__((noinline))

NOINLINE void descend(int level, int bottom) {
    if (level == bottom) {
        throw std::runtime_error("bottom reached");
    }
    descend(level + 1, bottom);
}

NOINLINE void report(const char* what) {
    std::printf("caught: %s\n", what);
}

int main(int argc, char** argv) {
    const int levels = argc > 1 ? std::atoi(argv[1]) : 300;
    try {
        descend(1, levels);
    } catch (const std::exception& error) {
        report(error.what());
    }
    return 0;
}
