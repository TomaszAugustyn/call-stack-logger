#
# Copyright © 2020-2026 Tomasz Augustyn
# All rights reserved.
#
# Project Name: Call Stack Logger
# GitHub: https://github.com/TomaszAugustyn/call-stack-logger
# Contact Email: t.augustyn@poczta.fm

# Unit tests — compiled WITHOUT instrumentation flags.
# Tests pure/deterministic functions from the include/ headers, and three parts
# of the vendored libbacktrace: its zlib inflater (test_zlib_inflate.cpp), the
# way it finds the compilation unit of an address (test_unit_ranges.cpp) and
# what it does with the debug information of sections the linker discarded
# (test_discarded_sections.cpp).
# The cslg_ prefix on the target and ctest name keeps it distinct from a
# parent project's own "cslg_unit_tests" target.

add_executable(cslg_unit_tests
    test_discarded_sections.cpp
    test_duration_format.cpp
    test_event_format.cpp
    test_format.cpp
    test_frame_reconcile.cpp
    test_front_cache.cpp
    test_pretty_time.cpp
    test_std_symbol_filter.cpp
    test_trace_file_path.cpp
    test_unit_ranges.cpp
    test_zlib_inflate.cpp
)

# The inflater is C and internal to libbacktrace. The hook file reaches it
# through the entry point libbacktrace has for its own tests and needs
# libbacktrace's internal header for that. It is a library of its own so that
# libbacktrace's include directories stay out of the C++ tests.
add_library(cslg_zlib_inflate_hook STATIC zlib_inflate_hook.c)
target_link_libraries(cslg_zlib_inflate_hook PRIVATE cslg_libbacktrace)
cslg_apply_sanitizers(cslg_zlib_inflate_hook)

# The list of the compilation units' address ranges, its sorting, the step that
# makes overlapping ranges findable and the search are static functions of
# dwarf.c, and so are the readers of address ranges and of the line table. The
# hook file includes the copy of dwarf.c that the library
# compiles and calls them. It gets the copy's complete path, because the
# pinned dwarf.c is on the include path under the same name. Compiled like
# the library's own copy: the code is upstream's, hence -w.
add_library(cslg_unit_ranges_hook STATIC unit_ranges_hook.c)
target_compile_definitions(cslg_unit_ranges_hook PRIVATE
    CSLG_CORRECTED_DWARF_C="${CSLG_LIBBACKTRACE_CORRECTED_DWARF_C}"
    _FILE_OFFSET_BITS=64)
set_target_properties(cslg_unit_ranges_hook PROPERTIES C_STANDARD 11 C_EXTENSIONS ON)
target_compile_options(cslg_unit_ranges_hook PRIVATE -w)
target_link_libraries(cslg_unit_ranges_hook PRIVATE cslg_libbacktrace)
cslg_apply_sanitizers(cslg_unit_ranges_hook)

target_include_directories(cslg_unit_tests PRIVATE ${PROJECT_SOURCE_DIR}/include)
target_compile_features(cslg_unit_tests PRIVATE cxx_std_17)
target_link_libraries(cslg_unit_tests gtest_main cslg_zlib_inflate_hook cslg_unit_ranges_hook)
cslg_apply_sanitizers(cslg_unit_tests)

add_test(NAME cslg_unit_tests COMMAND cslg_unit_tests)
