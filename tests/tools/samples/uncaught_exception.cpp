// Sample for the trace tools: an exception nobody catches. parse_entry()
// throws for the third line of a built-in configuration text. No handler
// exists, so the C++ runtime calls std::terminate and the trace ends with a
// `!! terminate` line below the throw.
#include <cstdio>
#include <stdexcept>
#include <string>
#include <sys/prctl.h>
#include <utility>
#include <vector>

#define NOINLINE __attribute__((noinline))

using Entry = std::pair<std::string, std::string>;

static const char* const CONFIG_LINES[] = {"name = demo", "threads = 2", "verbose"};

NOINLINE int count_lines() {
    return static_cast<int>(sizeof(CONFIG_LINES) / sizeof(CONFIG_LINES[0]));
}

NOINLINE Entry parse_entry(const char* line, int number) {
    const std::string text(line);
    const std::size_t equals = text.find('=');
    if (equals == std::string::npos) {
        throw std::runtime_error("line " + std::to_string(number) + ": missing '=' in \"" + text + "\"");
    }
    return {text.substr(0, equals), text.substr(equals + 1)};
}

NOINLINE std::vector<Entry> parse_section(const char* const* lines, int count) {
    std::vector<Entry> entries;
    for (int i = 0; i < count; ++i) {
        entries.push_back(parse_entry(lines[i], i + 1));
    }
    return entries;
}

NOINLINE std::size_t load_config() {
    return parse_section(CONFIG_LINES, count_lines()).size();
}

int main() {
    prctl(PR_SET_DUMPABLE, 0); // the abort() behind std::terminate should not leave a core dump
    std::printf("%zu entries\n", load_config());
    return 0;
}
