// Sample for the trace tools: a deep call chain that dereferences a null
// pointer for one input. `./null_deref 3` runs through; `./null_deref 7`
// crashes with SIGSEGV inside label_length(), five calls deep. The frames
// that were active at that moment keep `[  pending ]` in the trace.
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <sys/prctl.h>

#define NOINLINE __attribute__((noinline))

struct Record {
    int id;
    const char* label;
};

NOINLINE const Record* find_record(const Record* records, int count, int id) {
    for (int i = 0; i < count; ++i) {
        if (records[i].id == id) {
            return &records[i];
        }
    }
    return nullptr; // id 7 is not in the table
}

NOINLINE int label_length(const Record* record) {
    return static_cast<int>(std::strlen(record->label)); // crashes when record is null
}

NOINLINE int score(const Record* records, int count, int id) {
    return label_length(find_record(records, count, id)) * 10;
}

NOINLINE int process_request(const Record* records, int count, int id) {
    const int result = score(records, count, id);
    std::printf("request %d -> %d\n", id, result);
    return result;
}

NOINLINE int run_batch(const Record* records, int count, int requested) {
    const int ids[] = {1, 2, 3, requested};
    int total = 0;
    for (int id : ids) {
        total += process_request(records, count, id);
    }
    return total;
}

int main(int argc, char** argv) {
    prctl(PR_SET_DUMPABLE, 0); // a demo crash should not leave a core dump behind
    const int requested = argc > 1 ? std::atoi(argv[1]) : 3;
    const Record records[] = {{1, "alpha"}, {2, "beta"}, {3, "gamma"}, {5, "epsilon"}};
    const int total = run_batch(records, 4, requested);
    std::printf("total %d\n", total);
    return 0;
}
