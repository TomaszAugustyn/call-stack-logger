# Tracing a C++ program with call-stack-logger

Steps for adding call-stack-logger to a CMake project, building a traced
binary, running it and finding the trace files. The runtime-eyes skill points
here, and the `tracing_setup` tool of the runtime-eyes MCP server returns this
text, so both say the same thing. "The README" below is the library's README,
https://github.com/TomaszAugustyn/call-stack-logger#readme; after the first
configure it is also on disk, as `_deps/call-stack-logger-src/README.md` in
the build directory, or in the library's own directory when the library came
from a copy on disk.

## The whole job, in order

Start at the first step that is not done yet. A project that is traced
already starts at step 4, a trace file that exists already at step 6.

1. If the user has a build of the program, reproduce the problem with it
   once and note the command and its exit status. The traced run of step 5
   must end the same way; if it does not, say so.
2. Ask the user (next section), and say in the same message what a trace
   holds and where it goes ("Privacy"). Without a yes, stop here. A yes that
   the request already holds counts: do not ask again, and put the points of
   the next section into your answer.
3. Add the block to the CMake file ("Add the library to the CMake project").
4. Configure and build in a build directory of its own, with `Debug`,
   `LOG_ELAPSED=ON` and `LOG_EXCEPTIONS=ON` ("Configure and build").
5. Run the program the way that shows the problem, with the trace written
   into that build directory ("Where the trace appears"). Run it directly, not
   through a pipe, and note its exit status: the crash tail says how to read
   it.
6. Read the trace: the crash tail when the program ended unexpectedly, the
   digest for the flow of a run. The runtime-eyes skill has the commands and
   how to read their output in its sections 3 and 4; with the MCP server the
   two are the tools `trace_crash_tail` and `trace_digest`. If no trace
   appeared, or it has no call lines, see "No trace, or an empty one".
7. Only if the user asked for a fix: change the code, build and run again,
   and read the new trace to confirm.
8. When the question is answered, remove what you added and check that
   nothing is left ("Removing the instrumentation afterwards"). Tell the user
   which files you changed and what you removed.

## Ask the user before changing any build file

Say why it matters:

- **License.** call-stack-logger is licensed under the GNU AGPLv3, with a
  commercial license as the alternative (`LICENSE_COMMERCIAL` in its
  repository). Some companies' rules forbid AGPL code in their builds, even in
  a build that is never shipped. The library's own dependencies are permissive
  and listed in its `THIRD_PARTY.md`.
- **A traced build is a diagnostic build.** Every traced call writes a line:
  2 to 7 microseconds per call and about 100 to 300 bytes per line, more with
  long file paths and with standard-library types in the parameter lists (the
  README's cost section has the measured numbers). The instrumented target
  must not stay in a product build by accident.

After the change, tell the user exactly which files you changed and how to
undo it (the last section). If the user's request already says yes to adding
the library, do not ask again; say the two points in your answer instead.

## Add the library to the CMake project

Nothing has to be installed on the machine: CMake downloads the library and
its one dependency at configure time. Add this block to the project's
`CMakeLists.txt`, after the `add_executable()` of the target to trace. `my_app`
stands for that target's name and `MY_APP_TRACE` for an option name of your
choice:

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

The option is off by default, so the project's normal builds stay as they are
and only a build configured with `-DMY_APP_TRACE=ON` is traced. The lines
inside the `if` are what the library's README documents: the FetchContent
block and the target `callstacklogger::instrumented`, which is the one that
traces. A generator expression does the same for one configuration of a
single-config build:
`target_link_libraries(my_app PRIVATE $<$<CONFIG:Debug>:callstacklogger::instrumented>)`.

## Configure and build

```bash
cmake -B build-trace -DMY_APP_TRACE=ON -DCMAKE_BUILD_TYPE=Debug -DLOG_ELAPSED=ON -DLOG_EXCEPTIONS=ON
cmake --build build-trace
```

Run both commands in the project's root folder, where its top
`CMakeLists.txt` is. Use a build directory of its own, as here, so that the
project's normal build stays as it is.

- `LOG_ELAPSED=ON` writes every call's duration and leaves `[  pending ]` on
  the calls that had not returned when the program ended. The crash tail needs
  this column.
- `LOG_EXCEPTIONS=ON` adds a line for every throw, rethrow, catch and
  terminate, and marks the frames an exception left. GCC gives the most
  complete exception information; the README's "Compiler-specific
  instrumentation" section explains what differs with Clang.
- Use a build type with debug information; without it many lines end in
  `:???` instead of `(called from: file:line)`. `Debug` gives the exact call
  site of every call. `RelWithDebInfo` is faster and is the one to take when
  the problem shows only in an optimized build, but a function that the
  optimizer inlined is then reported with the call site of the function it
  was inlined into, one level up; the calls it makes itself are reported
  correctly (the README's tip on `RelWithDebInfo` explains it).
- Configure downloads two things: the library, and the pinned libbacktrace
  commit the library is built with. Each can come from a directory on disk
  instead. For the library (a checkout that is already there, a vendored
  copy, a machine without network) pass
  `-DFETCHCONTENT_SOURCE_DIR_CALL-STACK-LOGGER=<directory>`; the part after
  `FETCHCONTENT_SOURCE_DIR_` is the name given to `FetchContent_Declare`, in
  capitals. For libbacktrace unpack the pinned commit and pass
  `-DFETCHCONTENT_SOURCE_DIR_CSLG_LIBBACKTRACE=<directory>` (the README's
  "Requirements" section gives the commit and the archive). A copy on disk is
  not the pinned release: say in your answer which one you used.
- A binary stripped of its symbol table traces nothing, unless
  `cslg_keep_debug_info(my_app)` in the CMake file wrote its `my_app.debug`
  file next to the binary (README: "Shipping a stripped binary").

## Where the trace appears

Running the program writes `trace.out` in the working directory. Every worker
thread writes its own file, `trace.out_tid_<thread id>`. Every run appends to
these files, after a header line with the run's time, so one file can hold
many runs; the tools read the most recent run by default.

To choose the file, set `CSLG_OUTPUT_FILE`, for example to keep the trace out
of the source tree:

```bash
CSLG_OUTPUT_FILE="$PWD/build-trace/trace.out" ./build-trace/my_app
```

The directory must exist. If the file cannot be opened, the program prints
`[call-stack-logger] WARNING: Could not open <path> for writing` and runs
without tracing.

Then read the trace with the runtime-eyes tools, not by opening the whole
file: the crash tail when the program ended unexpectedly, the digest for the
flow of a run. A trace grows by about 100 to 300 bytes per traced call and
easily reaches millions of lines.

## No trace, or an empty one

- **No file, and the program printed `[call-stack-logger] WARNING: Could not
  open <path> for writing`:** the directory named in `CSLG_OUTPUT_FILE` does
  not exist or cannot be written.
- **No file and no warning:** the program that ran is not a traced one. Check
  that you ran the binary from the trace build directory, that the option
  guarding the block was on when you configured (`-DMY_APP_TRACE=ON`), that
  the build was not configured with `-DDISABLE_INSTRUMENTATION=ON`, and that
  the target links `callstacklogger::instrumented`
  (`callstacklogger::callstacklogger` alone gives the on-demand API and
  traces no calls). A relative `CSLG_OUTPUT_FILE`, like the default
  `trace.out`, is created in the directory the program was started in.
- **A file with a run header and no call lines:** the binary has no symbol
  table and no debug information (it was stripped). The program says so in a
  `[call-stack-logger] WARNING` when it starts, and the tools say it too.
- **The tools report an older run than the one you just made:** their first
  line gives the time of the run they read. Your run wrote to another file;
  look in the directory the program was started in.
- **Calls are missing from the tree:** only code compiled with the
  instrumented target is traced. The functions of other targets and
  libraries, and the standard library's own functions, do not appear.

## Privacy

A trace holds function names, source file paths, line numbers and the
messages of thrown exceptions. Whatever an AI agent reads from it goes to its
model provider. Say so to the user before you read the first trace of their
code: the question of step 2 is the place for it, and it is a notice, not a
second question. Keep traces out of version control.

## Removing the instrumentation afterwards

Delete the block you added (the FetchContent lines and the
`target_link_libraries` line), or switch off the option that guards it
(`MY_APP_TRACE`); the library is then neither downloaded nor built. Delete the
trace build directory (`build-trace`), the trace files (`trace.out`,
`trace.out_tid_*`) and any exported `*.perfetto.json`. `git status --short
--ignored` shows what is left, also what an ignore rule such as `build*/`
hides. The build file you edited has its old content again but a new
modification time, so the user's own build directory runs CMake once more on
its next build; tell the user.

A project that keeps the block can configure with
`-DDISABLE_INSTRUMENTATION=ON` instead: `callstacklogger::instrumented` then
contributes nothing to the program, which is the same binary as one that never
linked the library (the README's "Disabling tracing in a build" section; the
library's test suite compares the two binaries). The library itself is still
downloaded and compiled in such a build.
