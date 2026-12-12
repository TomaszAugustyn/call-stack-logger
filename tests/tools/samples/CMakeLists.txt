# Sample programs for the trace tools in tools/: small instrumented programs
# whose traces the tools' tests read and whose source the README quotes. They
# are built against the checkout three directories up, with LOG_ELAPSED and
# LOG_EXCEPTIONS on, the way the README recommends a diagnostic build:
#
#   cmake -S tests/tools/samples -B /tmp/cslg-samples
#   cmake --build /tmp/cslg-samples
#   CSLG_OUTPUT_FILE=/tmp/null_deref.trace /tmp/cslg-samples/null_deref 7
#
# make_traces.sh builds them and rewrites the committed traces in traces/.
# The source paths recorded in the debug information are rewritten to
# /call-stack-logger/..., so the traces read the same on every machine.
cmake_minimum_required(VERSION 3.14)
project(cslg_tool_samples CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
if(NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE RelWithDebInfo CACHE STRING "Build type" FORCE)
endif()

set(CSLG_SOURCE_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../../.." CACHE PATH "The call-stack-logger checkout to build the samples with")
get_filename_component(CSLG_SOURCE_DIR "${CSLG_SOURCE_DIR}" ABSOLUTE)
set(LOG_ELAPSED ON CACHE BOOL "" FORCE)
set(LOG_EXCEPTIONS ON CACHE BOOL "" FORCE)
add_subdirectory(${CSLG_SOURCE_DIR} call-stack-logger)

find_package(Threads REQUIRED)

foreach(sample null_deref uncaught_exception caught_exception worker_threads hot_loop exit_from_nested billing
               deep_recursion)
    add_executable(${sample} ${sample}.cpp)
    target_link_libraries(${sample} PRIVATE callstacklogger::instrumented)
    target_compile_options(${sample} PRIVATE "-ffile-prefix-map=${CSLG_SOURCE_DIR}=/call-stack-logger")
endforeach()
target_link_libraries(worker_threads PRIVATE Threads::Threads)
