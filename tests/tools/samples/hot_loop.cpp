// Sample for the trace tools: a loop with 10,000 repeated calls (two traced
// calls per iteration) and a checkpoint every 1,000 iterations. A number on
// the command line changes the iteration count: `./hot_loop 50000` writes a
// trace of about 100,000 lines.
#include <cstdio>
#include <cstdlib>

#define NOINLINE __attribute__((noinline))

NOINLINE int tiny_work(int i) {
    return (i * 7) % 13;
}

NOINLINE int step(int i) {
    return tiny_work(i) + 1;
}

NOINLINE void checkpoint(int done, long sum) {
    std::printf("checkpoint %d: %ld\n", done, sum);
}

NOINLINE long run_loop(int iterations) {
    long sum = 0;
    for (int i = 0; i < iterations; ++i) {
        sum += step(i);
        if (i % 1000 == 999) {
            checkpoint(i + 1, sum);
        }
    }
    return sum;
}

int main(int argc, char** argv) {
    const int iterations = argc > 1 ? std::atoi(argv[1]) : 10000;
    std::printf("sum %ld\n", run_loop(iterations));
    return 0;
}
