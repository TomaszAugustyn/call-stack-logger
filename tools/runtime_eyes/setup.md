# Tracing a C++ program with call-stack-logger

Steps for building a traced binary of a CMake project, running it and finding
the trace files. The runtime-eyes skill points here, and the `tracing_setup`
tool of the runtime-eyes MCP server returns this text, so both say the same
thing. "The README" below is the library's README,
https://github.com/TomaszAugustyn/call-stack-logger#readme; after the first
configure it is also on disk, as `_deps/call-stack-logger-src/README.md` in
the build directory, or in the library's own directory when the library came
from a copy on disk.

## The whole job, in order

Start at the first step that is not done yet. A project that is traced
already starts at step 4, a trace file that exists already at step 6.

1. If the user has a build of the program, reproduce the problem with it
   once. Note the command, its exit status and what it prints, on standard
   output and on standard error. A trace grows fast, so make a large input
   smaller, as far as it still shows the problem; a trace of 50 MB is read in
   two seconds and needs no such work. Keep the smaller copy outside the
   project. When the problem shows for one item of several, keep items that
   work around the one that fails: the readers compare it with them. Look
   into that build's `CMakeCache.txt` for how the user built: the project's
   own options (entries whose names do not start with `CMAKE_`), the
   compiler, `CMAKE_CXX_FLAGS`, a toolchain file. The cache holds defaults
   too and does not mark what the user set, so pass the project's own options
   as they stand there; what CTest adds (`BUILD_TESTING`, `DART_...`,
   `MEMORYCHECK_...`) and entries that are paths can stay out. Give the trace
   build the same, except the build type, which step 4 chooses. Note the user's build type all the same: a `Release`
   build has the program's asserts off. The traced run of step 5 must end the
   same way; if it does not, see "When the traced run ends differently".
2. Ask the user ("Ask the user first"), and say in the same message what a
   trace holds and where it goes ("Privacy"). Without a yes, stop here. A yes
   that the request already holds counts: do not ask again, and put the points
   of both sections into your answer.
3. If the project is a git repository, run
   `git --no-optional-locks status --short --ignored` in it and keep what it
   prints: step 8 compares with it. The option keeps git from rewriting its
   index file in the project, which a plain `git status` does. Then decide how
   the project gets traced ("Trace the project"): without editing it, or with
   a block in its CMake file.
4. Configure and build in a build directory of its own, with `Debug`,
   `LOG_ELAPSED=ON` and `LOG_EXCEPTIONS=ON` ("Configure and build").
5. Run the program the way that shows the problem, with the trace written
   into that build directory ("Where the trace appears"). Run it directly, not
   through a pipe: after `program | tail` the shell reports the exit status
   of `tail`. Sending its output into files is fine. Note its exit status and
   keep what it prints: the trace holds neither, and the crash tail says how
   to read the status.
6. Read the trace: the crash tail when the program ended unexpectedly, the
   digest for the flow of a run. The runtime-eyes skill has the commands, how
   to read their output and three ways to find the place in its sections 3 to
   5; with the MCP server the two are the tools `trace_crash_tail` and
   `trace_digest`. If no trace appeared, or it has no call lines, see "No
   trace, or an empty one". If the trace takes too long to make or to read,
   see "When the trace is too large".
7. Only if the user asked for a fix: change the code, build and run again,
   and read the new trace to confirm. To test a cause without a fix, change
   a copy of the project outside it and build that.
8. When the question is answered, remove what you added and check that
   nothing is left ("Removing the instrumentation afterwards"). Tell the user
   what you added and what you removed.

Apart from the finding itself, your answer to the user holds:

- what you added and what you removed;
- the license, that the traced build was a diagnostic build, and the privacy
  notice, when the request already held the yes and you asked nothing
  (step 2);
- which copy of the library you used, when it was not the pinned release;
- that the traced run ended another way than the user's, when it did;
- "frames active when the process ended" where you might write "crash",
  unless the exit status or the user confirms a crash;
- that a position such as "the fourth entry" comes from a count of calls.

## Ask the user first

Tracing builds the user's program with a library they did not choose. Ask
before you configure anything, and say why it matters:

- **License.** call-stack-logger is licensed under the GNU AGPLv3, with a
  commercial license as the alternative (`LICENSE_COMMERCIAL` in its
  repository). Some companies' rules forbid AGPL code in their builds, even in
  a build that is never shipped. The library's own dependencies are permissive
  and listed in its `THIRD_PARTY.md`.
- **A traced build is a diagnostic build.** Every traced call writes a line:
  2 to 8 microseconds per call and about 100 to 350 bytes per line, more with
  long file paths, deep nesting and standard-library types in the parameter
  lists (the README's cost section has the measured numbers). The
  instrumented target must not stay in a product build by accident.

Afterwards, tell the user exactly what you added and how it was removed (the
last section). If the user's request already says yes to adding the library,
do not ask again; say the two points in your answer instead.

## Trace the project

Nothing has to be installed on the machine: CMake downloads the library and
its one dependency at configure time. There are two ways to bring the library
into the build. Take the first unless the project is so large that tracing all
of it is too much.

### Without editing the project

No file of the project changes, so nothing in it has to be undone afterwards.
Write this file outside the project, next to the build directory you will use
in the next section, as `trace-inject.cmake`:

```cmake
include(FetchContent)
FetchContent_Declare(call-stack-logger
    GIT_REPOSITORY https://github.com/TomaszAugustyn/call-stack-logger.git
    GIT_TAG v1.1)
FetchContent_MakeAvailable(call-stack-logger)
link_libraries($<BUILD_INTERFACE:callstacklogger::instrumented>)
```

The configure line of the next section names the file in the variable
`CMAKE_PROJECT_<name>_INCLUDE`. `<name>` is the first argument of the
`project()` call in the project's top `CMakeLists.txt`, spelled as it is
there. CMake reads the file as the last step of that call, before the project
creates its targets, and `link_libraries` then applies to every target the
project creates: its programs, its own libraries, and also its tests and any
third-party code it builds. That is why the program's code is traced even
when it lies in a library target. `$<BUILD_INTERFACE:...>` keeps the tracing
target out of the project's install rules.

### With a block in the project's CMake file

For a project where only some targets should be traced. Add this block to the
project's top `CMakeLists.txt`, after its last `add_subdirectory()`, so that
every target exists by then. `MY_APP_TRACE` stands for an option name of your
choice, and `my_app` and `my_lib` for the targets:

```cmake
option(MY_APP_TRACE "Trace every function call with call-stack-logger (diagnostic builds only)" OFF)
if(MY_APP_TRACE)
    cmake_policy(SET CMP0079 NEW)
    include(FetchContent)
    FetchContent_Declare(call-stack-logger
        GIT_REPOSITORY https://github.com/TomaszAugustyn/call-stack-logger.git
        GIT_TAG v1.1)
    FetchContent_MakeAvailable(call-stack-logger)
    target_link_libraries(my_app PRIVATE $<BUILD_INTERFACE:callstacklogger::instrumented>)
    target_link_libraries(my_lib PRIVATE $<BUILD_INTERFACE:callstacklogger::instrumented>)
endif()
```

Write one `target_link_libraries` line for every target whose code you want
to see: the program, and each of the project's own library targets that holds
code of interest. Use the names the project gives to `add_executable()` and
`add_library()`; a target's name can differ from the name of the file it
builds. Only code compiled with the instrumented target is traced. A program
whose code lies in a library target gives a trace of `main` and one or two
calls when only the program's target is linked.

The option is off by default, so the project's normal builds stay as they are
and only a build configured with `-DMY_APP_TRACE=ON` is traced. The lines
inside the `if` are what the library's README documents: the FetchContent
block and the target `callstacklogger::instrumented`, which is the one that
traces. `$<BUILD_INTERFACE:...>` keeps that target out of the project's
install rules. Without it, a project that exports its targets stops at
configure time with `install(EXPORT ...) includes target ... which requires
target "callstacklogger_instrumented" that is not in any export set`. The
`cmake_policy` line lets the block link targets that were created in the
project's subdirectories. Without it, a project that asks for a CMake older
than 3.13 stops with `Attempt to add link library ... which is not built in
this directory`.

Before you edit the file, save a copy with its times outside the project
(`cp -p CMakeLists.txt <somewhere>/CMakeLists.txt.before`). The last section
uses it.

## Configure and build

Without editing the project, with the file and the build directory in a
directory outside the project (`<work>` below):

```bash
cmake -S <project> -B <work>/build-trace -DCMAKE_PROJECT_<name>_INCLUDE=<work>/trace-inject.cmake -DCMAKE_BUILD_TYPE=Debug -DLOG_ELAPSED=ON -DLOG_EXCEPTIONS=ON
cmake --build <work>/build-trace --parallel $(nproc)
```

Give the file's complete path. If the configure step ends with `CMake
Warning: Manually-specified variables were not used by the project` and the
list names `CMAKE_PROJECT_<name>_INCLUDE`, the file was not read: `<name>` is
not spelled as in `project()`. The step exits with status 0 all the same.

With the block, in the project's root folder, where its top `CMakeLists.txt`
is:

```bash
cmake -B build-trace -DMY_APP_TRACE=ON -DCMAKE_BUILD_TYPE=Debug -DLOG_ELAPSED=ON -DLOG_EXCEPTIONS=ON
cmake --build build-trace --parallel $(nproc)
```

Either way the build directory is one of its own, so that the project's
normal build stays as it is. `--parallel` needs its number: without one,
`make` starts every compile step at once. Add the options the user's own build was
configured with (step 1). In a project with many targets,
`--target <target>` builds only what the program needs. `<target>` is the
name the project gives to `add_executable()`, which can differ from the name
of the program's file.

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
  correctly (the README's tip on `RelWithDebInfo` explains it). Where the
  optimizer merged identical calls into one, a call site can also name
  another line of the same function than the `Debug` build would.
- Configure downloads two things: the library, and the pinned libbacktrace
  commit the library is built with. Each can come from a directory on disk
  instead. For the library (a checkout that is already there, a vendored
  copy, a machine without network) pass
  `-DFETCHCONTENT_SOURCE_DIR_CALL-STACK-LOGGER=<directory>`; the part after
  `FETCHCONTENT_SOURCE_DIR_` is the name given to `FetchContent_Declare`, in
  capitals. `trace-inject.cmake` stays as it is; its `GIT_TAG` is then not
  used. For libbacktrace unpack the pinned commit and pass
  `-DFETCHCONTENT_SOURCE_DIR_CSLG_LIBBACKTRACE=<directory>` (the README's
  "Requirements" section gives the commit and the archive). A copy on disk is
  not the pinned release: say in your answer which one you used.
- The library needs a C compiler too: its configure step switches C on,
  also in a project that is C++ only.
- A project written in C alone stops at the link step with `undefined
  reference to` C++ names such as `operator new`: the library is C++, and a C
  program is linked without the C++ runtime. Add
  `-DCMAKE_C_STANDARD_LIBRARIES=-lstdc++` to the configure line.
- A binary stripped of its symbol table traces nothing, unless
  `cslg_keep_debug_info(my_app)` in the CMake file wrote its `my_app.debug`
  file next to the binary (README: "Shipping a stripped binary").

## Where the trace appears

Running the program writes `trace.out` in the working directory. Every worker
thread writes its own file, `trace.out_tid_<thread id>`. Every run appends to
these files, after a header line with the run's time, so one file can hold
many runs; the tools read the most recent run.

To choose the file, set `CSLG_OUTPUT_FILE` to a complete path. Run the traced
program in the directory where the user runs theirs, so that relative file
names in its arguments still fit, and write the trace into the trace build
directory. The program usually lies there under the same path as in the
user's own build:

```bash
CSLG_OUTPUT_FILE=<work>/build-trace/trace.out <work>/build-trace/<program> <arguments>
```

With the block, the build directory is `build-trace` in the project's root
folder: `CSLG_OUTPUT_FILE="$PWD/build-trace/trace.out" ./build-trace/my_app`.

The directory must exist. If the file cannot be opened, the program prints
`[call-stack-logger] WARNING: Could not open <path> for writing` and runs
without tracing.

Then read the trace with the runtime-eyes tools, not by opening the whole
file: the crash tail when the program ended unexpectedly, the digest for the
flow of a run. A trace grows by about 100 to 350 bytes per traced call and
easily reaches millions of lines. A parser that read 600 bytes of input wrote
a trace of 49 MB, and one of 1.5 GB for 18 KB of input, which took 30 seconds
where the untraced run took 3 milliseconds. So trace the smallest input that
still shows the problem.

## When the trace is too large

The tools load a whole trace into memory. The two readers need about four and
a half times the file's size and 20 to 45 seconds for 1000 MB; the exporter
needs more of both. Above 200 MB each tool says so before it starts. First
make the input smaller (step 1). If the trace is still too large, look at
what fills it: run the digest with `--frequent 15 --depth 1`, or
`trace_digest` with `frequent` set to 15. The list stands at the end of the
output and names the functions with the most calls and each one's share of
the run. A few small helpers often
make half of a trace: in a parser, the functions that read one character.

With GCC such functions can be left out of the tracing, without an edit.
Name them in one more option on the configure line, and build again:

```bash
-DCMAKE_CXX_FLAGS=-finstrument-functions-exclude-function-list=Stream::ReadAheadTo,StreamCharSource,Stream::CharAt,CharBitSet
```

On the trace of a parser these four entries left 11,765 of 26,067 lines, and
the traced run took half the time. What to know:

- Each entry is a part of a function's name, and commas separate the
  entries. A function is left out when its name contains one of them. The
  name is the one the trace prints, with namespace, class and template
  arguments, but without the parameter list: `StreamCharSource` takes every
  member of that class and every template that has the class as an argument,
  and leaves a function that only takes one as a parameter. Choose parts
  without commas and spaces.
- `-finstrument-functions-exclude-file-list=stream.cpp,regex_yaml` leaves out
  every function defined in a file whose path contains one of the parts,
  headers included.
- Both options add to what the library leaves out itself. `-DCMAKE_CXX_FLAGS=`
  replaces compiler flags the user set through the environment; if you need
  a second flag, put both into the one value, in quotes.
- A function that is left out has no line in the trace. The calls it made
  stand under its caller, with a call site that lies inside the missing
  function. Keep the functions you are asking about, and say in your answer
  what you left out.
- Clang does not know these two options and stops the build with `unknown
  argument`. With Clang, only a smaller input makes a smaller trace.

## When the traced run ends differently

A `Debug` build has the program's asserts switched on. The user's own build
is often a release build, where they are off. If the traced run stops at an
assert that the user's run did not hit (exit status 134 and a line with
`Assertion ... failed` on standard error), that assert is often the first
place where the program notices the problem. Read the run with the crash
tail, and keep the assert's text: it is not in the trace.

When the assert already explains the user's symptom, this run is enough. To
follow the user's flow past the assert, trace a `RelWithDebInfo` build
instead. It has the asserts off, as a release build has. Or keep `Debug`, for
the exact call sites, and add `-DCMAKE_CXX_FLAGS=-DNDEBUG` to the configure
line; that replaces compiler flags the user set through the environment.
Either way, run the configure line again on the same build directory with
the changed option, and build again. Write the new run to a trace file of
its own (another name in `CSLG_OUTPUT_FILE`) if you want to read the first
run again: runs are appended to one file, and the tools read only the last
one.

If the traced run still ends another way than the user's, say so in your
answer.

## No trace, or an empty one

- **No file, and the program printed `[call-stack-logger] WARNING: Could not
  open <path> for writing`:** the directory named in `CSLG_OUTPUT_FILE` does
  not exist or cannot be written.
- **No file and no warning:** the program that ran is not a traced one. Check
  that you ran the binary from the trace build directory, that the variable
  naming `trace-inject.cmake` has the project's name in it as `project()`
  spells it, or that the option guarding the block was on when you configured
  (`-DMY_APP_TRACE=ON`), that the build was not configured with
  `-DDISABLE_INSTRUMENTATION=ON`, and that the target links
  `callstacklogger::instrumented` (`callstacklogger::callstacklogger` alone
  gives the on-demand API and traces no calls). A relative
  `CSLG_OUTPUT_FILE`, like the default `trace.out`, is created in the
  directory the program was started in.
- **A file with a run header and no call lines:** the binary has no symbol
  table and no debug information (it was stripped). The program says so in a
  `[call-stack-logger] WARNING` when it starts, and the tools say it too.
- **The tools report an older run than the one you just made:** their first
  line gives the time of the run they read. Your run wrote to another file;
  look in the directory the program was started in.
- **Calls are missing from the tree:** only code compiled with the
  instrumented target is traced. The functions of other targets and
  libraries, and the standard library's own functions, do not appear. When
  the program's own code is missing, and the trace is `main` and a call or
  two (the tools ask about it), the target that holds the code was not
  linked: trace the project without editing it, or add a
  `target_link_libraries` line for that target to the block. With
  `LOG_EXCEPTIONS`, the throw and catch lines appear for code that is not
  traced as well, because exceptions are recorded for the whole process. Such
  a line can be the lead even in a nearly empty trace.

## Privacy

A trace holds function names, source file paths, line numbers and the
messages of thrown exceptions. Whatever an AI agent reads from it goes to its
model provider. Say so to the user before you read the first trace of their
code: the question of step 2 is the place for it, and it is a notice, not a
second question. When the request already held the yes and you ask nothing,
put the notice into your answer. Keep traces out of version control.

## Removing the instrumentation afterwards

Without an edit there is little to remove: delete the build directory and
`trace-inject.cmake`, both outside the project, the trace files if they went
elsewhere (`trace.out`, `trace.out_tid_*`) and any exported
`*.perfetto.json`. Delete the notes you kept as well (the program's output,
logs), once your answer holds what you need from them, and the directory you
made for all of it. `git --no-optional-locks status --short --ignored` in
the project shows what is left, also what an ignore rule such as `build*/`
hides. It should print what it printed before you started (step 3). One
thing lies outside all of this: when the user's compiler is a `ccache`
wrapper (see `CMAKE_CXX_COMPILER` in their cache), the trace build adds its
compile steps to the user's compiler cache. `CCACHE_DISABLE=1` in front of
the build line keeps them out.

With the block: delete the block you added (the FetchContent lines and the
`target_link_libraries` lines), or switch off the option that guards it
(`MY_APP_TRACE`); the library is then neither downloaded nor built. Delete
the trace build directory (`build-trace`), the trace files and any exported
`*.perfetto.json`, and check with
`git --no-optional-locks status --short --ignored`. The build
file you edited has its old content again but a new modification time, so
the user's own build directory would run CMake once more on its next build.
Put the old time back with the copy you saved,
`touch -r <somewhere>/CMakeLists.txt.before CMakeLists.txt`, and delete the
copy.

A project that keeps the block can configure with
`-DDISABLE_INSTRUMENTATION=ON` instead: `callstacklogger::instrumented` then
contributes nothing to the program, which is the same binary as one that never
linked the library (the README's "Disabling tracing in a build" section; the
library's test suite compares the two binaries). The library itself is still
downloaded and compiled in such a build.
