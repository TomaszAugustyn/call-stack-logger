// Sample for the trace tools: two worker threads. Each thread writes its own
// trace file, `<main file>_tid_<thread id>`; the main thread's file holds
// main, the thread starts and summarize(). Worker 2 also recovers from an
// exception in its fourth chunk.
#include <cstdio>
#include <stdexcept>
#include <thread>

#define NOINLINE __attribute__((noinline))

NOINLINE long accumulate_chunk(int chunk) {
    long sum = 0;
    for (int i = 0; i < 1000; ++i) {
        sum += (chunk * 1000L + i) % 7;
    }
    return sum;
}

NOINLINE void check_chunk(int worker, int chunk) {
    if (worker == 2 && chunk == 3) {
        throw std::runtime_error("worker 2: chunk 3 failed its checksum");
    }
}

NOINLINE long process_chunk(int worker, int chunk) {
    const long sum = accumulate_chunk(chunk);
    check_chunk(worker, chunk);
    return sum;
}

NOINLINE long worker_main(int worker) {
    long total = 0;
    for (int chunk = 0; chunk < 5; ++chunk) {
        try {
            total += process_chunk(worker, chunk);
        } catch (const std::runtime_error& error) {
            std::printf("%s\n", error.what());
        }
    }
    return total;
}

NOINLINE void summarize(long first, long second) {
    std::printf("totals %ld %ld\n", first, second);
}

int main() {
    long result[2] = {0, 0};
    std::thread first([&] { result[0] = worker_main(1); });
    std::thread second([&] { result[1] = worker_main(2); });
    first.join();
    second.join();
    summarize(result[0], result[1]);
    return 0;
}
