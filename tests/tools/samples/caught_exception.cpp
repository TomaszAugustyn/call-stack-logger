// Sample for the trace tools: an exception caught a few frames up.
// convert_item() throws for the second of three items; process_all() catches
// it two frames up and goes on with the next item. The trace shows the throw,
// the catch and the frames the exception left marked `!_`; the program ends
// normally, so no frame stays `[  pending ]`.
#include <cstdio>
#include <stdexcept>
#include <string>
#include <vector>

#define NOINLINE __attribute__((noinline))

NOINLINE int convert_item(const std::string& item) {
    for (char c : item) {
        if (c < '0' || c > '9') {
            throw std::invalid_argument("\"" + item + "\" is not a number");
        }
    }
    return std::stoi(item);
}

NOINLINE int process_item(const std::string& item) {
    const int value = convert_item(item);
    return value * 2;
}

NOINLINE int process_all(const std::vector<std::string>& items) {
    int sum = 0;
    for (const std::string& item : items) {
        try {
            sum += process_item(item);
        } catch (const std::invalid_argument& error) {
            std::printf("skipped: %s\n", error.what());
        }
    }
    return sum;
}

NOINLINE void report(int sum) {
    std::printf("sum %d\n", sum);
}

int main() {
    const std::vector<std::string> items = {"12", "x7", "30"};
    report(process_all(items));
    return 0;
}
