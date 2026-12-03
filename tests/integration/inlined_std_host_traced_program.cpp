/*
 * Copyright © 2020-2026 Tomasz Augustyn
 * All rights reserved.
 *
 * Project Name: Call Stack Logger
 * GitHub: https://github.com/TomaszAugustyn/call-stack-logger
 * Contact Email: t.augustyn@poczta.fm
 */

/*
 * Std-host driver — compiled WITH -finstrument-functions at -O2, once against
 * the default library and once against the LOG_EXCEPTIONS + LOG_ELAPSED
 * variant.
 *
 * Under Clang the functions of the standard library that are inlined into user
 * code run the hooks like any other function. The name filter drops their
 * lines, but each of them still has a record on the frame stack, and each is
 * the inline host of whatever is inlined into it. The rules that reconcile
 * the frame stack find a host's record by its name, so such a record needs
 * one although its frame is not logged. Without it the search went past the
 * std function's record and stopped at the next record with the same base
 * name further down: a user function called like the std function it wraps.
 * Everything above that record was then reclaimed, the std function's live
 * record included, and the exits that followed popped the records of the
 * frames below.
 *
 * Under GCC the standard library carries no hooks (it is excluded at compile
 * time), so every scenario here is plain there; the driver still has to give
 * the same tree.
 */

#include <cstdio>
#include <memory>
#include <queue>
#include <stdexcept>
#include <string>

#define NOINLINE __attribute__((noinline))
#define ALWAYS_INLINE inline __attribute__((always_inline))

// clang-format off

volatile int std_host_sink = 0;

// --- A. a user function with the name of the std function it calls ---
// StdHostQueue::empty() inlines std::queue::empty(), which inlines
// std::deque::empty(): three frames called "empty" in one physical frame, the
// two inner ones not logged. When std::deque::empty() is entered, its inline
// host is std::queue::empty(). Found by name only among the LOGGED records,
// the host was StdHostQueue::empty(), and the record of std::queue::empty()
// above it was reclaimed while it ran.

class StdHostQueue {
public:
    NOINLINE bool empty() const { return items_.empty(); }
    NOINLINE void push(int value) { items_.push(value); }

private:
    std::queue<int> items_;
};

NOINLINE void std_host_after_a() {
    std::puts("std_host_after_a");
}

NOINLINE void std_host_user_a(StdHostQueue& queue) {
    if (!queue.empty()) {
        std_host_sink = std_host_sink + 1;
    }
    std_host_after_a();
}

NOINLINE void std_host_marker_a() {
    std::puts("std_host_marker_a");
}

// --- B. a frame that is not logged is entered above a dead record ---
// std_host_field() is inlined into std_host_handle() and left by the exception
// that std_host_number() throws. Clang runs no exit hook on that path, so in
// the default build the record of std_host_field() is still there when
// std::make_unique() is entered, inlined into the same physical frame and not
// logged. The rule for a frame that shares its physical frame with the record
// on top has to run for that frame too: StdHostOrder's constructor, entered
// inside it, would otherwise be drawn under the dead std_host_field(), and a
// loop of such frames would grow the frame stack without bound.

NOINLINE int std_host_number(const std::string& text) {
    if (text.empty()) {
        throw std::invalid_argument("empty");
    }
    return static_cast<int>(text.size());
}

ALWAYS_INLINE int std_host_field(const std::string& text) {
    return std_host_number(text) + 1;
}

NOINLINE void std_host_audit(int value) {
    std_host_sink = std_host_sink + value;
}

struct StdHostOrder {
    NOINLINE explicit StdHostOrder(int value_) : value(value_) { std_host_audit(value_); }
    int value;
};

NOINLINE void std_host_handle(const std::string& text) {
    int value = 0;
    try {
        value = std_host_field(text);
    } catch (const std::exception&) {
        value = -1;
    }
    auto order = std::make_unique<StdHostOrder>(value);
    std_host_sink = std_host_sink + order->value;
}

NOINLINE void std_host_marker_b() {
    std::puts("std_host_marker_b");
}

// clang-format on

int main() {
    {
        StdHostQueue queue;
        queue.push(1);
        std_host_user_a(queue);
        std_host_marker_a();
    }
    std_host_handle(std::string());
    std_host_marker_b();
    return 0;
}
