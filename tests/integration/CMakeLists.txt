#
# Copyright © 2020-2026 Tomasz Augustyn
# All rights reserved.
#
# Project Name: Call Stack Logger
# GitHub: https://github.com/TomaszAugustyn/call-stack-logger
# Contact Email: t.augustyn@poczta.fm

# Integration tests — compile a traced program and verify its output.
# Every target and ctest name carries a cslg_ prefix so nothing here can clash
# with a parent project's targets (the test tree is only added for top-level
# builds anyway, but the prefix keeps the names unambiguous in ctest output too).

# Traced programs link callstacklogger_instrumented (adds INSTRUMENT_FLAGS and
# transitively the callstacklogger library, include dir, and -rdynamic).
# Non-instrumented programs link plain callstacklogger — same library, no flags.
add_executable(cslg_traced_test_program traced_program.cpp)
target_compile_features(cslg_traced_test_program PRIVATE cxx_std_17)
target_link_libraries(cslg_traced_test_program PRIVATE callstacklogger_instrumented)
cslg_apply_sanitizers(cslg_traced_test_program)

# Non-instrumented version of the same program. Links plain callstacklogger so no
# INSTRUMENT_FLAGS are applied. Catches regressions in DISABLE_INSTRUMENTATION
# and split compilation.
add_executable(cslg_noninstrumented_test_program traced_program.cpp)
target_compile_features(cslg_noninstrumented_test_program PRIVATE cxx_std_17)
target_link_libraries(cslg_noninstrumented_test_program PRIVATE callstacklogger)
cslg_apply_sanitizers(cslg_noninstrumented_test_program)

# Threads is needed by the api programs (concurrent worker-thread captures)
# and by the threaded traced programs further down.
find_package(Threads REQUIRED)

# Exercises the public get_call_stack() API (on-demand stack capture), from
# the main thread and from two concurrently-capturing worker threads.
# Links plain callstacklogger — no per-call hooks needed.
add_executable(cslg_callstack_api_program callstack_api_program.cpp)
target_compile_features(cslg_callstack_api_program PRIVATE cxx_std_17)
target_link_libraries(cslg_callstack_api_program PRIVATE callstacklogger Threads::Threads)
# Keep every chain frame physically on the stack in optimized suite builds:
# backtrace() cannot see frames removed by sibling-call optimization, and the
# test asserts the exact ancestor chain. Complements the noinline attributes
# in the driver source (which only prevent inlining, not tail calls).
target_compile_options(cslg_callstack_api_program PRIVATE -fno-optimize-sibling-calls)
cslg_apply_sanitizers(cslg_callstack_api_program)

# Same source as cslg_callstack_api_program, but compiled WITH instrumentation and
# linked against callstacklogger_instrumented — proves the on-demand
# get_call_stack() API and the per-call hooks coexist in one process (the API
# takes s_resolver_mutex outside any hook while hooks fire around it).
add_executable(cslg_callstack_api_program_instrumented callstack_api_program.cpp)
target_compile_features(cslg_callstack_api_program_instrumented PRIVATE cxx_std_17)
target_link_libraries(cslg_callstack_api_program_instrumented PRIVATE callstacklogger_instrumented
    Threads::Threads)
cslg_apply_sanitizers(cslg_callstack_api_program_instrumented)

# Stripped-caller regression fixture: a shared library whose file-local function
# invokes a callback in instrumented user code. Post-build, strip --strip-all
# removes .symtab and all debug sections (.dynsym survives — it's needed at
# runtime), so the callback's caller address resolves to an object where
# dladdr() finds no symbol and the symbolizer finds no line info — the exact input that
# once made resolve_filename_and_line() loop forever (see StrippedCallerTest).
add_library(cslg_stripped_caller SHARED stripped_caller_lib.cpp)
target_compile_features(cslg_stripped_caller PRIVATE cxx_std_17)
add_custom_command(TARGET cslg_stripped_caller POST_BUILD
    COMMAND strip --strip-all $<TARGET_FILE:cslg_stripped_caller>
    COMMENT "Stripping symtab and debug info from cslg_stripped_caller")
# Deliberately NOT sanitized (no cslg_apply_sanitizers): the fixture simulates a
# foreign, stripped third-party library — real third-party .so files are not
# sanitizer-instrumented either, and the lib is a trivial passthrough with no
# allocations or synchronization for a sanitizer to check. Sanitizing a SHARED
# library also requires the shared sanitizer runtime (libtsan.so / libasan.so),
# which some distros ship as separate optional packages — keeping the fixture
# clean avoids that portability trap while making the simulation more faithful.

add_executable(cslg_stripped_caller_program stripped_caller_program.cpp)
target_compile_features(cslg_stripped_caller_program PRIVATE cxx_std_17)
target_link_libraries(cslg_stripped_caller_program PRIVATE callstacklogger_instrumented cslg_stripped_caller)
cslg_apply_sanitizers(cslg_stripped_caller_program)

# dlopen()-constructor deadlock fixture: an INSTRUMENTED plugin (INSTRUMENT_FLAGS
# plus -g; it links no cslg target — its hooks bind at load time to the host's
# exported __cyg_profile_func_* symbols) whose static initializer fires the enter
# hook on the dlopen() thread, i.e. with glibc's loader lock held. The driver
# dlopen()s/dlclose()s it in a loop while another thread resolves thousands of
# never-seen addresses. Before the fix the resolver called dladdr() (which takes
# the loader lock) with s_resolver_mutex held and the two threads deadlocked; the test
# runs the driver under `timeout` (see DlopenConstructorTest).
add_library(cslg_dlopen_ctor_plugin SHARED dlopen_ctor_plugin.cpp)
target_compile_features(cslg_dlopen_ctor_plugin PRIVATE cxx_std_17)
target_compile_options(cslg_dlopen_ctor_plugin PRIVATE ${INSTRUMENT_FLAGS} -g)

add_executable(cslg_dlopen_ctor_traced_program dlopen_ctor_traced_program.cpp)
target_compile_features(cslg_dlopen_ctor_traced_program PRIVATE cxx_std_17)
target_compile_definitions(cslg_dlopen_ctor_traced_program PRIVATE
    DLOPEN_CTOR_PLUGIN_PATH="$<TARGET_FILE:cslg_dlopen_ctor_plugin>")
target_link_libraries(cslg_dlopen_ctor_traced_program PRIVATE callstacklogger_instrumented Threads::Threads)
add_dependencies(cslg_dlopen_ctor_traced_program cslg_dlopen_ctor_plugin)
cslg_apply_sanitizers(cslg_dlopen_ctor_traced_program)
# dlopen()/chdir() regression fixture: an INSTRUMENTED plugin shared library
# (INSTRUMENT_FLAGS, plus -g for line info — it links no cslg target, so it
# inherits neither) whose hooks bind at load time to the host executable's
# exported __cyg_profile_func_* symbols (-rdynamic). The driver dlopen()s it
# by a RELATIVE path and chdir()s away before the first traced call into it,
# so the resolver must locate the object file via /proc/self/maps — dladdr's
# relative dli_fname no longer names it (see DlopenPluginTest). Like
# cslg_stripped_caller, deliberately NOT sanitized: a plain passthrough .so with
# no allocations or synchronization, kept free of the shared-runtime
# portability trap.
add_library(cslg_dlopen_plugin SHARED dlopen_plugin.cpp)
target_compile_features(cslg_dlopen_plugin PRIVATE cxx_std_17)
target_compile_options(cslg_dlopen_plugin PRIVATE ${INSTRUMENT_FLAGS} -g)

add_executable(cslg_dlopen_traced_program dlopen_traced_program.cpp)
target_compile_features(cslg_dlopen_traced_program PRIVATE cxx_std_17)
target_compile_definitions(cslg_dlopen_traced_program PRIVATE
    DLOPEN_PLUGIN_DIR="$<TARGET_FILE_DIR:cslg_dlopen_plugin>"
    DLOPEN_PLUGIN_FILE="$<TARGET_FILE_NAME:cslg_dlopen_plugin>")
target_link_libraries(cslg_dlopen_traced_program PRIVATE callstacklogger_instrumented)
# Loaded at runtime only, so no link dependency — make sure it is built anyway.
add_dependencies(cslg_dlopen_traced_program cslg_dlopen_plugin)
cslg_apply_sanitizers(cslg_dlopen_traced_program)

# Deep-recursion driver: recurses past the frame stack's initial capacity
# (INITIAL_FRAME_CAPACITY = 2048 in trace.cpp) so on-demand growth is exercised
# end-to-end (see OverflowDepthTest).
add_executable(cslg_overflow_depth_program overflow_depth_program.cpp)
target_compile_features(cslg_overflow_depth_program PRIVATE cxx_std_17)
target_link_libraries(cslg_overflow_depth_program PRIVATE callstacklogger_instrumented)
cslg_apply_sanitizers(cslg_overflow_depth_program)

# Same recursion, but with an unlogged frame at every level: an instrumented
# shared library, stripped after the build like cslg_stripped_caller, whose
# file-local helper has no symbol left for dladdr() or the symbolizer to name — its enter
# hook fires but the resolver drops the frame. Frames beyond the initial
# capacity are then a mix of logged and unlogged, and the depth accounting must
# stay exact regardless (see FilteredOverflowTest). Not sanitized, for the same
# reasons as cslg_stripped_caller.
add_library(cslg_filtered_overflow_lib SHARED filtered_overflow_lib.cpp)
target_compile_features(cslg_filtered_overflow_lib PRIVATE cxx_std_17)
target_compile_options(cslg_filtered_overflow_lib PRIVATE ${INSTRUMENT_FLAGS})
add_custom_command(TARGET cslg_filtered_overflow_lib POST_BUILD
    COMMAND strip --strip-all $<TARGET_FILE:cslg_filtered_overflow_lib>
    COMMENT "Stripping symtab and debug info from cslg_filtered_overflow_lib")

add_executable(cslg_filtered_overflow_program filtered_overflow_program.cpp)
target_compile_features(cslg_filtered_overflow_program PRIVATE cxx_std_17)
target_link_libraries(cslg_filtered_overflow_program PRIVATE callstacklogger_instrumented cslg_filtered_overflow_lib)
cslg_apply_sanitizers(cslg_filtered_overflow_program)

# Exception-unwind driver: throws through instrumented frames. GCC runs the exit
# hooks of the unwound frames, Clang runs none; the frame reconciliation reclaims
# their records either way, so the matching test asserts on both compilers (see
# ExceptionUnwindTest).
add_executable(cslg_exception_traced_program exception_traced_program.cpp)
target_compile_features(cslg_exception_traced_program PRIVATE cxx_std_17)
target_link_libraries(cslg_exception_traced_program PRIVATE callstacklogger_instrumented)
cslg_apply_sanitizers(cslg_exception_traced_program)

# longjmp driver: jumps over instrumented frames, whose exit hooks then never run
# on either compiler, and calls at the jumper's level afterwards; the frame
# reconciliation puts those calls at their true depth (see LongjmpTest).
add_executable(cslg_longjmp_traced_program longjmp_traced_program.cpp)
target_compile_features(cslg_longjmp_traced_program PRIVATE cxx_std_17)
target_link_libraries(cslg_longjmp_traced_program PRIVATE callstacklogger_instrumented)
cslg_apply_sanitizers(cslg_longjmp_traced_program)
# The same program without its debug information (the symbol table stays): its
# retry loop must be drawn right all the same (see LongjmpTest).
add_custom_command(TARGET cslg_longjmp_traced_program POST_BUILD
    COMMAND objcopy --strip-debug $<TARGET_FILE:cslg_longjmp_traced_program>
            $<TARGET_FILE:cslg_longjmp_traced_program>_without_debug_info
    COMMENT "Copying cslg_longjmp_traced_program without its debug information")

# Hand-called-hooks driver: a program that calls the two hooks itself, from one
# place, for frames of its own making. A second entry through that hook call
# is no sign of a frame that was left (see HandCalledHooksTest). With a copy
# without debug information, where the symbol table has to show it.
add_executable(cslg_hand_called_hooks_traced_program hand_called_hooks_traced_program.cpp)
target_compile_features(cslg_hand_called_hooks_traced_program PRIVATE cxx_std_17)
target_link_libraries(cslg_hand_called_hooks_traced_program PRIVATE callstacklogger_instrumented)
cslg_apply_sanitizers(cslg_hand_called_hooks_traced_program)
add_custom_command(TARGET cslg_hand_called_hooks_traced_program POST_BUILD
    COMMAND objcopy --strip-debug $<TARGET_FILE:cslg_hand_called_hooks_traced_program>
            $<TARGET_FILE:cslg_hand_called_hooks_traced_program>_without_debug_info
    COMMENT "Copying cslg_hand_called_hooks_traced_program without its debug information")

# Deep-unwind driver: recursions 1,000 levels deep, one left by an exception and
# one by longjmp. Beyond 256 levels a line carries its depth as a number, and
# the mark for a frame that was left has to land on that line's glyph (see
# DeepUnwindTest). Built a second time below against the LOG_EXCEPTIONS +
# LOG_ELAPSED variant, which writes the marks.
add_executable(cslg_deep_unwind_traced_program deep_unwind_traced_program.cpp)
target_compile_features(cslg_deep_unwind_traced_program PRIVATE cxx_std_17)
target_link_libraries(cslg_deep_unwind_traced_program PRIVATE callstacklogger_instrumented)
cslg_apply_sanitizers(cslg_deep_unwind_traced_program)

# Stray-exit driver: calls the exit hook by hand for a function that was never
# entered. An exit that finds no record of its frame must leave the other
# frames' records alone (see StrayExitTest).
add_executable(cslg_stray_exit_traced_program stray_exit_traced_program.cpp)
target_compile_features(cslg_stray_exit_traced_program PRIVATE cxx_std_17)
target_link_libraries(cslg_stray_exit_traced_program PRIVATE callstacklogger_instrumented)
cslg_apply_sanitizers(cslg_stray_exit_traced_program)

# Type-name driver: C functions whose names are also manglings of types (f,
# i, Ss, Pi), and one with the old name of global constructors; the trace must
# name the first four as they are and the last one as before (see
# TypeNamesTest).
add_executable(cslg_type_names_traced_program type_names_traced_program.c)
target_link_libraries(cslg_type_names_traced_program PRIVATE callstacklogger_instrumented)
cslg_apply_sanitizers(cslg_type_names_traced_program)

# Split-function driver: a function GCC splits at -O2 (partial inlining), whose
# two hooks then pass different callers. The exit hook must still find the
# frame's record (see SplitFunctionTest). At -O2 in every build type, since the
# split happens only there; built against the default library and against the
# LOG_EXCEPTIONS + LOG_ELAPSED variant, where a record left behind also shows
# as a mark and a missing duration. The variant libraries are defined further
# down, so the second executable follows them.
add_executable(cslg_split_function_traced_program split_function_traced_program.cpp)
target_compile_features(cslg_split_function_traced_program PRIVATE cxx_std_17)
target_compile_options(cslg_split_function_traced_program PRIVATE -O2)
target_link_libraries(cslg_split_function_traced_program PRIVATE callstacklogger_instrumented)
cslg_apply_sanitizers(cslg_split_function_traced_program)

# Throwing-library fixture for the LOG_EXCEPTIONS driver: a shared library built
# WITHOUT instrumentation whose only function throws. The exception is born in
# code the tracer never instrumented and is caught by an instrumented frame —
# the shape of an exception escaping a third-party library. Not sanitized, for
# the same reasons as cslg_stripped_caller.
add_library(cslg_throwing_lib SHARED throwing_lib.cpp)
target_compile_features(cslg_throwing_lib PRIVATE cxx_std_17)

# Exit-window driver: a global object's instrumented destructor runs during
# exit(). Its construction (pre-trace_begin) and destruction
# (post-trace_shutdown) both hit disabled hooks and must be silent no-ops —
# most valuable under the sanitizer jobs, which would catch any exit-time
# use-after-free (see GlobalDtorTest).
add_executable(cslg_global_dtor_traced_program global_dtor_traced_program.cpp)
target_compile_features(cslg_global_dtor_traced_program PRIVATE cxx_std_17)
target_link_libraries(cslg_global_dtor_traced_program PRIVATE callstacklogger_instrumented)
cslg_apply_sanitizers(cslg_global_dtor_traced_program)

# pthread_cancel driver: a worker loops on a traced leaf while main cancels it.
# The hooks contain cancellation points and the compiler emits the hook call as
# non-throwing, so a cancellation landing inside a hook used to abort the whole
# process; the hooks now run with cancellation disabled (see PthreadCancelTest).
add_executable(cslg_cancel_traced_program cancel_traced_program.cpp)
target_compile_features(cslg_cancel_traced_program PRIVATE cxx_std_17)
target_link_libraries(cslg_cancel_traced_program PRIVATE callstacklogger_instrumented Threads::Threads)
cslg_apply_sanitizers(cslg_cancel_traced_program)

# Multi-threaded traced test program. Exercises per-thread trace files by spawning
# worker threads, each of which produces its own <base>_tid_<tid> file.
add_executable(cslg_threaded_traced_test_program threaded_traced_program.cpp)
target_compile_features(cslg_threaded_traced_test_program PRIVATE cxx_std_17)
target_link_libraries(cslg_threaded_traced_test_program PRIVATE callstacklogger_instrumented Threads::Threads)
cslg_apply_sanitizers(cslg_threaded_traced_test_program)

# chdir() driver: switches working directory between the main thread's lazy
# open and a worker thread's, with a RELATIVE CSLG_OUTPUT_FILE. Pins that the
# base path is anchored to the startup directory once in trace_begin(), so all
# per-thread files of one run land together (see ChdirTest).
add_executable(cslg_chdir_traced_program chdir_traced_program.cpp)
target_compile_features(cslg_chdir_traced_program PRIVATE cxx_std_17)
target_link_libraries(cslg_chdir_traced_program PRIVATE callstacklogger_instrumented Threads::Threads)
cslg_apply_sanitizers(cslg_chdir_traced_program)

# cslg_compile_without_lto(<target>): compiles the target's own source files
# without link-time optimization when the target would get it (a build with
# CMAKE_INTERPROCEDURAL_OPTIMIZATION=ON), for a fixture whose test needs the
# layout of files compiled one at a time. Nothing changes in other builds. The
# link stays optimized: the libraries' archives then hold the compiler's
# intermediate code, which with Clang only an optimizing link can read.
function(cslg_compile_without_lto target)
    target_compile_options(${target} PRIVATE
        $<$<BOOL:$<TARGET_PROPERTY:INTERPROCEDURAL_OPTIMIZATION>>:-fno-lto>)
endfunction()

# Library variants for testing build-time flags. Each rebuilds the library sources
# with one or more of the gated #defines so we can exercise the corresponding code
# path without polluting the main build (the main library is built without these
# flags). cslg_add_flag_variant(<variant> <driver.cpp> <MACRO>...) creates the
# callstacklogger_<variant> static library (library sources recompiled with the
# macros PRIVATE, as the shipped library does) plus a cslg_traced_test_program_<variant>
# executable built from
# <driver.cpp> with INSTRUMENT_FLAGS and linked against it — mirroring what the
# main callstacklogger + cslg_traced_test_program pair does for the default build.
function(cslg_add_flag_variant variant driver)
    add_library(callstacklogger_${variant} STATIC
        ${PROJECT_SOURCE_DIR}/src/callStack.cpp
        ${PROJECT_SOURCE_DIR}/src/trace.cpp
        ${PROJECT_SOURCE_DIR}/src/exceptions.cpp)
    target_include_directories(callstacklogger_${variant} PUBLIC
        $<BUILD_INTERFACE:${PROJECT_SOURCE_DIR}/include>)
    set_target_properties(callstacklogger_${variant} PROPERTIES POSITION_INDEPENDENT_CODE ON)
    target_compile_definitions(callstacklogger_${variant} PRIVATE ${ARGN})
    # Mirror the main library's private 64-bit off_t setting (src/CMakeLists.txt)
    # so the variant libraries compile the same code the shipped library does.
    target_compile_definitions(callstacklogger_${variant} PRIVATE _FILE_OFFSET_BITS=64)
    target_compile_options(callstacklogger_${variant} INTERFACE -g)
    # The same exported symbols and the same symbolizer as the shipped library
    # (src/CMakeLists.txt). The exported set depends on the global LOG_EXCEPTIONS
    # option, not on the variant's macros: a variant WITH the interposers in a
    # build configured WITHOUT the option needs them exported all the same.
    if("LOG_EXCEPTIONS" IN_LIST ARGN AND NOT LOG_EXCEPTIONS)
        set(LOG_EXCEPTIONS ON)
    endif()
    cslg_set_consumer_link_options(callstacklogger_${variant})
    # Every program that links a variant is instrumented, so the variant asks
    # the linker for the two hooks as callstacklogger_instrumented does
    # (cslg_require_hooks in the root CMakeLists.txt). A program optimized at
    # link time does not list them among the symbols it needs; without the
    # request, a build with CMAKE_INTERPROCEDURAL_OPTIMIZATION=ON bound them to
    # the C library's empty hooks, and the programs below ran untraced.
    cslg_require_hooks(callstacklogger_${variant})
    target_link_libraries(callstacklogger_${variant}
        PRIVATE cslg_libbacktrace
        PUBLIC ${CMAKE_DL_LIBS} Threads::Threads)

    add_executable(cslg_traced_test_program_${variant} ${driver})
    target_compile_features(cslg_traced_test_program_${variant} PRIVATE cxx_std_17)
    target_compile_options(cslg_traced_test_program_${variant} PRIVATE ${INSTRUMENT_FLAGS})
    target_link_libraries(cslg_traced_test_program_${variant} PRIVATE callstacklogger_${variant})

    cslg_apply_sanitizers(callstacklogger_${variant})
    cslg_apply_sanitizers(cslg_traced_test_program_${variant})
endfunction()

cslg_add_flag_variant(log_addr traced_program.cpp LOG_ADDR)

# LOG_ELAPSED uses a DEDICATED driver (log_elapsed_traced_program.cpp) with
# usleep() sentinels at known depths, so LogElapsedFlagTest can assert specific
# lower bounds on the reported durations.
cslg_add_flag_variant(log_elapsed log_elapsed_traced_program.cpp LOG_ELAPSED)

# LOG_ELAPSED + multi-threading: the threaded driver against the LOG_ELAPSED
# library variant, proving each thread's cursor / patch_fd patches its own file
# independently (per-thread placeholder offsets never cross-contaminate).
cslg_add_flag_variant(log_elapsed_threaded threaded_traced_program.cpp LOG_ELAPSED)
target_link_libraries(cslg_traced_test_program_log_elapsed_threaded PRIVATE Threads::Threads)

# Crash-diagnostics driver against the SAME log_elapsed variant library (no new
# library build needed): aborts mid-chain, so LogElapsedCrashTest can assert
# that the frames active at the crash keep their "[  pending ]" placeholders
# while an already-completed frame's line carries a real patched duration —
# pins README's "Crash diagnostics" feature end-to-end.
add_executable(cslg_crash_traced_program_log_elapsed crash_traced_program.cpp)
target_compile_features(cslg_crash_traced_program_log_elapsed PRIVATE cxx_std_17)
target_compile_options(cslg_crash_traced_program_log_elapsed PRIVATE ${INSTRUMENT_FLAGS})
target_link_libraries(cslg_crash_traced_program_log_elapsed PRIVATE callstacklogger_log_elapsed)
cslg_apply_sanitizers(cslg_crash_traced_program_log_elapsed)

# Uncaught-exception driver against the LOG_EXCEPTIONS + LOG_ELAPSED variant
# library: throws from the bottom of a chain and never catches, so std::terminate
# aborts the process. The throw line must be the last line of the trace and every
# frame active at that point must keep its "[  pending ]" placeholder (see
# LogExceptionsUncaughtTest).
add_executable(cslg_uncaught_traced_program_log_exceptions_elapsed uncaught_traced_program.cpp)
target_compile_features(cslg_uncaught_traced_program_log_exceptions_elapsed PRIVATE cxx_std_17)
target_compile_options(cslg_uncaught_traced_program_log_exceptions_elapsed PRIVATE ${INSTRUMENT_FLAGS})
target_link_libraries(cslg_uncaught_traced_program_log_exceptions_elapsed PRIVATE callstacklogger_log_exceptions_elapsed)
cslg_apply_sanitizers(cslg_uncaught_traced_program_log_exceptions_elapsed)

# The cancel driver against the LOG_ELAPSED variant: the exit hook's pwrite and the
# thread-exit close() of the patch descriptor are cancellation points of their own
# (see PthreadCancelTest).
add_executable(cslg_cancel_traced_program_log_elapsed cancel_traced_program.cpp)
target_compile_features(cslg_cancel_traced_program_log_elapsed PRIVATE cxx_std_17)
target_compile_options(cslg_cancel_traced_program_log_elapsed PRIVATE ${INSTRUMENT_FLAGS})
target_link_libraries(cslg_cancel_traced_program_log_elapsed PRIVATE callstacklogger_log_elapsed Threads::Threads)
cslg_apply_sanitizers(cslg_cancel_traced_program_log_elapsed)

# LOG_EXCEPTIONS uses a DEDICATED driver (exceptions_traced_program.cpp) whose
# scenarios end in frames that leave without an exit hook: exceptions caught
# above instrumented frames (no exit hooks on Clang's unwind path), longjmp
# over instrumented frames (no exit hooks on either compiler), plus recursion
# and a throw from a shared library built without instrumentation. Every
# scenario ends with a marker call whose depth the tests assert exactly.
cslg_add_flag_variant(log_exceptions exceptions_traced_program.cpp LOG_EXCEPTIONS)
target_link_libraries(cslg_traced_test_program_log_exceptions PRIVATE Threads::Threads cslg_throwing_lib)

# The same driver with LOG_ELAPSED: the end-of-frame markers then also flag the
# duration field ("[!  1.234ms]", "[~ unwound ]"), and every dead frame's
# placeholder must end up patched, never left "[  pending ]".
cslg_add_flag_variant(log_exceptions_elapsed exceptions_traced_program.cpp LOG_EXCEPTIONS LOG_ELAPSED)
target_link_libraries(cslg_traced_test_program_log_exceptions_elapsed PRIVATE Threads::Threads cslg_throwing_lib)

# ... and with every output-content macro on: the glyph offset must account for
# both the duration column and the address column.
cslg_add_flag_variant(log_exceptions_all exceptions_traced_program.cpp LOG_EXCEPTIONS LOG_ELAPSED LOG_ADDR)
target_link_libraries(cslg_traced_test_program_log_exceptions_all PRIVATE Threads::Threads cslg_throwing_lib)

# Inlined-frames driver: the throwing chain and the retry-loop leaf are
# always_inline, so they share their host's physical frame (and level) at any
# build type — the shape the level rules alone cannot reconcile and the DWARF
# inline chain must. Compiled at -O2 unconditionally so the inlining decisions
# and hook placement match the optimized builds the README recommends.
cslg_add_flag_variant(log_exceptions_inlined inlined_traced_program.cpp LOG_EXCEPTIONS)
target_compile_options(cslg_traced_test_program_log_exceptions_inlined PRIVATE -O2)
# Scenario D's C function (a C name has no DWARF linkage name on either compiler).
target_sources(cslg_traced_test_program_log_exceptions_inlined PRIVATE inlined_c_part.c)
# The same program without its debug information: the symbol table stays, the
# inline chains are gone (see InlinedWithoutDebugInfoTest).
add_custom_command(TARGET cslg_traced_test_program_log_exceptions_inlined POST_BUILD
    COMMAND objcopy --strip-debug $<TARGET_FILE:cslg_traced_test_program_log_exceptions_inlined>
            $<TARGET_FILE:cslg_traced_test_program_log_exceptions_inlined>_without_debug_info
    COMMENT "Copying cslg_traced_test_program_log_exceptions_inlined without its debug information")

# Inlined-constructor driver: shapes in which the chain of inlined functions at
# an enter hook's call does not start at the function that is being entered (a
# constructor that sets members and then constructs one, a delegating
# constructor, an overload that forwards to another) while nothing jumps or
# throws, plus the shape the chains are read for. At -O2 for the same reason as
# the driver above. Built twice: against the default library, because the
# reconciliation runs in every build and a wrong record popped there shifts the
# tree for the rest of the thread, and against the LOG_EXCEPTIONS + LOG_ELAPSED
# variant, where a record reclaimed by mistake also shows as a mark on its line
# (see InlinedConstructorTest).
add_executable(cslg_inlined_constructor_traced_program inlined_constructor_traced_program.cpp)
target_compile_features(cslg_inlined_constructor_traced_program PRIVATE cxx_std_17)
target_compile_options(cslg_inlined_constructor_traced_program PRIVATE -O2)
target_link_libraries(cslg_inlined_constructor_traced_program PRIVATE callstacklogger_instrumented)
cslg_apply_sanitizers(cslg_inlined_constructor_traced_program)

add_executable(cslg_inlined_constructor_traced_program_log_exceptions_elapsed
    inlined_constructor_traced_program.cpp)
target_compile_features(cslg_inlined_constructor_traced_program_log_exceptions_elapsed PRIVATE cxx_std_17)
target_compile_options(cslg_inlined_constructor_traced_program_log_exceptions_elapsed PRIVATE
    ${INSTRUMENT_FLAGS} -O2)
target_link_libraries(cslg_inlined_constructor_traced_program_log_exceptions_elapsed PRIVATE
    callstacklogger_log_exceptions_elapsed)
cslg_apply_sanitizers(cslg_inlined_constructor_traced_program_log_exceptions_elapsed)

# Std-host driver: user functions that inline functions of the standard
# library, which under Clang run the hooks without being logged. Their records
# need names to be found as inline hosts, and the rule for a frame that shares
# its physical frame with the record on top has to run for them too (see
# InlinedStdHostTest). At -O2 and built twice for the same reasons as the
# driver above.
add_executable(cslg_inlined_std_host_traced_program inlined_std_host_traced_program.cpp)
target_compile_features(cslg_inlined_std_host_traced_program PRIVATE cxx_std_17)
target_compile_options(cslg_inlined_std_host_traced_program PRIVATE -O2)
target_link_libraries(cslg_inlined_std_host_traced_program PRIVATE callstacklogger_instrumented)
cslg_apply_sanitizers(cslg_inlined_std_host_traced_program)

add_executable(cslg_inlined_std_host_traced_program_log_exceptions_elapsed
    inlined_std_host_traced_program.cpp)
target_compile_features(cslg_inlined_std_host_traced_program_log_exceptions_elapsed PRIVATE cxx_std_17)
target_compile_options(cslg_inlined_std_host_traced_program_log_exceptions_elapsed PRIVATE
    ${INSTRUMENT_FLAGS} -O2)
target_link_libraries(cslg_inlined_std_host_traced_program_log_exceptions_elapsed PRIVATE
    callstacklogger_log_exceptions_elapsed)
cslg_apply_sanitizers(cslg_inlined_std_host_traced_program_log_exceptions_elapsed)

# The deep-unwind driver (see above) against the LOG_EXCEPTIONS + LOG_ELAPSED
# variant.
add_executable(cslg_deep_unwind_traced_program_log_exceptions_elapsed
    deep_unwind_traced_program.cpp)
target_compile_features(cslg_deep_unwind_traced_program_log_exceptions_elapsed PRIVATE cxx_std_17)
target_compile_options(cslg_deep_unwind_traced_program_log_exceptions_elapsed PRIVATE
    ${INSTRUMENT_FLAGS})
target_link_libraries(cslg_deep_unwind_traced_program_log_exceptions_elapsed PRIVATE
    callstacklogger_log_exceptions_elapsed)
cslg_apply_sanitizers(cslg_deep_unwind_traced_program_log_exceptions_elapsed)

# The deep-unwind driver against the LOG_EXCEPTIONS + LOG_ELAPSED library built
# at -O2 for x86-64-v3, the processor level with AVX2. GCC 15 realigned the
# stack of the enter hook there, and the levels of the frames came out wrong
# (see Avx2LibraryTest). Built only where the compiler can build for that level
# and the test can ask the processor whether it runs such code.
include(CheckCXXSourceCompiles)
set(CMAKE_REQUIRED_FLAGS -march=x86-64-v3)
check_cxx_source_compiles("int main() { return __builtin_cpu_supports(\"x86-64-v3\") ? 0 : 1; }"
    CSLG_HAVE_X86_64_V3)
unset(CMAKE_REQUIRED_FLAGS)
if(CSLG_HAVE_X86_64_V3)
    cslg_add_flag_variant(log_exceptions_elapsed_x86_64_v3 deep_unwind_traced_program.cpp
        LOG_EXCEPTIONS LOG_ELAPSED)
    target_compile_options(callstacklogger_log_exceptions_elapsed_x86_64_v3 PRIVATE -O2 -march=x86-64-v3)
endif()

# First-cold-catch driver: a catch whose handler is the first code of its
# compilation unit, where GCC 13 at -O2 leaves the site of the catch without
# any line row (see FirstColdCatchTest). The function that throws is a source
# file of its own, so that its unlikely code is not in the handler's unit. At
# -O2, against the LOG_EXCEPTIONS + LOG_ELAPSED variant: catch lines exist with
# LOG_EXCEPTIONS only.
add_executable(cslg_first_cold_catch_traced_program_log_exceptions_elapsed
    first_cold_catch_traced_program.cpp
    first_cold_catch_thrower.cpp)
target_compile_features(cslg_first_cold_catch_traced_program_log_exceptions_elapsed PRIVATE cxx_std_17)
target_compile_options(cslg_first_cold_catch_traced_program_log_exceptions_elapsed PRIVATE
    ${INSTRUMENT_FLAGS} -O2)
target_link_libraries(cslg_first_cold_catch_traced_program_log_exceptions_elapsed PRIVATE
    callstacklogger_log_exceptions_elapsed)
cslg_apply_sanitizers(cslg_first_cold_catch_traced_program_log_exceptions_elapsed)

# Split-DWARF catch driver: built with -gsplit-dwarf, so that the program has
# its line table and none of its functions' entries (they go to a .dwo file,
# which the resolver does not read). A function that catches and is inlined
# into its caller must keep its record at the catch (see SplitDwarfCatchTest).
# Against the LOG_EXCEPTIONS + LOG_ELAPSED variant: the rule at a catch exists
# with LOG_EXCEPTIONS only.
add_executable(cslg_split_dwarf_catch_traced_program_log_exceptions_elapsed
    split_dwarf_catch_traced_program.cpp)
target_compile_features(cslg_split_dwarf_catch_traced_program_log_exceptions_elapsed PRIVATE cxx_std_17)
target_compile_options(cslg_split_dwarf_catch_traced_program_log_exceptions_elapsed PRIVATE
    ${INSTRUMENT_FLAGS} -gsplit-dwarf)
# Compiled without link-time optimization in a build that would optimize it so:
# GCC writes no split DWARF for code it generates at the link, and the program
# had all of its debug information.
cslg_compile_without_lto(cslg_split_dwarf_catch_traced_program_log_exceptions_elapsed)
target_link_libraries(cslg_split_dwarf_catch_traced_program_log_exceptions_elapsed PRIVATE
    callstacklogger_log_exceptions_elapsed)
cslg_apply_sanitizers(cslg_split_dwarf_catch_traced_program_log_exceptions_elapsed)

# Empty-range driver: an inlined function with a call of its own, and beside
# it in the debug information an inlined constructor whose address range is
# empty and lies inside the first one's range. libbacktrace's search for the
# inlined function at an address stopped at the empty entry, and the call site
# was reported as lying in the function around both (see EmptyRangeTest). At
# -O2 and built twice, like the drivers above.
add_executable(cslg_empty_range_traced_program empty_range_traced_program.cpp)
target_compile_features(cslg_empty_range_traced_program PRIVATE cxx_std_17)
target_compile_options(cslg_empty_range_traced_program PRIVATE -O2)
target_link_libraries(cslg_empty_range_traced_program PRIVATE callstacklogger_instrumented)
cslg_apply_sanitizers(cslg_empty_range_traced_program)

add_executable(cslg_empty_range_traced_program_log_exceptions_elapsed
    empty_range_traced_program.cpp)
target_compile_features(cslg_empty_range_traced_program_log_exceptions_elapsed PRIVATE cxx_std_17)
target_compile_options(cslg_empty_range_traced_program_log_exceptions_elapsed PRIVATE
    ${INSTRUMENT_FLAGS} -O2)
target_link_libraries(cslg_empty_range_traced_program_log_exceptions_elapsed PRIVATE
    callstacklogger_log_exceptions_elapsed)
cslg_apply_sanitizers(cslg_empty_range_traced_program_log_exceptions_elapsed)

# Same-name driver: a function that forwards to an inlined function of its own
# name (another namespace, another overload, another lambda), which is left by
# an exception or a longjmp. The records of the two are told apart by their
# signatures (see SameNameHostTest). At -O2 and built twice, like the drivers
# above.
add_executable(cslg_same_name_traced_program same_name_traced_program.cpp)
target_compile_features(cslg_same_name_traced_program PRIVATE cxx_std_17)
target_compile_options(cslg_same_name_traced_program PRIVATE -O2)
target_link_libraries(cslg_same_name_traced_program PRIVATE callstacklogger_instrumented)
cslg_apply_sanitizers(cslg_same_name_traced_program)

add_executable(cslg_same_name_traced_program_log_exceptions_elapsed
    same_name_traced_program.cpp)
target_compile_features(cslg_same_name_traced_program_log_exceptions_elapsed PRIVATE cxx_std_17)
target_compile_options(cslg_same_name_traced_program_log_exceptions_elapsed PRIVATE
    ${INSTRUMENT_FLAGS} -O2)
target_link_libraries(cslg_same_name_traced_program_log_exceptions_elapsed PRIVATE
    callstacklogger_log_exceptions_elapsed)
cslg_apply_sanitizers(cslg_same_name_traced_program_log_exceptions_elapsed)

# The split-function driver (see above) against the LOG_EXCEPTIONS +
# LOG_ELAPSED variant.
add_executable(cslg_split_function_traced_program_log_exceptions_elapsed
    split_function_traced_program.cpp)
target_compile_features(cslg_split_function_traced_program_log_exceptions_elapsed PRIVATE cxx_std_17)
target_compile_options(cslg_split_function_traced_program_log_exceptions_elapsed PRIVATE
    ${INSTRUMENT_FLAGS} -O2)
target_link_libraries(cslg_split_function_traced_program_log_exceptions_elapsed PRIVATE
    callstacklogger_log_exceptions_elapsed)
cslg_apply_sanitizers(cslg_split_function_traced_program_log_exceptions_elapsed)

# Combined-flags variant: both output-content macros defined simultaneously.
# Exercises LOG_ELAPSED's byte-offset math under the line-layout changes
# introduced by LOG_ADDR (prepends "addr: [0x...]" after the tree), proving the
# placeholder position (right after the fixed-width timestamp) is independent
# of the tail layout and that pwrite() never stomps the addr column.
cslg_add_flag_variant(log_elapsed_addr traced_program.cpp LOG_ELAPSED LOG_ADDR)

# ---------------------------------------------------------------------------
# Debug-information fixtures: where the resolver's input lives in a separate
# debug file, in compressed sections, or cannot be read at all, and the
# executable layouts (PIE, non-PIE, stripped) the resolver has to handle.
# All instrumented libraries here follow the cslg_dlopen_plugin pattern
# (INSTRUMENT_FLAGS plus -g, no link to a cslg target). Not sanitized, like
# the other fixture libraries.
# ---------------------------------------------------------------------------

# A library whose DWARF data is moved to <lib>.debug after the build and
# linked back with a .gnu_debuglink (how distributions ship debug symbols,
# e.g. libc6-dbg). The resolver must follow the link (see SeparateDebugFileTest).
add_library(cslg_separate_debug_lib SHARED separate_debug_lib.cpp)
target_compile_features(cslg_separate_debug_lib PRIVATE cxx_std_17)
target_compile_options(cslg_separate_debug_lib PRIVATE ${INSTRUMENT_FLAGS} -g)
add_custom_command(TARGET cslg_separate_debug_lib POST_BUILD
    COMMAND objcopy --only-keep-debug $<TARGET_FILE:cslg_separate_debug_lib> $<TARGET_FILE:cslg_separate_debug_lib>.debug
    COMMAND objcopy --strip-debug $<TARGET_FILE:cslg_separate_debug_lib>
    COMMAND objcopy --add-gnu-debuglink=$<TARGET_FILE:cslg_separate_debug_lib>.debug $<TARGET_FILE:cslg_separate_debug_lib>
    WORKING_DIRECTORY $<TARGET_FILE_DIR:cslg_separate_debug_lib>
    COMMENT "Moving the debug info of cslg_separate_debug_lib to a .gnu_debuglink file")

# Libraries with compressed debug sections: zlib always, zstd when the
# compiler and linker support -gz=zstd (binutils >= 2.40, LLVM built with
# zstd). libbacktrace decompresses both on its own (see
# CompressedDebugSectionsTest).
add_library(cslg_zlib_debug_lib SHARED compressed_debug_lib.cpp)
target_compile_features(cslg_zlib_debug_lib PRIVATE cxx_std_17)
target_compile_definitions(cslg_zlib_debug_lib PRIVATE CDL_NAME=zlib)
target_compile_options(cslg_zlib_debug_lib PRIVATE ${INSTRUMENT_FLAGS} -g -gz=zlib)
target_link_options(cslg_zlib_debug_lib PRIVATE -gz=zlib)

include(CheckCXXSourceCompiles)
set(CMAKE_REQUIRED_FLAGS "-g -gz=zstd")
check_cxx_source_compiles("int main() { return 0; }" CSLG_HAVE_ZSTD_DEBUG_SECTIONS)
unset(CMAKE_REQUIRED_FLAGS)
set(CSLG_DEBUG_OBJECT_LIBS cslg_separate_debug_lib cslg_zlib_debug_lib)
if(CSLG_HAVE_ZSTD_DEBUG_SECTIONS)
    add_library(cslg_zstd_debug_lib SHARED compressed_debug_lib.cpp)
    target_compile_features(cslg_zstd_debug_lib PRIVATE cxx_std_17)
    target_compile_definitions(cslg_zstd_debug_lib PRIVATE CDL_NAME=zstd)
    target_compile_options(cslg_zstd_debug_lib PRIVATE ${INSTRUMENT_FLAGS} -g -gz=zstd)
    target_link_options(cslg_zstd_debug_lib PRIVATE -gz=zstd)
    list(APPEND CSLG_DEBUG_OBJECT_LIBS cslg_zstd_debug_lib)
endif()

add_executable(cslg_debug_objects_traced_program debug_objects_traced_program.cpp)
target_compile_features(cslg_debug_objects_traced_program PRIVATE cxx_std_17)
target_link_libraries(cslg_debug_objects_traced_program PRIVATE callstacklogger_instrumented ${CSLG_DEBUG_OBJECT_LIBS})
if(CSLG_HAVE_ZSTD_DEBUG_SECTIONS)
    target_compile_definitions(cslg_debug_objects_traced_program PRIVATE CSLG_HAVE_ZSTD_DEBUG)
endif()
cslg_apply_sanitizers(cslg_debug_objects_traced_program)

# LTO-origin driver: optimized at link time, which makes GCC write the debug
# information of a function's code with two references between it and the
# function's name. The constructor of a type with internal linkage then had no
# name for the resolver (see LtoOriginTest). With GCC only: the shape of the
# debug information is GCC's, and Clang's -flto needs a linker plugin that is
# not there everywhere.
set(CSLG_HAVE_LTO_FIXTURE FALSE)
if(CMAKE_CXX_COMPILER_ID STREQUAL "GNU")
    include(CheckIPOSupported)
    check_ipo_supported(RESULT CSLG_HAVE_LTO_FIXTURE OUTPUT CSLG_LTO_CHECK_OUTPUT LANGUAGES CXX)
endif()
if(CSLG_HAVE_LTO_FIXTURE)
    add_executable(cslg_lto_origin_traced_program lto_origin_traced_program.cpp)
    target_compile_features(cslg_lto_origin_traced_program PRIVATE cxx_std_17)
    target_compile_options(cslg_lto_origin_traced_program PRIVATE -O2 -flto)
    # Nothing here asks the linker for the hooks: an object compiled with
    # -flto does not announce its calls of them, and the program is traced
    # only because callstacklogger_instrumented requests them
    # (cslg_require_hooks in the root CMakeLists.txt). The test's first
    # assertion is about that.
    target_link_options(cslg_lto_origin_traced_program PRIVATE -O2 -flto)
    target_link_libraries(cslg_lto_origin_traced_program PRIVATE callstacklogger_instrumented)
    cslg_apply_sanitizers(cslg_lto_origin_traced_program)

    # The longjmp driver and a library of its own, both optimized at link time,
    # so that the optimizer sees the hooks and the instrumented functions
    # together. Small as the two public hooks are, it inlined them into every
    # instrumented function unless they are noinline, and the frame and return
    # address they read were then that function's own (see LtoLibraryTest).
    cslg_add_flag_variant(lto longjmp_traced_program.cpp)
    set_target_properties(callstacklogger_lto cslg_traced_test_program_lto PROPERTIES
        INTERPROCEDURAL_OPTIMIZATION ON)
    target_compile_options(callstacklogger_lto PRIVATE -O2)
    target_compile_options(cslg_traced_test_program_lto PRIVATE -O2)
endif()

# Two instrumented plugins for the reload case: the larger reload_lib_a is
# loaded, called and unloaded, then the smaller reload_lib_b lands in part of
# its old address range at a different base; b's frames must be named after b
# (see DlopenReloadTest). Loaded at runtime only, like the other plugins.
add_library(cslg_reload_lib_a SHARED reload_lib_a.cpp)
target_compile_features(cslg_reload_lib_a PRIVATE cxx_std_17)
target_compile_options(cslg_reload_lib_a PRIVATE ${INSTRUMENT_FLAGS} -g)
add_library(cslg_reload_lib_b SHARED reload_lib_b.cpp)
target_compile_features(cslg_reload_lib_b PRIVATE cxx_std_17)
target_compile_options(cslg_reload_lib_b PRIVATE ${INSTRUMENT_FLAGS} -g)
add_executable(cslg_dlopen_reload_traced_program dlopen_reload_traced_program.cpp)
target_compile_features(cslg_dlopen_reload_traced_program PRIVATE cxx_std_17)
target_compile_definitions(cslg_dlopen_reload_traced_program PRIVATE
    RELOAD_LIB_A_PATH="$<TARGET_FILE:cslg_reload_lib_a>"
    RELOAD_LIB_B_PATH="$<TARGET_FILE:cslg_reload_lib_b>")
target_link_libraries(cslg_dlopen_reload_traced_program PRIVATE callstacklogger_instrumented)
add_dependencies(cslg_dlopen_reload_traced_program cslg_reload_lib_a cslg_reload_lib_b)
cslg_apply_sanitizers(cslg_dlopen_reload_traced_program)

# A copy of the dlopen plugin whose DWARF data is moved to a separate debug
# file, cslg_debuglink_plugin.debug, and that debug file names a dwz alt file
# by a RELATIVE name, the way Fedora's debug files do ("../../.dwz/<package>",
# relative to the debug file's own directory). The alt file itself is never
# built: DamagedObjectTest puts a damaged file or a FIFO where it, or the
# debug file, would be looked up.
add_library(cslg_debuglink_plugin SHARED dlopen_plugin.cpp)
target_compile_features(cslg_debuglink_plugin PRIVATE cxx_std_17)
target_compile_options(cslg_debuglink_plugin PRIVATE ${INSTRUMENT_FLAGS} -g)
add_custom_command(TARGET cslg_debuglink_plugin POST_BUILD
    COMMAND objcopy --only-keep-debug $<TARGET_FILE_NAME:cslg_debuglink_plugin> cslg_debuglink_plugin.debug
    COMMAND sh -c "printf 'cslg_debuglink_plugin.alt\\000' > cslg_debuglink_plugin.altlink"
    COMMAND objcopy --add-section .gnu_debugaltlink=cslg_debuglink_plugin.altlink cslg_debuglink_plugin.debug
    COMMAND objcopy --strip-debug $<TARGET_FILE_NAME:cslg_debuglink_plugin>
    COMMAND objcopy --add-gnu-debuglink=cslg_debuglink_plugin.debug $<TARGET_FILE_NAME:cslg_debuglink_plugin>
    WORKING_DIRECTORY $<TARGET_FILE_DIR:cslg_debuglink_plugin>
    COMMENT "Moving the debug info of cslg_debuglink_plugin to a debug file with a relative alt link"
    VERBATIM)

# Object files the resolver cannot read (deleted after loading, truncated,
# malformed, FIFOs under the names of debug files) and addresses outside every
# object; reuses the dlopen plugins as the victims (see DamagedObjectTest).
add_executable(cslg_damaged_objects_traced_program damaged_objects_traced_program.cpp)
target_compile_features(cslg_damaged_objects_traced_program PRIVATE cxx_std_17)
target_compile_definitions(cslg_damaged_objects_traced_program PRIVATE
    DAMAGED_PLUGIN_PATH="$<TARGET_FILE:cslg_dlopen_plugin>"
    DEBUGLINK_PLUGIN_PATH="$<TARGET_FILE:cslg_debuglink_plugin>"
    DEBUGLINK_PLUGIN_NAME="$<TARGET_FILE_NAME:cslg_debuglink_plugin>"
    DEBUGLINK_DEBUG_PATH="$<TARGET_FILE_DIR:cslg_debuglink_plugin>/cslg_debuglink_plugin.debug"
    DEBUGLINK_DEBUG_NAME="cslg_debuglink_plugin.debug"
    DEBUGLINK_ALT_NAME="cslg_debuglink_plugin.alt")
target_link_libraries(cslg_damaged_objects_traced_program PRIVATE callstacklogger_instrumented)
add_dependencies(cslg_damaged_objects_traced_program cslg_dlopen_plugin cslg_debuglink_plugin)
cslg_apply_sanitizers(cslg_damaged_objects_traced_program)

# The traced program with a second libbacktrace's public functions defined in it,
# as when a program links its own copy statically; the tracer must not call them
# (see OtherLibbacktraceTest).
add_executable(cslg_other_libbacktrace_traced_program traced_program.cpp other_libbacktrace.c)
target_compile_features(cslg_other_libbacktrace_traced_program PRIVATE cxx_std_17)
target_link_libraries(cslg_other_libbacktrace_traced_program PRIVATE callstacklogger_instrumented)
cslg_apply_sanitizers(cslg_other_libbacktrace_traced_program)

# The traced program as a position-independent and as a fixed-address
# executable, explicitly (the default differs between distributions): the
# load bias the resolver hands libbacktrace is the map start for the first
# and 0 for the second (see PieTest).
add_executable(cslg_traced_test_program_pie traced_program.cpp)
target_compile_features(cslg_traced_test_program_pie PRIVATE cxx_std_17)
target_compile_options(cslg_traced_test_program_pie PRIVATE -fPIE)
target_link_options(cslg_traced_test_program_pie PRIVATE -pie)
target_link_libraries(cslg_traced_test_program_pie PRIVATE callstacklogger_instrumented)
cslg_apply_sanitizers(cslg_traced_test_program_pie)

add_executable(cslg_traced_test_program_nopie traced_program.cpp)
target_compile_features(cslg_traced_test_program_nopie PRIVATE cxx_std_17)
target_compile_options(cslg_traced_test_program_nopie PRIVATE -fno-pie)
target_link_options(cslg_traced_test_program_nopie PRIVATE -no-pie)
target_link_libraries(cslg_traced_test_program_nopie PRIVATE callstacklogger_instrumented)
cslg_apply_sanitizers(cslg_traced_test_program_nopie)

# The same program with its source directory renamed in the debug information
# to one that shares nothing with the build directory but the root. Clang then
# lists the source file in the line table by its complete path under the
# compilation directory, and the reader must take that path as it is; in a
# build directory inside or beside the source tree it lists a relative path
# instead, and the case would go untested (see RemappedSourcePathTest).
add_executable(cslg_traced_test_program_remapped traced_program.cpp)
target_compile_features(cslg_traced_test_program_remapped PRIVATE cxx_std_17)
target_compile_options(cslg_traced_test_program_remapped PRIVATE
    -fdebug-prefix-map=${CMAKE_CURRENT_SOURCE_DIR}=/cslg-remapped-source)
target_link_libraries(cslg_traced_test_program_remapped PRIVATE callstacklogger_instrumented)
cslg_apply_sanitizers(cslg_traced_test_program_remapped)

# Four source files that share inline functions, the main one first on the
# link line. The linker keeps one copy of each shared function, and GNU ld
# points the other files' debug information at it, so several compilation
# units list one address range; libbacktrace then has ranges inside ranges to
# sort out, and a function behind them was not found (see
# SharedInlineFunctionsTest). The order of the sources is the order on the
# link line and matters: the first file's copies are the ones that are kept.
add_executable(cslg_shared_inline_traced_program
    shared_inline_traced_program.cpp
    shared_inline_user_of_all.cpp
    shared_inline_user_of_one.cpp
    shared_inline_note.cpp)
target_compile_features(cslg_shared_inline_traced_program PRIVATE cxx_std_17)
target_link_libraries(cslg_shared_inline_traced_program PRIVATE callstacklogger_instrumented)
# Compiled without link-time optimization in a build that would optimize it so:
# the copy of each shared function per source file exists only when every file
# is compiled on its own. Optimized at the link, GCC and Clang kept one copy and
# inlined the functions of the other files into main().
cslg_compile_without_lto(cslg_shared_inline_traced_program)
cslg_apply_sanitizers(cslg_shared_inline_traced_program)

# Discarded-section driver: a position-independent executable linked with
# --gc-sections. One source file has no debug information, another has two
# functions that nothing calls; the linker discards those, and their address
# ranges stay in the debug information at address 0, over the first bytes of
# the file's image (see DiscardedSectionTest). The order of the sources is the
# order on the link line: the code without debug information comes early, where
# the discarded long function's range reaches. The last source file has a
# function that runs and a long discarded one in one compilation unit, whose
# rows of the line table lie between each other.
add_executable(cslg_discarded_section_traced_program
    discarded_section_traced_program.cpp
    discarded_section_plain_caller.cpp
    discarded_section_unused.cpp
    discarded_section_mixed_unit.cpp)
target_compile_features(cslg_discarded_section_traced_program PRIVATE cxx_std_17)
target_compile_options(cslg_discarded_section_traced_program PRIVATE -fPIE -ffunction-sections)
target_link_options(cslg_discarded_section_traced_program PRIVATE -pie -Wl,--gc-sections)
target_link_libraries(cslg_discarded_section_traced_program PRIVATE callstacklogger_instrumented)
# After the target's own -g on the command line, so that it wins.
set_source_files_properties(discarded_section_plain_caller.cpp PROPERTIES COMPILE_OPTIONS "-g0")
# Compiled without link-time optimization in a build that would optimize it so:
# GCC then generated the code of all four files at the link, where the file
# compiled with -g0 got debug information and, without optimization, the
# functions that nothing calls stayed in the program.
cslg_compile_without_lto(cslg_discarded_section_traced_program)
cslg_apply_sanitizers(cslg_discarded_section_traced_program)

# The traced program stripped of its symbol table and debug information after
# the build: once with a separate debug file linked back in the way the README
# recommends — cslg_keep_debug_info() writes the .debug file and the
# .gnu_debuglink after the link, and a plain `strip --strip-all` follows, as a
# user's install step would — and once without anything (see
# StrippedExecutableTest).
add_executable(cslg_stripped_debuglink_traced_program traced_program.cpp)
target_compile_features(cslg_stripped_debuglink_traced_program PRIVATE cxx_std_17)
target_link_libraries(cslg_stripped_debuglink_traced_program PRIVATE callstacklogger_instrumented)
cslg_apply_sanitizers(cslg_stripped_debuglink_traced_program)
cslg_keep_debug_info(cslg_stripped_debuglink_traced_program)
add_custom_command(TARGET cslg_stripped_debuglink_traced_program POST_BUILD
    COMMAND strip --strip-all $<TARGET_FILE:cslg_stripped_debuglink_traced_program>
    COMMENT "Stripping cslg_stripped_debuglink_traced_program after cslg_keep_debug_info()")

add_executable(cslg_stripped_traced_program traced_program.cpp)
target_compile_features(cslg_stripped_traced_program PRIVATE cxx_std_17)
target_link_libraries(cslg_stripped_traced_program PRIVATE callstacklogger_instrumented)
cslg_apply_sanitizers(cslg_stripped_traced_program)
add_custom_command(TARGET cslg_stripped_traced_program POST_BUILD
    COMMAND strip --strip-all $<TARGET_FILE:cslg_stripped_traced_program>
    COMMENT "Stripping cslg_stripped_traced_program entirely")

# And stripped the way Fedora ships binaries: no symbol table and no debug
# information, but MiniDebugInfo (.gnu_debugdata), which libbacktrace reads.
# Needs xz; without it the fixture is not built and the test skips.
find_program(CSLG_XZ_EXECUTABLE xz)
if(CSLG_XZ_EXECUTABLE)
    add_executable(cslg_minidebuginfo_traced_program traced_program.cpp)
    target_compile_features(cslg_minidebuginfo_traced_program PRIVATE cxx_std_17)
    target_link_libraries(cslg_minidebuginfo_traced_program PRIVATE callstacklogger_instrumented)
    cslg_apply_sanitizers(cslg_minidebuginfo_traced_program)
    add_custom_command(TARGET cslg_minidebuginfo_traced_program POST_BUILD
        COMMAND sh ${CMAKE_CURRENT_SOURCE_DIR}/add_minidebuginfo.sh
                $<TARGET_FILE:cslg_minidebuginfo_traced_program> ${CSLG_XZ_EXECUTABLE}
        COMMENT "Replacing the symbol table of cslg_minidebuginfo_traced_program with MiniDebugInfo"
        VERBATIM)
endif()

# The integration test runner executes cslg_traced_test_program and parses output.
# Compiled WITHOUT instrumentation — just gtest code.
add_executable(cslg_integration_tests test_integration.cpp)
target_include_directories(cslg_integration_tests PRIVATE ${PROJECT_SOURCE_DIR}/include)
target_compile_features(cslg_integration_tests PRIVATE cxx_std_17)
target_link_libraries(cslg_integration_tests gtest_main)
cslg_apply_sanitizers(cslg_integration_tests)

# Pass the traced program paths so tests can find and execute them
target_compile_definitions(cslg_integration_tests PRIVATE
    TRACED_PROGRAM_PATH="$<TARGET_FILE:cslg_traced_test_program>"
    NONINSTRUMENTED_PROGRAM_PATH="$<TARGET_FILE:cslg_noninstrumented_test_program>"
    THREADED_TRACED_PROGRAM_PATH="$<TARGET_FILE:cslg_threaded_traced_test_program>"
    CALLSTACK_API_PROGRAM_PATH="$<TARGET_FILE:cslg_callstack_api_program>"
    CALLSTACK_API_PROGRAM_INSTRUMENTED_PATH="$<TARGET_FILE:cslg_callstack_api_program_instrumented>"
    STRIPPED_CALLER_PROGRAM_PATH="$<TARGET_FILE:cslg_stripped_caller_program>"
    DLOPEN_CTOR_PROGRAM_PATH="$<TARGET_FILE:cslg_dlopen_ctor_traced_program>"
    DLOPEN_TRACED_PROGRAM_PATH="$<TARGET_FILE:cslg_dlopen_traced_program>"
    OVERFLOW_DEPTH_PROGRAM_PATH="$<TARGET_FILE:cslg_overflow_depth_program>"
    FILTERED_OVERFLOW_PROGRAM_PATH="$<TARGET_FILE:cslg_filtered_overflow_program>"
    EXCEPTION_TRACED_PROGRAM_PATH="$<TARGET_FILE:cslg_exception_traced_program>"
    LONGJMP_TRACED_PROGRAM_PATH="$<TARGET_FILE:cslg_longjmp_traced_program>"
    LONGJMP_TRACED_PROGRAM_WITHOUT_DEBUG_INFO_PATH="$<TARGET_FILE:cslg_longjmp_traced_program>_without_debug_info"
    HAND_CALLED_HOOKS_PROGRAM_PATH="$<TARGET_FILE:cslg_hand_called_hooks_traced_program>"
    HAND_CALLED_HOOKS_PROGRAM_WITHOUT_DEBUG_INFO_PATH="$<TARGET_FILE:cslg_hand_called_hooks_traced_program>_without_debug_info"
    DEEP_UNWIND_PROGRAM_PATH="$<TARGET_FILE:cslg_deep_unwind_traced_program>"
    DEEP_UNWIND_PROGRAM_LOG_EXCEPTIONS_ELAPSED_PATH="$<TARGET_FILE:cslg_deep_unwind_traced_program_log_exceptions_elapsed>"
    FIRST_COLD_CATCH_PROGRAM_LOG_EXCEPTIONS_ELAPSED_PATH="$<TARGET_FILE:cslg_first_cold_catch_traced_program_log_exceptions_elapsed>"
    EMPTY_RANGE_PROGRAM_PATH="$<TARGET_FILE:cslg_empty_range_traced_program>"
    EMPTY_RANGE_PROGRAM_LOG_EXCEPTIONS_ELAPSED_PATH="$<TARGET_FILE:cslg_empty_range_traced_program_log_exceptions_elapsed>"
    SPLIT_DWARF_CATCH_PROGRAM_LOG_EXCEPTIONS_ELAPSED_PATH="$<TARGET_FILE:cslg_split_dwarf_catch_traced_program_log_exceptions_elapsed>"
    SAME_NAME_PROGRAM_PATH="$<TARGET_FILE:cslg_same_name_traced_program>"
    SAME_NAME_PROGRAM_LOG_EXCEPTIONS_ELAPSED_PATH="$<TARGET_FILE:cslg_same_name_traced_program_log_exceptions_elapsed>"
    STRAY_EXIT_PROGRAM_PATH="$<TARGET_FILE:cslg_stray_exit_traced_program>"
    TYPE_NAMES_PROGRAM_PATH="$<TARGET_FILE:cslg_type_names_traced_program>"
    SPLIT_FUNCTION_PROGRAM_PATH="$<TARGET_FILE:cslg_split_function_traced_program>"
    SPLIT_FUNCTION_PROGRAM_LOG_EXCEPTIONS_ELAPSED_PATH="$<TARGET_FILE:cslg_split_function_traced_program_log_exceptions_elapsed>"
    GLOBAL_DTOR_PROGRAM_PATH="$<TARGET_FILE:cslg_global_dtor_traced_program>"
    CANCEL_TRACED_PROGRAM_PATH="$<TARGET_FILE:cslg_cancel_traced_program>"
    CANCEL_PROGRAM_LOG_ELAPSED_PATH="$<TARGET_FILE:cslg_cancel_traced_program_log_elapsed>"
    CHDIR_TRACED_PROGRAM_PATH="$<TARGET_FILE:cslg_chdir_traced_program>"
    CRASH_PROGRAM_LOG_ELAPSED_PATH="$<TARGET_FILE:cslg_crash_traced_program_log_elapsed>"
    TRACED_PROGRAM_LOG_ADDR_PATH="$<TARGET_FILE:cslg_traced_test_program_log_addr>"
    TRACED_PROGRAM_LOG_ELAPSED_PATH="$<TARGET_FILE:cslg_traced_test_program_log_elapsed>"
    THREADED_TRACED_PROGRAM_LOG_ELAPSED_PATH="$<TARGET_FILE:cslg_traced_test_program_log_elapsed_threaded>"
    TRACED_PROGRAM_LOG_ELAPSED_COMBINED_PATH="$<TARGET_FILE:cslg_traced_test_program_log_elapsed_addr>"
    TRACED_PROGRAM_LOG_EXCEPTIONS_PATH="$<TARGET_FILE:cslg_traced_test_program_log_exceptions>"
    TRACED_PROGRAM_LOG_EXCEPTIONS_ELAPSED_PATH="$<TARGET_FILE:cslg_traced_test_program_log_exceptions_elapsed>"
    TRACED_PROGRAM_LOG_EXCEPTIONS_ALL_PATH="$<TARGET_FILE:cslg_traced_test_program_log_exceptions_all>"
    UNCAUGHT_PROGRAM_LOG_EXCEPTIONS_ELAPSED_PATH="$<TARGET_FILE:cslg_uncaught_traced_program_log_exceptions_elapsed>"
    TRACED_PROGRAM_LOG_EXCEPTIONS_INLINED_PATH="$<TARGET_FILE:cslg_traced_test_program_log_exceptions_inlined>"
    TRACED_PROGRAM_LOG_EXCEPTIONS_INLINED_WITHOUT_DEBUG_INFO_PATH="$<TARGET_FILE:cslg_traced_test_program_log_exceptions_inlined>_without_debug_info"
    INLINED_CONSTRUCTOR_PROGRAM_PATH="$<TARGET_FILE:cslg_inlined_constructor_traced_program>"
    INLINED_CONSTRUCTOR_PROGRAM_LOG_EXCEPTIONS_ELAPSED_PATH="$<TARGET_FILE:cslg_inlined_constructor_traced_program_log_exceptions_elapsed>"
    INLINED_STD_HOST_PROGRAM_PATH="$<TARGET_FILE:cslg_inlined_std_host_traced_program>"
    INLINED_STD_HOST_PROGRAM_LOG_EXCEPTIONS_ELAPSED_PATH="$<TARGET_FILE:cslg_inlined_std_host_traced_program_log_exceptions_elapsed>"
    DEBUG_OBJECTS_PROGRAM_PATH="$<TARGET_FILE:cslg_debug_objects_traced_program>"
    SEPARATE_DEBUG_LIB_PATH="$<TARGET_FILE:cslg_separate_debug_lib>"
    ZLIB_DEBUG_LIB_PATH="$<TARGET_FILE:cslg_zlib_debug_lib>"
    DAMAGED_OBJECTS_PROGRAM_PATH="$<TARGET_FILE:cslg_damaged_objects_traced_program>"
    DLOPEN_RELOAD_PROGRAM_PATH="$<TARGET_FILE:cslg_dlopen_reload_traced_program>"
    TRACED_PROGRAM_PIE_PATH="$<TARGET_FILE:cslg_traced_test_program_pie>"
    TRACED_PROGRAM_NOPIE_PATH="$<TARGET_FILE:cslg_traced_test_program_nopie>"
    TRACED_PROGRAM_REMAPPED_PATH="$<TARGET_FILE:cslg_traced_test_program_remapped>"
    SHARED_INLINE_PROGRAM_PATH="$<TARGET_FILE:cslg_shared_inline_traced_program>"
    DISCARDED_SECTION_PROGRAM_PATH="$<TARGET_FILE:cslg_discarded_section_traced_program>"
    STRIPPED_DEBUGLINK_PROGRAM_PATH="$<TARGET_FILE:cslg_stripped_debuglink_traced_program>"
    STRIPPED_PROGRAM_PATH="$<TARGET_FILE:cslg_stripped_traced_program>"
    OTHER_LIBBACKTRACE_PROGRAM_PATH="$<TARGET_FILE:cslg_other_libbacktrace_traced_program>"
    VENDORED_LIBBACKTRACE_PATH="$<TARGET_FILE:cslg_libbacktrace>"
    LOG_EXCEPTIONS_LIBRARY_PATH="$<TARGET_FILE:callstacklogger_log_exceptions>"
)
# The source file of cslg_traced_test_program, as the build names it: the call
# sites inside it must name this file (see CallSitesNameTheSourceFileItself).
target_compile_definitions(cslg_integration_tests PRIVATE
    TRACED_PROGRAM_SOURCE_PATH="${CMAKE_CURRENT_SOURCE_DIR}/traced_program.cpp")
string(JOIN " " CSLG_EXPORTED_SYMBOL_LIST ${CSLG_HOOK_SYMBOLS} ${CSLG_INTERPOSED_SYMBOLS})
target_compile_definitions(cslg_integration_tests PRIVATE
    CSLG_EXPORTED_SYMBOLS="${CSLG_EXPORTED_SYMBOL_LIST}")
if(CSLG_XZ_EXECUTABLE)
    target_compile_definitions(cslg_integration_tests PRIVATE
        MINIDEBUGINFO_PROGRAM_PATH="$<TARGET_FILE:cslg_minidebuginfo_traced_program>")
endif()
if(CSLG_HAVE_ZSTD_DEBUG_SECTIONS)
    target_compile_definitions(cslg_integration_tests PRIVATE CSLG_HAVE_ZSTD_DEBUG
        ZSTD_DEBUG_LIB_PATH="$<TARGET_FILE:cslg_zstd_debug_lib>")
endif()
if(CSLG_HAVE_LTO_FIXTURE)
    target_compile_definitions(cslg_integration_tests PRIVATE
        LTO_ORIGIN_PROGRAM_PATH="$<TARGET_FILE:cslg_lto_origin_traced_program>"
        LONGJMP_PROGRAM_LTO_PATH="$<TARGET_FILE:cslg_traced_test_program_lto>")
endif()
if(CSLG_HAVE_X86_64_V3)
    target_compile_definitions(cslg_integration_tests PRIVATE
        DEEP_UNWIND_PROGRAM_X86_64_V3_PATH="$<TARGET_FILE:cslg_traced_test_program_log_exceptions_elapsed_x86_64_v3>")
endif()
if(CSLG_EXPORT_ALL_SYMBOLS OR NOT CSLG_LINKER_HAS_EXPORT_DYNAMIC_SYMBOL)
    # Programs are linked with -rdynamic: a stripped executable keeps its
    # function names in the dynamic symbol table (see StrippedExecutableTest).
    target_compile_definitions(cslg_integration_tests PRIVATE CSLG_PROGRAMS_EXPORT_ALL_SYMBOLS)
endif()

# When the user passes -DLOG_ADDR=ON or -DLOG_ELAPSED=ON globally, the default
# callstacklogger target is built with that macro too (PRIVATE to the library,
# so the runner cannot see it) — tests that expect the DEFAULT build to NOT have
# the macro must skip themselves to avoid false failures.
if(LOG_ADDR)
    target_compile_definitions(cslg_integration_tests PRIVATE CSLG_DEFAULT_HAS_LOG_ADDR)
endif()
# GCC runs the exit hooks of the frames an exception unwinds through (so their
# lines get a measured, marked duration); Clang runs none, and the reconciliation
# reclaims their records at the catch instead. The LOG_EXCEPTIONS tests expect
# the marks that follow from that difference.
if(CMAKE_CXX_COMPILER_ID STREQUAL "GNU")
    target_compile_definitions(cslg_integration_tests PRIVATE CSLG_COMPILER_IS_GNU)
endif()
if(LOG_ELAPSED)
    target_compile_definitions(cslg_integration_tests PRIVATE CSLG_DEFAULT_HAS_LOG_ELAPSED)
endif()
if(LOG_EXCEPTIONS)
    target_compile_definitions(cslg_integration_tests PRIVATE CSLG_DEFAULT_HAS_LOG_EXCEPTIONS)
endif()

add_test(NAME cslg_integration_tests COMMAND cslg_integration_tests)
