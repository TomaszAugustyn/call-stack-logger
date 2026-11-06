# Tracing a C++ program with call-stack-logger

Steps for adding call-stack-logger to a CMake project, building a traced
binary, running it and finding the trace files. The runtime-eyes skill points
here, and the `tracing_setup` tool of the runtime-eyes MCP server returns this
text, so both say the same thing.

## Ask the user before changing any build file

Say why it matters:

- **License.** call-stack-logger is licensed under the GNU AGPLv3, with a
  commercial license as the alternative (`LICENSE_COMMERCIAL` in its
  repository). Some companies' rules forbid AGPL code in their builds, even in
  a build that is never shipped. The library's own dependencies are permissive
  and listed in its `THIRD_PARTY.md`.
- **A traced build is a diagnostic build.** Every traced call writes a line:
  2 to 7 microseconds per call and about 100 to 200 bytes per line, depending
  on the options and the length of the file paths (the README's cost section
  has the measured numbers). The instrumented target must not stay in a
  product build by accident.

After the change, tell the user exactly which files you changed and how to
undo it (the last section).

## Add the library to the CMake project

The library's README documents this FetchContent block and the target
`callstacklogger::instrumented`; nothing has to be installed on the machine
(CMake downloads the library and its one dependency at configure time):

```cmake
include(FetchContent)
FetchContent_Declare(
    call-stack-logger
    GIT_REPOSITORY https://github.com/TomaszAugustyn/call-stack-logger.git
    GIT_TAG        v1.1  # or pin to a specific tag/commit
)
FetchContent_MakeAvailable(call-stack-logger)

target_link_libraries(my_app PRIVATE callstacklogger::instrumented)
```

Link the target only in debug or diagnostic builds. The simplest way is an
option that is off by default:

```cmake
option(MY_APP_TRACE "Trace every function call with call-stack-logger (diagnostic builds only)" OFF)
if(MY_APP_TRACE)
    include(FetchContent)
    FetchContent_Declare(call-stack-logger
        GIT_REPOSITORY https://github.com/TomaszAugustyn/call-stack-logger.git
        GIT_TAG v1.1)
    FetchContent_MakeAvailable(call-stack-logger)
    target_link_libraries(my_app PRIVATE callstacklogger::instrumented)
endif()
```

A generator expression does the same for one configuration of a single-config
build: `target_link_libraries(my_app PRIVATE $<$<CONFIG:Debug>:callstacklogger::instrumented>)`.

## Configure and build

```bash
cmake -B build-trace -DMY_APP_TRACE=ON -DCMAKE_BUILD_TYPE=RelWithDebInfo -DLOG_ELAPSED=ON -DLOG_EXCEPTIONS=ON
cmake --build build-trace
```

- `LOG_ELAPSED=ON` writes every call's duration and leaves `[  pending ]` on
  the calls that had not returned when the program ended. The crash report
  (`crash-tail`) needs this column.
- `LOG_EXCEPTIONS=ON` adds a line for every throw, rethrow, catch and
  terminate, and marks the frames an exception left. GCC gives the most
  complete exception information; the README's "Compiler-specific
  instrumentation" section explains what differs with Clang.
- A build type with debug information (`RelWithDebInfo` or `Debug`) gives
  complete call sites, `(called from: file:line)`. Without it many lines end
  in `:???`.
- Configure needs network access for the pinned libbacktrace download. Without
  network, unpack that commit and pass
  `-DFETCHCONTENT_SOURCE_DIR_CSLG_LIBBACKTRACE=<directory>` (the README's
  "Requirements" section gives the commit and the archive).
- A binary stripped of its symbol table traces nothing, unless
  `cslg_keep_debug_info(my_app)` in the CMake file wrote its `my_app.debug`
  file next to the binary (README: "Shipping a stripped binary").

## Where the trace appears

Running the program writes `trace.out` in the working directory. Every worker
thread writes its own file, `trace.out_tid_<thread id>`. Every run appends to
these files, after a header line with the run's time, so one file can hold
many runs; the tools read the most recent run by default.

To choose the file, set `CSLG_OUTPUT_FILE`:

```bash
CSLG_OUTPUT_FILE=/tmp/my_app/trace.out ./build-trace/my_app
```

Then read the trace with the runtime-eyes tools (`crash-tail`, `digest`,
`perfetto`), not by opening the whole file: a trace grows by about 100 to 200
bytes per traced call and easily reaches millions of lines.

## Privacy

A trace holds function names, source file paths, line numbers and the
messages of thrown exceptions. Whatever an AI agent reads from it goes to its
model provider. Say so to the user before reading a trace from a code base
that must not leave the company, and keep traces out of version control.

## Removing the instrumentation afterwards

Either remove the target link again (switch `MY_APP_TRACE` off, or delete the
`target_link_libraries` line and the FetchContent block), or configure with
`-DDISABLE_INSTRUMENTATION=ON`: with that option `callstacklogger::instrumented`
contributes nothing to the build, and the program is the same binary as one
that never linked the library (the README's "Disabling tracing in a build"
section; the library's test suite compares the two binaries). Delete the
trace files as well; they are not needed once the question is answered.
