// Sample for the trace tools: a program that calls exit(1) from a nested
// function. exit() never returns, so the exit hooks of open_port(),
// start_service() and main never run and their lines keep `[  pending ]`,
// although nothing crashed and no exception was thrown.
#include <cstdio>
#include <cstdlib>

#define NOINLINE __attribute__((noinline))

struct Settings {
    int port;
    int workers;
};

NOINLINE Settings load_defaults() {
    return {80, 4};
}

NOINLINE bool port_is_free(int port) {
    return port > 1024; // ports below 1024 need privileges this demo does not have
}

NOINLINE void open_port(int port) {
    if (!port_is_free(port)) {
        std::fprintf(stderr, "cannot bind port %d\n", port);
        std::exit(1);
    }
    std::printf("listening on %d\n", port);
}

NOINLINE void start_service(const Settings& settings) {
    open_port(settings.port);
    std::printf("%d workers\n", settings.workers);
}

int main() {
    start_service(load_defaults());
    return 0;
}
