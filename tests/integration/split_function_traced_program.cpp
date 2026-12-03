/*
 * Copyright © 2020-2026 Tomasz Augustyn
 * All rights reserved.
 *
 * Project Name: Call Stack Logger
 * GitHub: https://github.com/TomaszAugustyn/call-stack-logger
 * Contact Email: t.augustyn@poczta.fm
 */

/*
 * Split-function driver — compiled WITH -finstrument-functions at -O2, once
 * against the default library and once against the LOG_EXCEPTIONS +
 * LOG_ELAPSED variant.
 *
 * split_prepare() returns at once when there is nothing to do and has a long
 * body otherwise. GCC splits such a function at -O2 (partial inlining): the
 * test at its start, with the enter hook, is copied into the caller, and the
 * body, with the exit hook, becomes a function of its own,
 * "split_prepare(SplitState&) [clone .part.0]". The two hooks of one frame
 * then pass different callers: the enter hook reads the return address of
 * split_process(), into which it was copied, the exit hook that of the
 * split-off part, an address inside split_process(). An exit rule that
 * insists on the caller finds no record for such a frame and leaves it on the
 * frame stack as if the function were still running. What is entered next
 * without a call of split_process()'s own — the lambda that std::for_each
 * runs, the constructor that std::make_unique calls — is then drawn under
 * split_prepare(), whose line stays without its duration.
 *
 * GCC splits only where it sees that the body cannot throw, hence the work
 * function in this file. Clang does not split; the driver is plain there.
 */

#include <algorithm>
#include <cstdio>
#include <memory>
#include <vector>

#define NOINLINE __attribute__((noinline))

volatile int split_sink = 0;

// Stands for work that is not traced. Defined here so that the compiler sees
// that it does not throw.
__attribute__((noinline, no_instrument_function)) void split_work(int value) {
    split_sink = split_sink + value;
}

struct SplitState {
    bool done = false;
    int count = 0;
    std::vector<int> items{ 1, 2 };
};

// clang-format off
void split_prepare(SplitState& state) {
    if (state.done) {
        return;
    }
    split_work(state.count + 0);  split_work(state.count + 1);  split_work(state.count + 2);
    split_work(state.count + 3);  split_work(state.count + 4);  split_work(state.count + 5);
    split_work(state.count + 6);  split_work(state.count + 7);  split_work(state.count + 8);
    split_work(state.count + 9);  split_work(state.count + 10); split_work(state.count + 11);
    split_work(state.count + 12); split_work(state.count + 13); split_work(state.count + 14);
    split_work(state.count + 15); split_work(state.count + 16); split_work(state.count + 17);
    split_work(state.count + 18); split_work(state.count + 19); split_work(state.count + 20);
    split_work(state.count + 21); split_work(state.count + 22); split_work(state.count + 23);
    split_work(state.count + 24); split_work(state.count + 25); split_work(state.count + 26);
    split_work(state.count + 27); split_work(state.count + 28); split_work(state.count + 29);
    split_work(state.count + 30); split_work(state.count + 31); split_work(state.count + 32);
    split_work(state.count + 33); split_work(state.count + 34); split_work(state.count + 35);
    split_work(state.count + 36); split_work(state.count + 37); split_work(state.count + 38);
    split_work(state.count + 39);
    state.count += 1;
}
// clang-format on

NOINLINE void split_visit(int item) {
    split_sink = split_sink + item;
}

struct SplitReport {
    NOINLINE explicit SplitReport(int count_) : count(count_) { split_visit(count_); }
    int count;
};

NOINLINE void split_process(SplitState& state) {
    split_prepare(state);
    std::for_each(state.items.begin(), state.items.end(), [](int item) { split_visit(item); });
    auto report = std::make_unique<SplitReport>(state.count);
    split_sink = split_sink + report->count;
}

NOINLINE void split_marker() {
    std::puts("split_marker");
}

int main() {
    SplitState state;
    // The long body runs: the exit hook is the one in the split-off part.
    split_process(state);
    split_marker();
    // The early return: both hooks are in the copy inside split_process().
    state.done = true;
    split_process(state);
    split_marker();
    return 0;
}
