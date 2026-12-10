#
# Copyright © 2020-2026 Tomasz Augustyn
# All rights reserved.
#
# Project Name: Call Stack Logger
# GitHub: https://github.com/TomaszAugustyn/call-stack-logger
# Contact Email: t.augustyn@poczta.fm

# libbacktrace (https://github.com/ianlancetaylor/libbacktrace, BSD-3-Clause)
# reads the symbol table and the DWARF debug information of the program's
# object files for the resolver in src/callStack.cpp. It replaced libbfd
# (GNU binutils, GPL-3.0-or-later): a program that ships with libbfd inside
# is a GPL program, which the commercial license cannot change. See
# THIRD_PARTY.md at the repository root.
#
# The sources are downloaded from the pinned commit below at configure time
# (FetchContent, the archive's SHA-256 checked, no git needed — the same
# mechanism as the Google Test download in tests/) and compiled here with
# hand-written config/config.h and config/backtrace-supported.h instead of
# upstream's configure script (which the GPL-licensed autotools helpers in
# the repository serve; only the C sources, the headers and LICENSE are
# used). Nothing in the downloaded tree is modified. To build without
# network access, point FETCHCONTENT_SOURCE_DIR_CSLG_LIBBACKTRACE at an
# unpacked copy of that commit; the files are checked against the pinned
# commit either way (see below). Two files are not compiled as they are:
# dwarf.c and elf.c are corrected in copies made in the build tree (see "The
# corrections" below).
#
# Only the files the resolver needs are compiled: the ELF/DWARF reader, the
# mmap-based allocator and file views (not alloc.c / read.c), the sorting and
# atomics helpers and the state. The unwinder-based entry points (backtrace.c,
# simple.c, print.c) are not used and not compiled. elf.c is not listed
# either: src/backtraceExtension.c includes it (its corrected copy), so that
# the extension can call elf_add(), libbacktrace's internal per-file
# registration (see that file).

include(FetchContent)

# 2026-09-03, "libbacktrace: make backtrace_syminfo_to_full_callback_moredata static"
set(CSLG_LIBBACKTRACE_COMMIT 0b9b49cf4a2c9229fc052d6716e1528b2f23e91a)
set(CSLG_LIBBACKTRACE_SHA256 fabcb6868b3d09734d4c537637dacac0bf8c9aa28e07486de5c6ce2eb749d413)

# SHA-256 over the SHA-256 digests (lowercase hex, concatenated in this order)
# of the files compiled from the pinned commit; see the check below.
set(CSLG_LIBBACKTRACE_FILES
    atomic.c backtrace.h dwarf.c elf.c fileline.c internal.h mmap.c mmapio.c posix.c sort.c state.c)
set(CSLG_LIBBACKTRACE_FILES_SHA256 058e6612c093367ddffada33f25268d9589ea92a50e2d6457a99aec3b5d80f97)

# The content is named cslg_libbacktrace, not libbacktrace: FetchContent names
# are global, and the first declaration of a name wins. A parent project that
# declares its own "libbacktrace" would otherwise silently replace these
# sources (and a later dependency asking for libbacktrace would get them).
#
# Once a build directory holds the sources, reconfiguring never touches the
# network again (same policy as the Google Test download in tests/).
set(FETCHCONTENT_UPDATES_DISCONNECTED_CSLG_LIBBACKTRACE ON)
# DOWNLOAD_EXTRACT_TIMESTAMP (CMake 3.24) gives extracted files the extraction
# time as their timestamp (CMP0135 NEW behavior); older CMake does not know
# the keyword and would take it for part of URL_HASH, failing the configure.
set(CSLG_EXTRACT_TIMESTAMP_ARGS)
if(CMAKE_VERSION VERSION_GREATER_EQUAL 3.24)
    set(CSLG_EXTRACT_TIMESTAMP_ARGS DOWNLOAD_EXTRACT_TIMESTAMP TRUE)
endif()
FetchContent_Declare(
    cslg_libbacktrace
    URL      https://github.com/ianlancetaylor/libbacktrace/archive/${CSLG_LIBBACKTRACE_COMMIT}.tar.gz
    URL_HASH SHA256=${CSLG_LIBBACKTRACE_SHA256}
    ${CSLG_EXTRACT_TIMESTAMP_ARGS}
)
# Upstream has no CMakeLists.txt, so this only downloads and unpacks the sources.
FetchContent_MakeAvailable(cslg_libbacktrace)

# URL_HASH checks the download, but FETCHCONTENT_SOURCE_DIR_CSLG_LIBBACKTRACE
# skips the download altogether. The extension depends on libbacktrace's
# internals (elf_add(), struct backtrace_state) and config/ on the commit's
# configuration macros, so the files actually compiled must be the pinned
# commit's, whichever way they arrived.
set(CSLG_LIBBACKTRACE_DIGESTS "")
foreach(file IN LISTS CSLG_LIBBACKTRACE_FILES)
    file(SHA256 "${cslg_libbacktrace_SOURCE_DIR}/${file}" digest)
    string(APPEND CSLG_LIBBACKTRACE_DIGESTS "${digest}")
endforeach()
string(SHA256 CSLG_LIBBACKTRACE_DIGEST "${CSLG_LIBBACKTRACE_DIGESTS}")
if(NOT CSLG_LIBBACKTRACE_DIGEST STREQUAL CSLG_LIBBACKTRACE_FILES_SHA256)
    message(FATAL_ERROR "The libbacktrace sources in ${cslg_libbacktrace_SOURCE_DIR} are not those of "
            "commit ${CSLG_LIBBACKTRACE_COMMIT}, which call-stack-logger is pinned to. Unpack "
            "https://github.com/ianlancetaylor/libbacktrace/archive/${CSLG_LIBBACKTRACE_COMMIT}.tar.gz "
            "and point FETCHCONTENT_SOURCE_DIR_CSLG_LIBBACKTRACE at it, or unset that variable.")
endif()

set(CSLG_LIBBACKTRACE_SOURCE_DIR "${cslg_libbacktrace_SOURCE_DIR}"
    CACHE INTERNAL "libbacktrace sources in use")

# The corrections. Each is made to a copy of one file that configure writes
# next to the other downloaded material in the build tree, under _deps/; the
# downloaded files stay as they are. The text to replace must occur exactly
# once: the check above pins the files, so a mismatch means the pinned commit
# was changed without the correction being looked at again (and, once
# libbacktrace has the correction itself, that it can go). A copy starts with a
# note that says what it is, and it is written only when its content differs,
# so that configuring again does not recompile it.
#
#   cslg_write_corrected_copy(<file of the pinned commit> <copy to write>
#                             <what the copy changes> <correction>...)
#
# A <correction> is the common prefix of three variables: <correction>_WHERE
# names the function the text is in, <correction>_UPSTREAM is the text to
# replace and <correction>_CORRECTED its replacement. They are passed by name
# because the texts are C code, and a ";" inside an argument list would split
# them.
function(cslg_write_corrected_copy source copy change)
    get_filename_component(name "${source}" NAME)
    file(READ "${source}" text)
    foreach(correction IN LISTS ARGN)
        string(FIND "${text}" "${${correction}_UPSTREAM}" first_match)
        string(FIND "${text}" "${${correction}_UPSTREAM}" last_match REVERSE)
        if(first_match EQUAL -1 OR NOT first_match EQUAL last_match)
            message(FATAL_ERROR "${${correction}_WHERE} in ${source} does not read the way the "
                    "correction in third_party/libbacktrace/CMakeLists.txt expects. The pinned commit "
                    "changed: check whether libbacktrace has the correction now, and update or remove "
                    "it here.")
        endif()
        string(REPLACE "${${correction}_UPSTREAM}" "${${correction}_CORRECTED}" text "${text}")
    endforeach()
    list(LENGTH ARGN count)
    if(count EQUAL 1)
        set(changes "one change")
    elseif(count EQUAL 2)
        set(changes "two changes")
    else()
        set(changes "${count} changes")
    endif()
    string(PREPEND text
           "/* A copy of libbacktrace's ${name} with ${changes}, made by call-stack-logger:\n"
           "   ${change}\n"
           "   Written at configure time by third_party/libbacktrace/CMakeLists.txt, which\n"
           "   explains the change. Edits made here are overwritten.  */\n\n")
    set(on_disk "")
    if(EXISTS "${copy}")
        file(READ "${copy}" on_disk)
    endif()
    if(NOT on_disk STREQUAL text)
        file(WRITE "${copy}" "${text}")
    endif()
endfunction()

# dwarf.c: complete paths in a DWARF 5 line table. Such a table names each
# file by a path and the index of a directory, and a path that is already
# complete stands for itself. read_lnct() joins the two without looking. Clang
# lists a unit's main source file with its complete path under directory 0, the
# compilation directory, whenever the two share no directory but the root
# (sources under /home built in a directory under /tmp, say), and every call
# site in such a .cpp file then came out as
# "<build directory>//<complete source path>". The reader for DWARF 2 to 4 in
# the same file makes the check (IS_ABSOLUTE_PATH), and so does the corrected
# copy. It replaces dwarf.c in the list of sources below; its #include lines
# find their headers through the include directories of the target.
set(CSLG_DWARF_LNCT_JOIN_WHERE "read_lnct()")
set(CSLG_DWARF_LNCT_JOIN_UPSTREAM "  if (dir == NULL)\n    *string = path;\n  else\n")
set(CSLG_DWARF_LNCT_JOIN_CORRECTED
    "  if (dir == NULL || IS_ABSOLUTE_PATH (path))\n    *string = path;\n  else\n")
# dwarf.c: address ranges that several units list. A function template or an
# inline function is compiled into every unit that uses it, and the linker
# keeps one copy. GNU ld then points the debug information of the other units
# at the kept copy, so several units list its address range. libbacktrace
# merges the adjacent ranges of a unit into one, sorts the ranges of all units
# by their start, and searches for the last range that starts at or before an
# address; it does not look further back. So where a range lies inside a
# longer one that started earlier, resolve_unit_addrs_overlap() inserts
# entries for the rest of the longer range (it came with upstream's issue
# 137). It misses three cases: the rest behind a range that has ranges inside
# it in turn; the end of the list inside such a range, where the walk does
# not report where it stopped and its caller writes over the inserted entries;
# and a range that starts where the range around it starts, which the check
# in front does not take for an overlap, so that nothing is done at all. An
# address in such a place belongs to no unit as far as the search can tell:
# backtrace_pcinfo() reports no file, no line and no function for it, although
# the debug information describes it (binutils' addr2line prints all three).
#
# The longer range is the merged range of the unit whose copies the linker
# kept, as a rule the first object file on the link line, which is the
# program's own code. So in a Debug build of a program that uses templates
# from several source files, the call sites in whole functions lost their file
# and line, and the tracer printed "<function>:???" for them. An optimized
# build inlines most such functions and is hardly affected. The numbers are in
# the project guide ("The corrections").
#
# The copy does that step with a function of this project,
# cslg_resolve_unit_addrs_overlap() in cslg_unit_addrs_overlap.h next to this
# file: one pass over the sorted ranges that covers every shape of overlap,
# explained and argued there. The copy includes that file by its complete path
# and calls the function where the original called its own; the original two
# functions stay in the copy and are not used. A first attempt kept them and
# patched the three cases. It was wrong for ranges that overlap in part: there
# it inserted an entry that hid a later range, which the original had found.
#
# The function gets the file's load address, because not every range is a
# range of code: a section the linker discarded leaves a range behind that
# starts at address 0 (or 1, -1, -2) plus the load address, over the first
# bytes of a position-independent file's image. Such a range is never a source
# for an inserted entry; the header says why it stays in the list at all.
set(CSLG_DWARF_OVERLAP_INCLUDE_WHERE "The start of build_dwarf_data()")
string(CONCAT CSLG_DWARF_OVERLAP_INCLUDE_UPSTREAM
    "static struct dwarf_data *\n"
    "build_dwarf_data (struct backtrace_state *state,\n")
string(CONCAT CSLG_DWARF_OVERLAP_INCLUDE_CORRECTED
    "/* The step that makes overlapping address ranges of compilation units\n"
    "   findable, in place of resolve_unit_addrs_overlap above (correction made\n"
    "   by call-stack-logger).  */\n"
    "#include \"${CMAKE_CURRENT_SOURCE_DIR}/cslg_unit_addrs_overlap.h\"\n"
    "\n"
    "static struct dwarf_data *\n"
    "build_dwarf_data (struct backtrace_state *state,\n")
set(CSLG_DWARF_OVERLAP_CALL_WHERE "The call of resolve_unit_addrs_overlap() in build_dwarf_data()")
string(CONCAT CSLG_DWARF_OVERLAP_CALL_UPSTREAM
    "  if (!resolve_unit_addrs_overlap (state, error_callback, data, &addrs_vec))\n")
string(CONCAT CSLG_DWARF_OVERLAP_CALL_CORRECTED
    "  if (!cslg_resolve_unit_addrs_overlap (state, base_address, error_callback,\n"
    "\t\t\t\t\tdata, &addrs_vec))\n")
# dwarf.c: what discarded sections leave in the debug information. When the
# linker drops a section (--gc-sections, or the copy of an inline function it
# did not keep), the function's entry, its address range and its rows of the
# line table stay in the file, with a fixed value where the section's address
# was: 0, or 1, -1 or -2 (the header says which linker writes which).
# libbacktrace reads them like the description of live code. In a
# position-independent file they then lie over the first bytes of the file's
# image, and a long discarded function reaches the program's code: a call site
# in a function of the same unit that runs got a line of the discarded
# function, in a program with complete debug information.
#
# The copy drops them where they are read. For ranges, the pinned
# add_ranges() is renamed, and cslg_discarded_sections.h, which the copy
# includes right behind it, defines add_ranges() anew: the pinned function with
# a filter in front of the caller's callback. That covers the ranges of units
# and of functions, in every form the three range readers know. For the line
# table, read_line_program() notes at each DW_LNE_set_address whether the
# sequence starts at one of those values, and adds no row until the sequence
# ends.
#
# The same filter drops a range that is empty or ends before it starts. An
# inlined function that the compiler optimized away has such a range, and in
# the sorted list of a function's inlined children it hid the inlined function
# around it from the search (the header explains).
set(CSLG_DWARF_RANGES_RENAME_WHERE "The definition of add_ranges()")
string(CONCAT CSLG_DWARF_RANGES_RENAME_UPSTREAM
    "static int\n"
    "add_ranges (struct backtrace_state *state,\n")
string(CONCAT CSLG_DWARF_RANGES_RENAME_CORRECTED
    "static int\n"
    "cslg_add_ranges_unfiltered (struct backtrace_state *state,\n")
set(CSLG_DWARF_RANGES_INCLUDE_WHERE "The comment in front of find_address_ranges(), behind add_ranges()")
string(CONCAT CSLG_DWARF_RANGES_INCLUDE_UPSTREAM
    "/* Find the address range covered by a compilation unit, reading from\n"
    "   UNIT_BUF and adding values to U.")
string(CONCAT CSLG_DWARF_RANGES_INCLUDE_CORRECTED
    "/* add_ranges() with a filter that drops the ranges discarded sections\n"
    "   left behind, and the check read_line_program() makes for the same\n"
    "   reason (correction made by call-stack-logger).  */\n"
    "#include \"${CMAKE_CURRENT_SOURCE_DIR}/cslg_discarded_sections.h\"\n"
    "\n"
    "/* Find the address range covered by a compilation unit, reading from\n"
    "   UNIT_BUF and adding values to U.")
set(CSLG_DWARF_LINES_STATE_WHERE "The start of read_line_program()")
string(CONCAT CSLG_DWARF_LINES_STATE_UPSTREAM
    "  unsigned int disc;\n"
    "\n"
    "  address = 0;\n"
    "  op_index = 0;\n"
    "  if (hdr->filenames_count > 1)\n")
string(CONCAT CSLG_DWARF_LINES_STATE_CORRECTED
    "  unsigned int disc;\n"
    "  /* Set while the sequence being read starts where a discarded section's\n"
    "     address was (correction made by call-stack-logger).  */\n"
    "  int cslg_discarded;\n"
    "\n"
    "  cslg_discarded = 0;\n"
    "  address = 0;\n"
    "  op_index = 0;\n"
    "  if (hdr->filenames_count > 1)\n")
set(CSLG_DWARF_LINES_SPECIAL_WHERE "The special opcode in read_line_program()")
string(CONCAT CSLG_DWARF_LINES_SPECIAL_UPSTREAM
    "\t  lineno += hdr->line_base + (int) (op % hdr->line_range);\n"
    "\t  add_line (state, ddata, address, filename, lineno, disc,\n"
    "\t\t    line_buf->error_callback, line_buf->data, vec);\n")
string(CONCAT CSLG_DWARF_LINES_SPECIAL_CORRECTED
    "\t  lineno += hdr->line_base + (int) (op % hdr->line_range);\n"
    "\t  if (!cslg_discarded)\n"
    "\t    add_line (state, ddata, address, filename, lineno, disc,\n"
    "\t\t      line_buf->error_callback, line_buf->data, vec);\n")
set(CSLG_DWARF_LINES_END_WHERE "DW_LNE_end_sequence in read_line_program()")
string(CONCAT CSLG_DWARF_LINES_END_UPSTREAM
    "\t      address = 0;\n"
    "\t      op_index = 0;\n"
    "\t      filename = reset_filename;\n")
string(CONCAT CSLG_DWARF_LINES_END_CORRECTED
    "\t      cslg_discarded = 0;\n"
    "\t      address = 0;\n"
    "\t      op_index = 0;\n"
    "\t      filename = reset_filename;\n")
set(CSLG_DWARF_LINES_ADDRESS_WHERE "DW_LNE_set_address in read_line_program()")
string(CONCAT CSLG_DWARF_LINES_ADDRESS_UPSTREAM
    "\t      address = read_address (line_buf, hdr->addrsize);\n"
    "\t      break;\n")
string(CONCAT CSLG_DWARF_LINES_ADDRESS_CORRECTED
    "\t      address = read_address (line_buf, hdr->addrsize);\n"
    "\t      cslg_discarded = cslg_is_discarded_section_address (address,\n"
    "\t\t\t\t\t\t\t\t  hdr->addrsize);\n"
    "\t      break;\n")
set(CSLG_DWARF_LINES_COPY_WHERE "DW_LNS_copy in read_line_program()")
string(CONCAT CSLG_DWARF_LINES_COPY_UPSTREAM
    "\t    case DW_LNS_copy:\n"
    "\t      add_line (state, ddata, address, filename, lineno, disc,\n"
    "\t\t\tline_buf->error_callback, line_buf->data, vec);\n")
string(CONCAT CSLG_DWARF_LINES_COPY_CORRECTED
    "\t    case DW_LNS_copy:\n"
    "\t      if (!cslg_discarded)\n"
    "\t\tadd_line (state, ddata, address, filename, lineno, disc,\n"
    "\t\t\t  line_buf->error_callback, line_buf->data, vec);\n")

# dwarf.c once more: a function's name behind two references. A function's
# entry that has no name of its own refers to another entry for it
# (DW_AT_abstract_origin: the entry of an inlined or out-of-line copy refers to
# the function's abstract entry). read_referenced_name() reads the name from
# the entry referred to, and from the declaration that one names with
# DW_AT_specification, but it did not go on when the entry referred to has a
# DW_AT_abstract_origin of its own. GCC writes such chains when it optimizes at
# link time (-flto): the entry of the code refers to the entry that the
# compilation wrote, and that one to the abstract entry. For a function with a
# linkage name the first hop has the name. For a constructor or destructor of a
# type with internal linkage it has none, so the function had no name in the
# debug information: backtrace_pcinfo() reported its file and line with no
# function. The copy follows DW_AT_abstract_origin there the way it follows
# DW_AT_specification.
set(CSLG_DWARF_ORIGIN_NAME_WHERE "read_referenced_name()")
string(CONCAT CSLG_DWARF_ORIGIN_NAME_UPSTREAM
    "\tcase DW_AT_specification:\n"
    "\t  /* Second name preference: override DW_AT_name, don't override\n"
    "\t     DW_AT_linkage_name.  */\n")
string(CONCAT CSLG_DWARF_ORIGIN_NAME_CORRECTED
    "\tcase DW_AT_abstract_origin:\n"
    "\tcase DW_AT_specification:\n"
    "\t  /* Second name preference: override DW_AT_name, don't override\n"
    "\t     DW_AT_linkage_name.  */\n")
set(CSLG_LIBBACKTRACE_DWARF_C "${cslg_libbacktrace_BINARY_DIR}/dwarf.c")
# For tests/unit/unit_ranges_hook.c, which includes the copy to reach the
# functions around that step.
set(CSLG_LIBBACKTRACE_CORRECTED_DWARF_C "${CSLG_LIBBACKTRACE_DWARF_C}"
    CACHE INTERNAL "the corrected copy of libbacktrace's dwarf.c that the library compiles")
string(CONCAT CSLG_DWARF_CHANGES
    "read_lnct() leaves a file name that is already a complete path as it is,\n"
    "   build_dwarf_data() resolves overlapping address ranges of compilation units with\n"
    "   cslg_resolve_unit_addrs_overlap(), which the copy includes, add_ranges() and\n"
    "   read_line_program() drop what sections the linker discarded left behind\n"
    "   (cslg_discarded_sections.h, included as well), and read_referenced_name() follows\n"
    "   a second DW_AT_abstract_origin to a function's name.")
cslg_write_corrected_copy(
    "${cslg_libbacktrace_SOURCE_DIR}/dwarf.c" "${CSLG_LIBBACKTRACE_DWARF_C}"
    "${CSLG_DWARF_CHANGES}"
    CSLG_DWARF_LNCT_JOIN CSLG_DWARF_OVERLAP_INCLUDE CSLG_DWARF_OVERLAP_CALL
    CSLG_DWARF_RANGES_RENAME CSLG_DWARF_RANGES_INCLUDE
    CSLG_DWARF_LINES_STATE CSLG_DWARF_LINES_SPECIAL CSLG_DWARF_LINES_END
    CSLG_DWARF_LINES_ADDRESS CSLG_DWARF_LINES_COPY CSLG_DWARF_ORIGIN_NAME)

# elf.c: the last bytes of a zlib stream. The inflater for compressed debug
# sections (-gz=zlib, and the "ZLIB" sections of older toolchains) keeps a bit
# buffer that elf_fetch_bits() refills with four bytes whenever fewer than 15
# bits are left, and the function gave up when fewer than four bytes of input
# remained. A valid stream gets there: the compressed data is followed by a
# four-byte checksum, and when the stream ends three bytes past a four-byte
# boundary of its address while the last code or codes are short (at most six
# bits with the padding of the last byte; the small tables of a small section),
# the buffer holds 14 bits or fewer with three bytes still unread. The section
# then stayed empty, and without a .debug_line_str or .debug_str section none
# of the file's DWARF data can be read: every call site inside the file lost
# its file and line. Whether a section meets the condition depends on its
# content, which includes the name of the build directory, so the same sources
# were read in one directory and not in another. The corrected copy takes the
# last one to three bytes one at a time and gives up only when that still
# leaves fewer than 15 bits, which a valid stream never does: the checksum
# alone is 32 bits. The zstd reader calls the same function for its table
# descriptions and gets the same correction.
#
# The second change belongs to the first. After a stored block the inflater
# moves its read pointer on to the next four-byte boundary, one byte at a time,
# without looking at the end of the input. A stream that is cut off right after
# such a block (a damaged file) made it read up to three bytes past the input.
# The refill used to stop some of these streams before they got there, and
# with the first change it lets them through, so the copy also stops that walk
# at the end of the input. A valid stream is not affected: its checksum
# follows the block.
#
# The copy has a name of its own, elf_corrected.c, because
# src/backtraceExtension.c finds it by #include: under the name elf.c, the
# order of the include directories would decide which of the two files is
# compiled.
set(CSLG_ELF_REFILL_WHERE "elf_fetch_bits()")
string(CONCAT CSLG_ELF_REFILL_UPSTREAM
    "  if (unlikely (pinend - pin < 4))\n"
    "    {\n"
    "      elf_uncompress_failed ();\n"
    "      return 0;\n"
    "    }\n"
    "\n"
    "#if defined(__BYTE_ORDER__)")
string(CONCAT CSLG_ELF_REFILL_CORRECTED
    "  if (unlikely (pinend - pin < 4))\n"
    "    {\n"
    "      /* Fewer than four bytes are left, so they cannot be read as one\n"
    "\t 32-bit word. Take them one at a time: a valid stream can still\n"
    "\t need them (correction made by call-stack-logger).  */\n"
    "      while (pin < pinend)\n"
    "\t{\n"
    "\t  val |= (uint64_t)*pin << bits;\n"
    "\t  bits += 8;\n"
    "\t  ++pin;\n"
    "\t}\n"
    "      if (unlikely (bits < 15))\n"
    "\t{\n"
    "\t  elf_uncompress_failed ();\n"
    "\t  return 0;\n"
    "\t}\n"
    "      *ppin = pin;\n"
    "      *pval = val;\n"
    "      *pbits = bits;\n"
    "      return 1;\n"
    "    }\n"
    "\n"
    "#if defined(__BYTE_ORDER__)")
set(CSLG_ELF_ALIGN_WHERE "The alignment after a stored block in elf_zlib_inflate()")
string(CONCAT CSLG_ELF_ALIGN_UPSTREAM
    "\t      /* Align PIN.  */\n"
    "\t      while ((((uintptr_t) pin) & 3) != 0)\n")
string(CONCAT CSLG_ELF_ALIGN_CORRECTED
    "\t      /* Align PIN, without reading past the end of the input\n"
    "\t\t (correction made by call-stack-logger).  */\n"
    "\t      while ((((uintptr_t) pin) & 3) != 0 && pin < pinend)\n")
set(CSLG_LIBBACKTRACE_CORRECTED_DIR "${cslg_libbacktrace_BINARY_DIR}/corrected")
file(MAKE_DIRECTORY "${CSLG_LIBBACKTRACE_CORRECTED_DIR}")
string(CONCAT CSLG_ELF_CHANGES
    "elf_fetch_bits() reads the last one to three bytes of its input one at a time,\n"
    "   and elf_zlib_inflate() does not read past its input after a stored block.")
cslg_write_corrected_copy(
    "${cslg_libbacktrace_SOURCE_DIR}/elf.c" "${CSLG_LIBBACKTRACE_CORRECTED_DIR}/elf_corrected.c"
    "${CSLG_ELF_CHANGES}"
    CSLG_ELF_REFILL CSLG_ELF_ALIGN)

add_library(cslg_libbacktrace STATIC
    ${cslg_libbacktrace_SOURCE_DIR}/atomic.c
    ${CSLG_LIBBACKTRACE_DWARF_C}
    ${cslg_libbacktrace_SOURCE_DIR}/fileline.c
    ${cslg_libbacktrace_SOURCE_DIR}/mmap.c
    ${cslg_libbacktrace_SOURCE_DIR}/mmapio.c
    ${cslg_libbacktrace_SOURCE_DIR}/posix.c
    ${cslg_libbacktrace_SOURCE_DIR}/sort.c
    ${cslg_libbacktrace_SOURCE_DIR}/state.c
    ${PROJECT_SOURCE_DIR}/src/backtraceExtension.c
)

# PUBLIC so that the resolver's own translation units find backtrace.h and the
# configuration headers; callstacklogger links this target PRIVATE, so neither
# directory reaches a consumer of the library.
target_include_directories(cslg_libbacktrace PUBLIC
    ${CMAKE_CURRENT_SOURCE_DIR}/config
    ${cslg_libbacktrace_SOURCE_DIR})
# Where src/backtraceExtension.c finds elf_corrected.c, and nothing else.
target_include_directories(cslg_libbacktrace PRIVATE ${CSLG_LIBBACKTRACE_CORRECTED_DIR})

# Hidden visibility keeps every backtrace_* symbol out of the dynamic symbol
# table of the user's executable — another libbacktrace in the same process
# (Boost.Stacktrace's, GCC's own in libgo/libphobos) must not bind to this
# copy or the other way round. A static link needs more: every function of
# this copy is also renamed with a cslg_vendored_ prefix
# (config/cslg_backtrace_rename.h, included by config.h), so a program that
# links another libbacktrace statically gets no second definition of
# backtrace_create_state & co. Warnings are silenced: the code is upstream's,
# compiled with a configuration upstream did not generate. -O2 in every build
# type: the symbolizer is third-party code nobody steps through, and the
# distribution's libbfd it replaced was an optimized build whatever the
# consumer's build type — unoptimized, the first lookups in an object took
# about twice as long (bench/).
set_target_properties(cslg_libbacktrace PROPERTIES
    C_STANDARD 11
    C_EXTENSIONS ON
    POSITION_INDEPENDENT_CODE ON
    C_VISIBILITY_PRESET hidden)
target_compile_options(cslg_libbacktrace PRIVATE -w -O2)
# Same 64-bit off_t as the library (see src/CMakeLists.txt): file offsets in
# the ELF reader are off_t.
target_compile_definitions(cslg_libbacktrace PRIVATE _FILE_OFFSET_BITS=64)
# Sanitized together with the library in the sanitizer builds; the flags stay
# PRIVATE to cslg targets, as everywhere else.
cslg_apply_sanitizers(cslg_libbacktrace)
