# Call Stack Logger - Project Guide

## Project Overview

Call Stack Logger is a C++ instrumentation framework that traces a program's flow of execution
at runtime by logging every function call. It leverages GCC/Clang's `-finstrument-functions`
compiler flag to automatically insert profiling hooks into every function entry and exit. The output is a
hierarchical call-stack tree written to `trace.out`, showing timestamps, function names, source
file locations, line numbers, and visual nesting depth.

**Author:** Tomasz Augustyn (t.augustyn@poczta.fm)
**Repository:** https://github.com/TomaszAugustyn/call-stack-logger
**Article:** https://dev.to/taugustyn/call-stack-logger-function-instrumentation-as-a-way-to-trace-programs-flow-of-execution-419a
**License:** Dual-licensed under GNU AGPLv3 (default) and commercial/closed-source (contact author)
**Language Standard:** C++17
**Target Platform:** Linux (relies on `/proc/self/cmdline`, `/proc/self/exe`, `/proc/self/maps`, `dladdr`; the symbolizer is libbacktrace, vendored)

## Architecture & How It Works

### Core Mechanism: GCC Function Instrumentation

The compiler flag `-finstrument-functions` causes GCC to inject calls to two special functions
at every function entry and exit:

- `__cyg_profile_func_enter(void *callee, void *caller)` - called on function entry
- `__cyg_profile_func_exit(void *callee, void *caller)` - called before function exit

Both receive raw `void*` pointers: `callee` is the address of the function being called,
`caller` is the instrumented function's own return address — both compilers emit the hook
call as `__cyg_profile_func_enter(fn, __builtin_return_address(0))`, so it points just past
the call instruction in the real caller. The framework resolves these addresses into
human-readable function names, source filenames, and line numbers.

### Symbol Resolution Pipeline

Address resolution happens in stages (implemented in `src/callStack.cpp`):

1. **`dladdr1()`** (from `<dlfcn.h>`, with `RTLD_DL_LINKMAP`) - Retrieves basic
   symbol info from the dynamic linker: the shared object base address
   (`dli_fbase`, the map start), the symbol name (`dli_sname`) and the object's
   `link_map`, whose `l_addr` is the LOAD BIAS the loader applied to the file
   (0 for a non-PIE executable, the map start for a PIE or a shared object).
   `dli_sname` is null for every callee without a dynamic symbol — `static`
   functions, anonymous-namespace functions, lambdas (their `operator()`), local
   classes. Such callees are NOT dropped: stage 2 names them from the symbol
   table / DWARF, and the per-address name cache makes that a one-time cost per
   callee.

2. **libbacktrace** (BSD-3-Clause, vendored under `third_party/libbacktrace`,
   pinned to one commit, see `THIRD_PARTY.md`) - Reads the ELF symbol table and
   the DWARF debug information (versions 2 to 5, zlib- and zstd-compressed
   sections, separate debug files through `.gnu_debuglink` and build IDs,
   MiniDebugInfo). Every object file gets a threaded STATE OF ITS OWN, created
   and registered ONCE, at first sight of an address inside it, through
   `cslg_backtrace_create_state()` and `cslg_backtrace_add_file(state, path,
   load_bias)` in `src/backtraceExtension.c`. After that, `backtrace_pcinfo()`
   and `backtrace_syminfo()` on that state take RUNTIME addresses as they are.
   The per-object cache `objects()` (keyed by `dli_fbase`) holds each object's
   state and whether it brought a symbol table and DWARF;
   `object_load_failed()` is the negative cache. One state for the whole
   process was the first design and broke after `dlclose()` + `dlopen()`:
   libbacktrace keeps every registered module in one chain and answers with
   the first match, so a library loaded into part of an unloaded one's
   address range (a smaller library lands at the top of the freed hole, at a
   different base) got the unloaded library's names and lines, where libbfd,
   with one handle per object, named it right. Per-object states also spare
   each cold lookup the walk over every module. Pinned by
   `DlopenReloadTest.LibraryLoadedIntoAnUnloadedOnesRangeIsNamedAfterItself`.
   Why the public API alone was not enough: `backtrace_create_state(filename, …)`
   treats `filename` as THE EXECUTABLE and discovers every other module once,
   on the first lookup, through `dl_iterate_phdr`, re-opening each by the name
   the loader has for it. A plugin opened by a relative path and then `chdir`ed
   away from cannot be re-opened by that name (`DlopenPluginTest`), a library
   `dlopen()`ed after the first lookup is unknown to the state, and a PIE or a
   plugin given as `filename` is not registered at its own base. The extension
   therefore includes libbacktrace's `elf.c` (compiled in its place; what it
   includes is the corrected copy `elf_corrected.c`, see "The corrections")
   to call the internal `elf_add()` — the per-file registration behind both the
   executable path and the `dl_iterate_phdr` callback — with `exe = 0` and the
   given base, then installs the chain walkers (`elf_syminfo`, the DWARF
   `fileline_fn`) in the state the way `backtrace_initialize()` does. The state
   is created with the two "nothing known" handlers pre-installed, so the lazy
   executable discovery never runs. The dependency is on `elf_add()`'s
   signature; the pinned copy never changes under us, and a later update that
   changes it fails to compile instead of misbehaving. The cleaner route is a
   public `backtrace_add_module()` upstream (a proposal is in the hand-over of
   the change). Every file `elf.c` opens — the object file, a separate debug
   file, a dwz alt file — goes through the extension's `cslg_open_checked()`
   (a macro renames `backtrace_open` while `elf.c` is included), which differs
   from libbacktrace's open in three ways. (1) A RELATIVE name is taken
   relative to the directory of the file opened last, never to the current
   directory. Relative names come only from the `.gnu_debugaltlink` of a
   separate debug file, which libbacktrace registers under the name "", and
   such a link is relative to the debug file's own directory, as gdb reads it
   (Fedora's read `../../.dwz/<package>`). libbacktrace looked it up from the
   current directory and found nothing — the inline chains then lacked every
   inlined function whose DWARF dwz had moved to the alt file — or a file
   someone had put there. (2) Only regular files are opened, with
   `O_NONBLOCK`: opening a FIFO for reading waits for a writer, so a FIFO
   under the name of a debug file hung the program with the resolver's mutex
   held (libbfd hung the same way). (3) Every file passes the LAYOUT CHECK:
   libbacktrace maps file ranges with `mmap` and never compares them with the
   file size, so the section headers of a half-copied plugin or alt file would
   be mapped beyond EOF and fault with SIGBUS on first read (the loader itself
   only needs the PT_LOAD segments, so such a plugin still `dlopen()`s); the
   check also refuses the indexes `elf_add()` follows without a bounds check
   (`e_shstrndx`, a symbol table's `sh_link`) and notes larger than their
   section (`elf_add()`'s size test for the build-ID note is the wrong way
   round, so it read the "build ID" far beyond the note). A refused file counts
   as missing: an object file becomes `<could not open object file>`, a debug
   or alt file is skipped. A file truncated or rewritten in place AFTER the
   check, while its views are mapped, can still fault, as it could with libbfd
   (and as the loader's own mappings of a plugin do). Pinned by the
   `DamagedObjectTest` cases for a truncated plugin, an out-of-range
   `e_shstrndx`, an oversized build-ID note, a truncated alt file, and FIFOs
   under the debug file's and the alt file's names. When `elf_add()`
   fails AFTER it registered the file's symbol table — the DWARF data is in an
   unknown version, damaged, or in an unreadable separate debug file — the
   extension keeps the file as a symbols-only object (`has_dwarf` false: names
   from the symbol table, `:???` for lines) instead of rejecting it; libbfd
   offered the same. Pinned by `DamagedObjectTest.UnreadableDwarfKeepsTheSymbolNames`
   (a copy of the plugin whose first `.debug_info` unit claims version 99).
   The file to register comes from `object_file_path()`: `/proc/self/exe` for
   the main executable (`dli_fname` is argv[0] there, which is no valid path
   for a PATH-found binary; libbacktrace resolves the symlink itself when it
   looks for a separate debug file next to the executable), otherwise the
   absolute path of the mapping containing `dli_fbase` read from
   `/proc/self/maps` (one parse per new object, under the mutex), falling back
   to `dli_fname` verbatim. The maps lookup is load-bearing: `dli_fname` is the
   exact string the object was loaded by — for `dlopen("./plugin.so")` a
   relative path — and the registration happens lazily at first sight of an
   address, possibly after the program `chdir()`ed, where that string names an
   unrelated file (symbol names and lines from the wrong object) or nothing
   (`<could not open object file>`). The kernel records the absolute path at
   mmap time, so maps is immune to chdir. `/proc/self/map_files/<range>` would
   be the cleaner source but opening it needs `CAP_SYS_ADMIN` /
   checkpoint-restore rights (EPERM for a normal user). A since-deleted
   object's mapping carries a ` (deleted)` suffix (`DELETED_MAPPING_SUFFIX`);
   such a path is refused outright and the object negative-cached, because a
   file may have been created under that very name (or a rebuilt one at the old
   path) — opening it would read symbols and lines from the wrong file. When no
   file-backed mapping contains the object (the vdso; `/proc` not mounted),
   `dli_fname` is used only if it is ABSOLUTE: the vdso's is the bare name
   `linux-vdso.so.1`, which an open() looks up in the current directory. Pinned
   by `DlopenPluginTest.RelativeDlopenPathResolvesAfterChdir`,
   `DamagedObjectTest.DeletedPluginFileIsReportedNotRead`,
   `DamagedObjectTest.FilePlantedUnderTheDeletedMappingsNameIsNotRead` and
   `DamagedObjectTest.VdsoIsNotLookedUpInTheCurrentDirectory`.
   **The corrections to libbacktrace** (`third_party/libbacktrace/CMakeLists.txt`).
   Two files are compiled from copies that configure writes into the build tree
   (`cslg_write_corrected_copy()`: reads the pinned file, replaces each text,
   FATAL_ERROR unless it occurs exactly once, puts a note in front that says it
   is a changed copy, writes the copy only when its content differs; the texts
   are passed by variable name, since C code has `;` in it). The
   downloaded tree stays untouched and its SHA-256 check stays as it is; the
   copies lie under `_deps/`, so the coverage filter drops them like the rest.
   libbacktrace's own repository had none of the corrections on 9 December 2026
   (its head was still the pinned commit).
   (1) `read_lnct()` in `dwarf.c`, the reader of DWARF 5 line tables, joins a file
   entry's directory and path without looking whether the path is already
   complete; the reader for DWARF 2 to 4 in the same file checks
   `IS_ABSOLUTE_PATH`. Clang lists a unit's main source file by its complete
   path under directory 0, the compilation directory, whenever the two share no
   directory but the root (its `CGDebugInfo` strips a common prefix otherwise,
   which is why a build directory inside the source tree never showed it), so
   every call site in such a `.cpp` file read
   `<build directory>//<complete source path>`. The copy,
   `_deps/cslg_libbacktrace-build/dwarf.c`, is compiled in place of the
   original.
   NOT corrected: neither reader makes a RELATIVE directory entry absolute, so a
   source compiled by a relative path keeps a relative call site with GCC and a
   header found through a relative include directory with both (CMake passes
   complete paths). libbfd made such paths complete (`addr2line` 2.46 on the
   same binary), so a program compiled by relative paths, with a hand-written
   Makefile say, printed complete call sites with the releases before v1.0 and
   prints relative ones since. Pinned by `RemappedSourcePathTest` (the traced program
   compiled with `-fdebug-prefix-map`, so that its source shares only the root
   with any build directory). `IntegrationTest.CallSitesNameTheSourceFileItself`
   checks the same on the default program, where the defect shows only in a
   layout whose source and build directories share nothing but the root.
   (2) `elf_fetch_bits()` in `elf.c` refills the bit buffer of the zlib inflater
   (and of the zstd reader's table descriptions) with four bytes whenever fewer
   than 15 bits are left, and gave up when fewer than four bytes of input
   remained. A valid zlib stream gets there. The packed data is followed by a
   four-byte Adler-32 checksum, and the inflater reads at four-byte boundaries
   of the stream's ADDRESS. When the stream ends three bytes past such a
   boundary, the buffer holds one byte of the checksum plus what is left of the
   data; when the next code is due and that is 14 bits or fewer (the remaining
   codes and the padding of the last byte take 6 bits or fewer: the short codes
   of a small section's small tables), the refill failed with three bytes
   unread. `elf_uncompress_chdr()` then leaves the section empty, and without
   `.debug_line_str` or `.debug_str` none of the file's DWARF data can be read
   ("DW_FORM_line_strp out of range"): every call site inside the file read
   `function:???`. Whether a section meets the condition depends on its content,
   which includes the build directory's path:
   `CompressedDebugSectionsTest.ZlibCompressedLinesResolve` failed in the
   compose services `sanitize-asan` and `sanitize-tsan` (build directories
   `build-asan` and `build-tsan`) and passed in the other eight that run it.
   Of 20,000 random
   valid streams, compared with zlib under ASan and UBSan, the pinned inflater
   rejected 2,210 at that one position and none at the other three, and the
   corrected one none. The copy takes the last one to three bytes one at a time
   and fails only when that still leaves fewer than 15 bits, which a valid
   stream never does (the checksum alone is 32 bits). The function's contract,
   15 bits on success, is unchanged.
   (3) A second change in the same reader, which the first one made necessary.
   After a stored block `elf_zlib_inflate()` walks its read pointer on to the
   next four-byte boundary without looking at the end of the input, so a stream
   that is cut off right after such a block (what zlib writes at a flush: a
   damaged file) made it read up to three bytes past the input. The pinned
   refill stopped such a stream before the walk when it ended three bytes past
   a boundary, and let it through at one and two bytes past; with (2) all three
   got through. The copy stops the walk at the end of the input. A valid stream
   is not affected, its checksum follows the block. Inside the library the read
   could not fault (it stays inside the four-byte word, and the input is a view
   of a mapped file), but a sanitizer build of the unit tests reports it.
   The copy is written as
   `_deps/cslg_libbacktrace-build/corrected/elf_corrected.c`, under a name of
   its own: `src/backtraceExtension.c` finds it by `#include`, and under the
   name `elf.c` the order of the include directories would decide which of the
   two files is compiled. That directory is a PRIVATE include directory of
   `cslg_libbacktrace`. Pinned by `ZlibInflateTest` (unit tests, through
   libbacktrace's own test entry point `backtrace_uncompress_zdebug()`).
   (4) `resolve_unit_addrs_overlap()` in `dwarf.c`, which prepares the list of
   all compilation units' address ranges for the search. `dwarf_lookup_pc()`
   finds an address's unit with `bsearch` in ONE list of every unit's ranges,
   sorted by start address and, among equal starts, the longer range first. It
   takes the last entry that starts at or before the address; when that entry
   ends before the address it looks on only among the entries with the same
   start, and then gives up. That is enough as long as no range lies inside
   another. Ranges do lie inside each other in any program whose source files
   share a template or an inline function: every file's unit compiles a copy,
   the linker keeps one, and where a discarded copy has the kept one's size GNU
   ld points that unit's range list and line table at the kept copy (otherwise
   at address 0). Several units then list the same range. A unit's adjacent
   ranges are also merged into one when they are read (`add_unit_addr()`), and
   GCC at -O0 puts functions back to back, so one unit has the range of the
   shared function alone, another that function and its neighbours as one
   range, and the unit whose copies were kept one range over all of them: the
   ranges nest in several levels. For nested ranges upstream has a pass that
   inserts, behind a nested range, a "fill" entry for the rest of the range
   around it (added for its issue 137). The pass misses three layouts.
   (a) Behind a nested range that has ranges nested inside it in turn there is
   no fill: the gap is looked at before the function calls itself for the
   ranges inside, and not after it returns. (b) When the list ends inside a
   nested range, the inner call returns without moving the caller's read and
   write positions; the caller walks the same entries again and writes over the
   fills. (c) The check that decides whether the pass runs at all only sees a
   range that starts AFTER the range around it; where the only nested ranges
   start at the same address as the longer one, nothing is done. An address in
   such a place is not found, and `backtrace_pcinfo()` reports no file, line 0
   and no function: the call site reads `function:???` with a name from the
   symbol table, although the debug information has the file and the line.
   Clang aligns functions to 16 bytes, and so does GCC at -O2, so a unit's
   ranges rarely merge there, and optimized builds inline most shared
   functions: both were hardly affected.
   The copy calls `cslg_resolve_unit_addrs_overlap()` instead, from
   `third_party/libbacktrace/cslg_unit_addrs_overlap.h`, a project file that the
   copy includes by its complete path in front of `build_dwarf_data()` (it is a
   function and not a line or two, and it needs `dwarf.c`'s private types).
   Upstream's two functions stay in the copy, unused. It goes through the
   sorted list once with a stack of the ranges that have started, the latest
   on top: behind the ranges of one start address, the stretch up to the next
   start address gets entries from the stack, the range that started last
   first, each up to where it ends. Afterwards, for every address that some
   range covers, the last entry starting at or before it covers it, whatever
   the shape of the overlap (nested, nested several times, starting together,
   ending together, overlapping in part); where ranges nest, the unit chosen
   is the innermost, as upstream chose. A first attempt that repaired the three
   cases in upstream's function was wrong for ranges that overlap in part: it
   hid a range upstream found, which the random layouts of the unit test
   showed.
   Not every entry is a range of code, which is why the function gets the
   file's load address. (i) A section the linker discarded (`--gc-sections`,
   or a copy of an inline function it did not keep and could not point at the
   kept one, because the sizes differ) leaves a range that starts at a fixed
   value: 0, 1, -1 or -2 (correction (5) says which linker writes which).
   libbacktrace adds the load address like to any other, so in a
   position-independent file the range lies over the first bytes of the image.
   Taken for a range that "started earlier and has not ended", it would fill
   every stretch that no unit describes (code compiled without `-g`,
   assembler, the C runtime's start files) with the discarded function's unit,
   and the trace would show a file, a line and a NAME that are not in the
   program. The first version of the function did that, and in more files
   than upstream: its check for "is there an overlap at all" is true as soon
   as two sections of different length were discarded. The independent review
   found it (`on_event()  (called from: gc_unused.cpp:75)` where the code
   before printed `run_callback(void (*)()):???`). It takes a
   position-independent file, which Ubuntu's compilers build by default and
   Fedora's do not, a discarded function that is longer than the distance from
   the file's start to the code, and code that no unit describes; no program
   of the suite had all three, so every run had passed. Such a range now stays where it
   is, as upstream leaves it, does not count as an overlap, and is never a
   source for an inserted entry. It is not taken out there, because
   `add_unit_addr()` may have merged a real range into it that happened to
   start where it ends, and the entry does not say. (ii) A range that ends at
   or before its start covers nothing and would break the pass; such entries
   are taken out first.
   Since correction (5) no range of a discarded section gets as far as this
   function in the library: they are dropped where they are read, before
   anything is merged. The function keeps its own check (one comparison per
   range), so it stays right on its own, which is how `UnitRangesTest` calls
   it and how it was proposed to libbacktrace.
   Measured on the reference host (GCC 16.2, Debug builds) with a scanner that
   asks the old and the new libbacktrace and binutils' `addr2line` about the
   last byte of every call instruction of a binary, the address the tracer
   looks up for a call site. Of the call sites `addr2line` has a line for,
   libbacktrace found none for 1,780 of 23,208 in a small service on spdlog,
   916 of 17,786, 265 of 13,009 and 284 of 6,015 in yaml-cpp's tools `parse`,
   `read` and `sandbox`, and 1,291 of 30,741 in spdlog's example: 4,536 of
   90,759 (5.0 %). In the 60 binaries of this project's own Debug build it was
   817 of 232,455, in ten of them. With the correction every one is found,
   none with another line than `addr2line` gives, and no answer of the old
   code changed. In the traces that showed it, 5,201 of the service's 61,657
   call lines and 15,231 of the 136,106 of a run of yaml-cpp's `parse` had lost
   their call site; what is left in each is the one line of `main`, called
   from libc. The same programs at RelWithDebInfo lost almost none (2 of
   31,137 call sites in `parse` built by Clang, none built by GCC).
   Pinned by `UnitRangesTest` (unit tests, through `dwarf.c`'s own functions),
   by `SharedInlineFunctionsTest` and by `DiscardedSectionTest`.
   (5) `add_ranges()` and `read_line_program()` in `dwarf.c`: what a discarded
   section leaves in the debug information. When the linker drops a section
   (`--gc-sections`, or a copy of an inline function it did not keep and could
   not point at the kept one), the function's entry with its address range,
   the range in its unit's list and the function's rows of the unit's line
   table all stay in the file, with a fixed value where the section's address
   was. Measured with GNU ld 2.46 and its gold and with lld 22: all three write
   0, in the range lists of DWARF 5, in a function's own entry and in the line
   table; GNU ld and lld write 1 at both ends of an entry of DWARF 4's
   `.debug_ranges`, so that range is empty, where gold writes 0 and the length;
   and lld writes -1 when it is told to (`-z dead-reloc-in-nonalloc`), from
   which the addresses of the rows wrap around to small ones. -2 is what
   certain versions of lld wrote, by gdb's account. libbacktrace read all of
   it like the description of live code and added the load address. In a
   position-independent file the
   result lies over the first bytes of the image, and a long discarded
   function reaches the program's code. Three things followed. The rows of the
   discarded function are sorted between the rows of a live function of the
   same unit, and `line_search()` takes the last row at or before an address:
   a call site in the live function got a line of the discarded one, in a
   program with complete debug information. The function's range sat among the
   unit's functions. And the unit's range answered for addresses in front of
   every described range (what (4) left open). The review that found it used a
   unit with a 60 KB function that nothing calls and a function with six calls:
   14 of 24 call sites wrong in four builds with GNU ld; built twelve ways
   (GCC and Clang, with and without optimization, GNU ld, gold and lld) 28 of
   72, in ten of the twelve builds. With the correction none.
   The copy drops such entries where they are read. For ranges there is one
   place through which the ranges of every unit and every function pass, in
   every form the three range readers know: `add_ranges()`. The pinned function
   is renamed to `cslg_add_ranges_unfiltered()` by one text replacement, and
   `third_party/libbacktrace/cslg_discarded_sections.h`, which the copy includes
   right behind it, defines `add_ranges()` anew: the pinned function with
   `cslg_add_range_of_code()` in front of the caller's callback, which passes a
   range on unless `cslg_starts_at_discarded_section()` says that its start,
   minus the load address, is one of the four values. For the line table,
   `read_line_program()` gets a flag that is set at every `DW_LNE_set_address`
   (`cslg_is_discarded_section_address()`, which knows the width of an
   address), cleared at `DW_LNE_end_sequence`, and asked before each of the two
   calls of `add_line()`: five text replacements. gdb's reader of the line
   table skips a sequence that starts at 0, -1 or -2 the same way (its
   `check_line_address`). Both filters rest on one fact: no code of a linked
   program or shared library starts at address 0 or 1 of its file. In a
   position-independent file the ELF header lies there, and a file linked to a
   fixed address starts far above it. Cost: one comparison per range and per
   `DW_LNE_set_address`, and the rows and ranges of discarded functions are no
   longer kept in memory.
   What each filter does for an answer. The rows are what a program sees:
   without the filter for them the running function's calls name lines of the
   discarded one. The filter for ranges cannot be seen from outside in any
   program tried; a second independent review switched it off, and only its
   unit test failed. The reason: the check of (4) keeps a left-over range from
   filling a gap, so it can answer only for an address in front of every
   described range, and with the rows gone the lookup finds the unit there
   and then no row, which reads as "nothing known". The filter is there so
   that the lists hold ranges of code only. A range of code that starts where
   a left-over range ends can then no longer be merged into it by
   `add_unit_addr()`, which the check of (4) could not undo.
   One answer changed that no discarded section had given. `add_unit_addr()`
   merges a unit's range into the one before it when it starts at that range's
   end or one byte behind it. A left-over range between two such ranges in a
   unit's list used to keep them apart. They are merged now, as they always
   were where nothing stood between them, and the one padding byte between the
   two functions gets the last line of the first one, and no function, where
   it had nothing: 1,266 bytes among the 67.2 million addresses of 348 files
   that the review asked about, none of them a call site or a function's entry.
   And one kind of address lost an answer that it had by accident. Where no
   row of a unit lies at or before an address, libbacktrace reports the unit's
   file with line 0 and does not look for the function. A left-over row sat at
   the start of the file's image, so in a unit that had one, EVERY address had
   "a row before it": the answer was the right function with a line of a
   discarded one. Without those rows, the addresses in front of a unit's first
   row get no function and no line, as they always did in a unit without
   left-over rows. Those are the first bytes of a unit's unlikely code, which
   the linker puts in front of its other code, where they have no line of their
   own: the cleanup that calls the exit hook while an exception unwinds, and,
   with GCC 13, the entry of a catch-all handler. A third independent review
   counted 1,376 such addresses in a traced yaml-cpp `parse` built by GCC at
   -O2. The tracer looks an address of that kind up in one place, the site of a
   catch, and there it showed: on Ubuntu 24.04 (GCC 13.3) the catch line of
   such a handler read `caught at: function:???` where it had named the line,
   through the check for a leaked row in `resolve_event_site_location()`, which
   the left-over row had set off. That function now handles the case itself
   (see `resolve_site()` under "Key Source Files"), for units with and without
   left-over rows. What is still lost there is the function for the rule at a
   catch, which then does nothing; with GCC, whose exit hooks run while an
   exception unwinds, it has nothing to do there but after a `longjmp`.
   NOT covered: a range given as an offset from a base address
   (`DW_RLE_offset_pair`) whose BASE is a discarded section's. Its start is
   then small but not one of the four values. None of the programs tried had
   one for a unit or a function: with `-ffunction-sections`, which
   `--gc-sections` needs to drop single functions, every function section has
   a range of its own that starts at the section's address. And gold writes
   some left-over entries with their addend, so that they start at a small
   value that is none of the four. In one build of the review (GCC at -O2
   without function sections, linked by gold, position-independent) 382
   addresses in the area of the file's headers, none of them code, got an
   answer from such an entry, before and after.
   A note for whoever measures this again: binutils' `addr2line` and
   `llvm-addr2line` read GNU ld's left-over entries in a position-independent
   file the way libbacktrace did, and give a discarded function's line for live
   code. Of the tools at hand only gdb agrees with the corrected reader there.
   Pinned by `DiscardedSectionsTest` (unit tests: a made-up range through
   `add_ranges()`, made-up line number programs through `read_line_program()`)
   and by `DiscardedSectionTest.RunningFunctionKeepsItsLinesBesideADiscardedOneOfItsUnit`
   (the rows; the filter for ranges has its unit test alone).
   (6) The filter of `add_ranges()` also drops a range that covers no address:
   one that is empty, or that ends before it starts.
   `report_inlined_functions()` finds the function inlined at an address in a
   function's list of inlined children, sorted by start address, the way the
   units are searched: it takes the last entry that starts at or before the
   address, looks at earlier ones only when they have the same start, and
   gives up when none of them covers the address. GCC describes a function
   that it inlined and then optimized away entirely (a constructor that only
   stores a number) as an inlined function whose range ends where it starts.
   Such an entry covers nothing. But where it lies inside the range of another
   inlined function, it is the last entry at or before every address behind
   it, and the search stopped there: for the rest of the other function's
   range no inlined function was reported, and a call site in it was said to
   lie in the function around both, with the right file and line. The tracer
   takes that function for the calling frame's parent (the parent rule under
   "Inline chains"), so it reclaimed the record of the inlined function while
   it ran: the callee was drawn beside it, and with LOG_EXCEPTIONS its line
   read `[~ unwound ] ~_`. Dropped where it is read, the entry hides nothing.
   How often: counted as the call sites whose innermost function changes with
   the correction, in traced programs built by GCC at RelWithDebInfo: 43 of
   15,961 in yaml-cpp's `parse` (37 in inlined functions of the standard
   library, 4 in a function of yaml-cpp that is inlined into another one, 2 in
   the tracer's own copy of libbacktrace) and 20 of 22,150 in spdlog's example
   (18 and 2, none in spdlog's own functions). None in the same programs built
   by Clang, none in `parse` built by GCC without optimization, and no call
   site got another file or line. The traces of those programs did not change:
   with GCC the standard library's functions have no records, and none of the
   runs made a traced call from one of the four places. A unit's empty
   range was taken out before already, by the function of (4). The second
   independent review found this through a generated program in which the
   function around both happened to have the inlined function's base name.
   Pinned by `DiscardedSectionsTest.RangeThatCoversNothingIsDropped` and by
   `EmptyRangeTest` / `EmptyRangeMarksTest`.
   (7) `read_referenced_name()`: a function's name behind two references. An
   entry of the debug information that has no name of its own refers to the
   entry that has it with `DW_AT_abstract_origin` (an inlined or out-of-line
   copy refers to the function's abstract entry). `read_referenced_name()`
   reads the name from the entry referred to and, through
   `DW_AT_specification`, from the declaration that one names. It did not go
   on when the entry referred to has a `DW_AT_abstract_origin` of its own. GCC
   writes such chains when it optimizes at link time (`-flto`): the entry of
   the code, in the unit the link step writes, refers to the entry of the same
   function in the unit the compilation wrote, and that one refers to the
   abstract entry, whose declaration has the name. For a function with a
   linkage name the entry in between carries it. A constructor or destructor
   of a type with internal linkage has none (GCC writes no linkage name for
   it), so its out-of-line code had no name: `backtrace_pcinfo()` reported its
   file and line with no function, where `llvm-dwarfdump` prints the name. The
   tracer then named the frame's record from the symbol table and had no
   function for the call sites and catch sites inside that code. The parent
   rule and the rule at a catch knew nothing there, and a function that was
   inlined into such a constructor and left by `longjmp` kept its record until
   the constructor returned (the driver below: the constructor's next call one
   level too deep). The copy follows `DW_AT_abstract_origin` there the way it
   follows `DW_AT_specification`: one text replacement, a second `case`. The
   recursion is the one the function had for `DW_AT_specification` already; a
   chain that refers back to itself, in a damaged file, would not end, there
   as here. A third independent review found it. Its check of twenty builds of
   one source found code without a name only with `g++ -O2 -flto`: the
   constructor and the destructor of a type in an anonymous namespace, and
   `std::function`'s constructor for a local lambda; none in yaml-cpp built
   that way. Pinned by `LtoOriginTest` (GCC only).
   Seen by an independent review on the way and NOT corrected, all in the
   pinned code as much as in the copy: the zstd reader mis-reads some valid
   frames with very few distinct byte values at some alignments (wrong output,
   a rejection or a write out of bounds; none among 10,038 frames made from
   real debug sections), two damaged zstd frames out of 49,490 kept it busy for
   more than 15 seconds, and a three-byte zlib stream with an unpacked size of
   zero makes the checksum test read one byte before the input.
   **The load-bias rule:** the base handed to `elf_add()` is `link_map::l_addr`,
   never `dli_fbase`. The two coincide for PIEs and shared objects and differ
   for a non-PIE executable (bias 0, map start 0x400000), where every lookup
   with `dli_fbase` would miss. Pinned by `PieTest`.
   **What libbacktrace reports, and the mapping onto libbfd's answers (the
   resolver of releases before v1.0)**
   (`look_up()` + `function_name_of()`): `backtrace_pcinfo` calls back once per
   function containing the address, innermost first (an inlined copy, then
   each function it was inlined into; each entry's file:line is the position
   inside that function — for the outer ones the call site of the inner one),
   which is exactly the order `bfd_find_nearest_line` + `bfd_find_inliner_info`
   gave. It has NO symbol-table fallback of its own: with a compilation unit
   but no line row it reports the unit's file with line 0 and no function; with
   no function it reports a null name; for an address no registered file
   describes it reports null everything (no error); with no DWARF in any
   registered file it reports the error "no debug info" (errnum -1). All of
   these mean "no information", never an error. The name is then chosen as
   BFD chose it: a DWARF linkage name (`_Z...`) is final; otherwise the symbol
   table's name (`backtrace_syminfo`, the FUNC/OBJECT symbol whose range
   contains the address, from `.symtab` or, without one, `.dynsym`) wins —
   that is what gives GCC's static functions, anonymous-namespace functions
   and lambdas their parameter lists (`file_static_func(int)`; DWARF has only
   `file_static_func`) — unless it merely repeats the DWARF name or adds a
   clone suffix (`foo.cold`, `foo.constprop.0`), where the DWARF name stays as
   BFD kept it for languages without mangling. A location needs a file AND a
   non-zero line; otherwise the frame degrades to the function name with
   `:???`, then to the dynamic symbol's name, then to `<unknown function>`.
   Nothing in the file names the address and no dynamic symbol → the callee is
   not loggable (dropped), as with libbfd. Texts libbfd-era releases printed and
   v1.0 no longer does: `<bfd_error>`,
   `name <bfd_error>`, `<no sections in object file>`, `<not sectioned
   address>`. Where libbacktrace's symbol search differs from BFD's raw walk:
   it only knows FUNC/OBJECT symbols with a size (a zero-size assembler label
   is not found; BFD treated it as one byte), it ignores STT_FILE symbols (BFD
   used them as the "file" of a static function without DWARF, so such a
   frame read `file.cpp:???` with libbfd and reads `func:???` with libbacktrace, which is what
   the README always said), and it reads `.dynsym` when `.symtab` is absent
   (BFD did not, hence the vanished ` <bfd_error>` suffix on names taken from
   the dynamic symbol table) and MiniDebugInfo (`.gnu_debugdata`; libstdc++'s
   local functions get names on Fedora).

3. **`abi::__cxa_demangle()`** (from `<cxxabi.h>`) - Converts GCC-mangled C++ symbol names
   (e.g., `_ZN1A3fooEv`) into human-readable form (e.g., `A::foo()`). A function's name
   is given to it only when the demangler reads it as a name (`is_mangled_name()`,
   used by `demangle_function_name()`): a C++ name (`_Z...`) or the old name of a
   file's global constructors or destructors (`_GLOBAL__I_<x>`, "global constructors
   keyed to <x>"; Clang still names a static initializer with a priority so). Those
   are the two tests libstdc++'s demangler makes, and it reads every other text as the
   mangling of a TYPE: a C function named `f`, `i`, `Ss` or `Pi` used to be printed
   "float", "int", "std::string" and "int*", and GCC's bare DWARF name of a static
   function `f` was the base name "float" in the frame rules. Every other name is now
   taken as it is. The names of exception types, which are such manglings, keep the
   full demangler (`demangle_symbol()`).

Results are **memoized per address**: `resolve_no_unwind()` consults two hash maps
(callee address → demangled name, call-site address → file:line, both in
`callStack.h`) before running the stages above, so the full dladdr + lookup +
demangle pipeline executes only on first sight of each address. In front of the
two maps the hooks use, each thread keeps a direct-mapped cache (`FrontCache` in
`frontCache.h`; `addressResolver::t_name_front` / `t_location_front`, 1024 slots
per map, 32 KB per thread in TLS) of pointers to the maps' nodes: a repeat call
whose callee and call site this thread has seen hits both without taking the
mutex at all; a miss, or a slot another address took, goes to the shared maps
under the mutex and refills the slot. The front caches need no synchronization
because the shared maps are leaked, node-based and never erased from or
modified — a node pointer lives as long as the process, which is what
`ResolvedFrameView` relies on already — and the arrays are plain data:
zero-initialized, never destroyed, so no constructor runs too late and no
destructor too early. They exist because the mutex, held for two hash lookups
on the warm path, became a lock convoy from four threads up (`std::mutex`
sleeps as soon as it finds the lock taken): measured on the reference host, the
cost per traced call rose from 3.3 µs with one thread to 5.3 µs with eight
(450,000 voluntary context switches per 2.4 million calls), and a first lookup
in a large library (about 20 ms) stalled every other thread's warm calls for as
long; with the front caches the cost is 3.0 µs at one, four and eight threads,
and 10 % below the locked lookup on one thread. A sweep over more distinct
addresses than slots (the benchmark's 4,000) misses them and pays the locked
lookup as before, plus one compare. `frame_name_cache()` (the API) has no front
cache: a captured stack is resolved once per frame. On a miss, `dladdr1()` runs with
`s_resolver_mutex` RELEASED and only the libbacktrace work plus the cache
insertion re-take it. This is a lock-order rule, not a micro-optimization:
glibc's `_dl_addr` takes the loader lock (`dl_load_lock`), and `dlopen()` holds
that lock while it runs the loaded object's constructors — the static
initializer of an instrumented plugin fires the enter hook on the `dlopen()`
thread, and that hook takes `s_resolver_mutex`. Calling `dladdr()` with the
mutex held deadlocked exactly that way (thread A: mutex → loader lock; thread
B: loader lock → mutex), pinned by `DlopenConstructorTest`. Nothing that takes
the loader lock may run under `s_resolver_mutex`. Every call INTO libbacktrace
runs under the mutex, on purpose: its lazy per-unit parsing in threaded mode
lets two threads both parse a unit and leaks the loser's work; the warm path
never reaches it at all, so a narrower lock would gain nothing.
Callbacks libbacktrace invokes are C functions: they copy every string before
returning (the buffers may not outlive the callback) and catch everything (an
allocation failure becomes "no information"; an exception must not unwind
through C frames). A cached `nullopt` name records "filtered / not
loggable", which also turns Clang's runtime std-library filter into a hash hit on
repeat calls — permanently-filtered callees (internal-linkage `static` functions
on both compilers, std-library instantiations on Clang) cost one hash lookup and
return before the caller-location lookup. The entry of a filtered callee carries
its base name all the same, and `resolve()` hands it to the hook together with
its `false`, for the frame's record. Cache growth is bounded by the program
text (distinct instrumented functions + call sites), not by runtime input;
`dlclose`+`dlopen` address reuse serves stale entries — the same accepted
trade-off as the `objects()` cache.

### Caller Location From the Hook's Return Address

The `caller` argument of `__cyg_profile_func_enter` is the instrumented function's
own return address: GCC's gimplifier and Clang's codegen both emit the hook call as
`__cyg_profile_func_enter(fn, __builtin_return_address(0))` at the top of the
instrumented body. That address is the instruction right AFTER the call site in
the real caller — no stack walk is needed to reach it. `addressResolver::resolve()`
subtracts one byte so the address lies INSIDE the call instruction (a call that
ends a source line would otherwise be attributed to the next line) and hands both
addresses to `resolve_no_unwind()`, which does the memoized dladdr + symbolizer +
demangle work. `get_call_stack()` applies the same one-byte step-back to the
return addresses `backtrace()` returns, so both entry points key the
location cache with the same kind of address.

History: earlier revisions walked the stack with `_Unwind_Backtrace` to a
hard-coded frame depth (the "frame-6 constant"), which needed `noinline` on the
whole hook-to-unwinder chain, a `volatile` trick against sibling-call
optimization, and a separate fast path to skip the walk for filtered callees.
A probe that logged both values on every traced call across the test programs
on GCC and Clang at -O0 and -O2 showed the unwound address equals
`caller - 1` on every call with identical resolved locations, so the walk was
pure overhead (~1 µs per traced call on the reference host) and was removed.
With `-fno-asynchronous-unwind-tables` the walk could even stop early and
resolve the wrong line; the return address has no such dependency.

-O2 semantic (inherent, documented in README's RelWithDebInfo tip): when the
OPTIMIZER inlines an instrumented USER function, its hooks still fire (GCC
instruments inlined copies, so tree/depth/durations stay complete), but
`__builtin_return_address(0)` inside the inlined copy is the ENCLOSING physical
frame's return address — the reported `called from` is that frame's call site,
one level up. Nothing at the tracer level can recover the conceptual caller of
an inlined copy; this behavior is unchanged from the stack-walking design.

### Excluding Standard Library from Instrumentation

Standard library functions (e.g., `std::sort`, `std::vector::push_back`) must be excluded
from instrumentation — otherwise they flood the trace with internal implementation details.
The project uses a **two-tier exclusion approach** depending on the compiler:

**GCC (compile-time exclusion):** The build system auto-discovers C++ standard library header
paths using `${CMAKE_CXX_COMPILER} -xc++ -E -v -`, then passes them via
`-finstrument-functions-exclude-file-list=<paths>`. The project's own instrumentation headers
are also excluded: `callStack.h`, `types.h`, `format.h`, `prettyTime.h`,
`stdSymbolFilter.h`, `traceFilePath.h`, `durationFormat.h`.
With this approach, GCC never inserts instrumentation hooks into std library functions.

**Clang (runtime exclusion):** Clang does not support `-finstrument-functions-exclude-file-list`.
Instead, std library template instantiations compiled into the user's translation unit receive
hooks and trigger `__cyg_profile_func_enter` at runtime. The function `is_std_library_symbol()`
in `include/stdSymbolFilter.h` (pure mangled-name parsing, compiled on both compilers so unit
tests cover it everywhere, but consulted only under `#ifdef __clang__` in `callStack.cpp`)
checks the Itanium C++ ABI mangled name for known std library prefixes before the
symbol resolution:
- `__cxa_*` — C++ ABI runtime functions
- `_Z[N[cv][ref]]St*` — `std::` functions and members
- `_Z[N[cv][ref]]S[absiod]*` — std substitutions (allocator, basic_string, string, etc.)
- `_Z[N[cv][ref]]9__gnu_cxx*` — GNU C++ extensions (`__normal_iterator`, etc.)
- `_Z[N[cv][ref]]10__cxxabiv1*` — C++ ABI internals
- `_Z[N[cv][ref]]11__gnu_debug*` — GNU debug-mode containers
- `_ZZ` prefix — local entities inside std library functions (e.g., `_Guard` classes)

Where `[cv]` = optional cv-qualifiers (K=const, V=volatile, r=restrict) and `[ref]` =
optional ref-qualifier (R=`&`, O=`&&`) — e.g. `std::optional<T>::operator*() const &`
mangles as `_ZNKRSt8optional...`, so the ref-qualifier must be skipped too.

The two tiers do not draw exactly the same line, so GCC and Clang traces can differ
at the edges (documented in README's "Compiler-specific instrumentation"): user code
in namespace `std` (e.g. a `std::hash<Key>` specialization in the user's own TU) is
traced by GCC but dropped by Clang's name filter, while third-party header-only code
under `/usr/include` is excluded on GCC (`/usr/include` itself is on the discovered
list, and GCC matches entries as path substrings) but traced on Clang.

This filter runs inside `resolve_function_name()` right after `dladdr()` and before the
object is registered with the symbolizer, so filtered functions avoid the symbol
resolution entirely. It is applied a second time to the name the symbol table / DWARF
lookup returns — `dli_sname` can be null (no dynamic symbol) or a different,
nearest-exported symbol, so a std frame could otherwise slip past the first check
(internal-linkage std instantiations have no dynamic symbol at all).
A filtered callee writes no line, but its base name still goes into the name cache
(one demangling of the name the filter looked at, once per callee): its frame has a
record, and the frame reconciliation finds records by name — under Clang an inlined
std function is the inline host of whatever is inlined into it (see "The names on
the records" under "Frame Reconciliation After Non-Local Exits").

### The NO_INSTRUMENT Macro

```cpp
#define NO_INSTRUMENT __attribute__((no_instrument_function))
```

Applied to all functions in the instrumentation/resolution pipeline to prevent recursive
instrumentation (which would cause infinite recursion and stack overflow).

### Trace File Lifecycle — Per-Thread Files

`trace.cpp` gives every thread its own independent trace file:
- **Main thread** writes to `CSLG_OUTPUT_FILE` (fallback `trace.out`).
- **Worker threads** write to `<base>_tid_<gettid>` where `<gettid>` is the Linux
  kernel thread ID from `syscall(SYS_gettid)`.

A relative base path is anchored to the working directory at program start:
`trace_begin()` calls `getcwd()` once and prefixes it via the pure
`utils::make_absolute_trace_path()` helper. Files are opened lazily per thread
(below), so without this a `chdir()` between the main thread's open and a
worker's would scatter one run's files across directories. If `getcwd()` fails
the relative path is kept and tracing continues. Pinned by
`ChdirTest.RelativeOutputPathIsAnchoredToStartupDirectory`.

Every thread — main included — lazily opens its file on its first
`__cyg_profile_func_enter` call. `trace_begin()` (an `__attribute__((constructor))`
that runs before `main()`) only captures the main TID, resolves the base path,
registers `trace_shutdown` via `atexit()`, and runs the LOG_ELAPSED drift guard;
it deliberately opens no file. This matters because `trace_begin` also runs in
programs that link the plain library just for `get_call_stack()` (callStack.cpp
references the re-entrancy guard functions, pulling trace.o from the archive) —
an eager open used to create a stray `trace.out` for such API-only consumers.
(With `LOG_EXCEPTIONS` the interposers are linked into such a program too, and
its first throw opens the file for the event lines — documented in README's
"Available CMake targets".)
Instrumented programs are unaffected: their first hook fires no later than
`main()`'s own enter. Pinned by the no-trace-file assertion in
`CallStackApiTest.GetCallStackResolvesAncestors`.

All files are opened with `O_NOFOLLOW` (prevents symlink attacks), `O_CLOEXEC` (an
exec'd child of the traced program must not inherit writable trace descriptors — this
covers the LOG_ELAPSED patch_fd too), and `0600` permissions.
Output is line-buffered (`_IOLBF`) for crash safety without per-call `fflush` overhead.

Each file's header identifies the owning thread:
```
================================================================
=== New trace run: 17-04-2026 15:18:12.255, thread ID: 12345 ===
================================================================
```

The framing `=` lines are sized to match the middle line's length.

**State organization** (`trace.cpp`):
- `t_in_instrumentation`: the per-thread re-entrancy guard, a standalone
  `static thread_local bool` deliberately kept OUT of `PerThreadState`. A trivially
  destructible thread_local is never destroyed, so its storage stays valid for the
  thread's whole life. That matters at process exit: on the main thread the C++
  runtime destroys thread_local objects (`t_state` included) at the START of
  `exit()`, before atexit handlers — yet `trace_shutdown()` and every hook fired
  from a static destructor or atexit handler afterwards still read and write the
  guard. As a `t_state` member that was a use-after-lifetime (formally undefined
  behavior, harmless in practice) and forced a fragile "declare first so it is
  destroyed last" member-order rule; as its own trivial thread_local it has no
  lifetime end and no ordering dependency.
- `PerThreadState` struct: bundles the remaining thread-local state —
  `current_stack_depth`, the `frames` stack (`std::vector<FrameRecord>`),
  `frame_overflow_count`, `cached_tid`, and a `PerThreadTraceFile` RAII wrapper around
  the thread's FILE*. One `thread_local` instance: `t_state`.
- `TraceGlobals` struct: bundles process-wide state — `main_tid`, `base_path`,
  `open_files_mutex`, `open_files` registry (vector of `PerThreadTraceFile*`),
  and three atomic flags (`trace_ready`, `shutdown_started`, `shutdown_complete`).
  Accessed via a lazily-initialized singleton function `g_trace()` because the struct
  contains `std::string` and `std::vector` which need dynamic initialization — a plain
  file-scope static would not be fully constructed when `trace_begin()` (a constructor
  function) runs, causing a segfault on assignment. The instance is heap-allocated and
  deliberately leaked: a worker thread exiting during the tail of static destruction
  still locks `open_files_mutex` in `~PerThreadTraceFile`, which would be UB on a
  destroyed function-local static. The kernel reclaims the memory at process exit and
  LSan counts a reachable global as live, so nothing is reported as leaked.

**Write path: zero cross-thread synchronization.** Each thread calls `get_thread_fp()`
to obtain its own `FILE*` (lazy-opened on first use) and writes directly without any
mutex. The only mutex (`open_files_mutex`) is taken only during open (once per thread)
and during shutdown.

The `fp` field inside `PerThreadTraceFile` is `std::atomic<FILE*>` with
`memory_order_relaxed` reads/writes. The owning thread reads it lock-free on the
hot path; its own `~PerThreadTraceFile` (thread exit) nulls it under
`open_files_mutex`. Declaring it atomic avoids any C++ memory-model hair-splitting
and on x86_64 / ARM64 compiles to a single `mov` / `LDR` — no hot-path overhead.
(Earlier revisions had `trace_shutdown` cross-thread null the pointer; see below
for why that was changed.)

**Shutdown coordination (no cross-thread close)**:
- `atexit(trace_shutdown)` registered in `trace_begin()`. Exit handlers run in
  REVERSE registration order: user statics constructed BEFORE `trace_begin`
  (normal link order) destruct AFTER `trace_shutdown` — their possibly
  instrumented destructors (a Clang concern) find the hooks already disabled.
  Statics first constructed DURING tracing would destruct BEFORE
  `trace_shutdown`, which is exactly why the resolver caches in `callStack.h`
  are deliberately leaked (see the addressResolver section below) — otherwise a
  worker still inside `resolve()` could race their destruction, since
  `shutdown_complete` is only set later.
- `trace_shutdown()` acquires `open_files_mutex`, iterates the registry, calls
  `fflush()` on each thread's `FILE*` (pushes any buffered partial line to the
  kernel — thread-safe, per-FILE implicit lock), then clears the registry and
  sets `shutdown_complete`. Idempotent via a CAS on `shutdown_started`.
- `trace_shutdown` deliberately does NOT `fclose()` other threads' fps or
  `close()` their patch_fds. `fclose` frees the stdio FILE struct — if a worker
  thread were mid-`fprintf` when shutdown ran, its next stdio call would be a
  use-after-free. `close(patch_fd)` would release the fd number for reuse —
  a stale `pwrite` from a racing worker could then land in an unrelated file.
  Both outcomes are worse than the documented "EBADF at worst" guarantee.
- Per-thread `~PerThreadTraceFile` closes both fds on **thread exit**. That
  runs only on the owning thread, so no cross-thread race exists there. Threads
  still alive at process exit have their fds closed by the kernel.
- **Exit-time window on the main thread (precise).** `~PerThreadTraceFile` also
  sets `t_in_instrumentation` permanently. On the main thread it runs from glibc's
  `__call_tls_dtors` at the very START of `exit()` — before any atexit handler,
  `trace_shutdown` included. So after `main()` returns, the only traced code is
  the body of thread_local destructors ordered before the tracer's own (i.e.
  thread_local objects first touched AFTER `t_state`, which glibc runs first —
  LIFO). Everything later is silent: atexit handlers (even ones registered during
  `main()`, which run before `trace_shutdown`), destructors of function-local
  statics, and destructors of globals. Symmetrically, global constructors that run
  before `trace_begin` are not traced either. Evidence: an atexit handler
  registered in `main()` and a function-local static's destructor both left no
  trace line, while a `thread_local` object's destructor did.
- The cost is one fd pair per trace-producing thread held open until process
  exit — trivial for a debug tool.

**Shutdown race (accepted trade-off):** a worker may be mid-`fprintf` when main
runs `trace_shutdown`. Worst case is a torn final line: the fprintf completes
normally against a still-valid FILE struct and still-open fd; the line just
lands after the shutdown's fflush. `shutdown_complete` is observed by subsequent
calls to `get_thread_fp()` within one cache coherence delay, which returns
nullptr and stops new writes. A per-file mutex was considered but rejected as
overengineering for a debugging tool.

`fork()` is not supported.

### Per-Function Timing (LOG_ELAPSED)

Opt-in via `-DLOG_ELAPSED=ON`. When enabled, every traced function's exit
patches the corresponding line on disk in place with the elapsed duration —
no second line, no reorder, no growth in line count.

**Two-fd-per-thread design.** Each thread opens its trace file twice:
the existing `FILE* fp` with `O_APPEND` (used for sequential writes —
header lines, enter lines) and a new raw `int patch_fd` **without**
`O_APPEND`, used only for `pwrite()`. `patch_fd` is obtained by
reopening `/proc/self/fd/<fd>` of the already-open descriptor — the
magic symlink resolves to the open inode itself, guaranteeing both
descriptors reference the SAME file even if the path is swapped between
the opens (TOCTOU), while giving a separate open file description so
clearing `O_APPEND` doesn't affect `fp` (`dup()` couldn't do that).
Without the second fd, `pwrite` on Linux is silently redirected to EOF
when the fd has `O_APPEND` — see `pwrite(2)`. The two fds never overlap
in byte range: `fp` only writes **new** bytes beyond EOF, `patch_fd`
only rewrites **existing** placeholder bytes. If the `/proc/self/fd`
reopen fails (no `/proc` in a minimal chroot/container, fd exhaustion),
the thread degrades instead of losing tracing: `fp` stays open,
`patch_fd` stays `-1`, `cursor_valid` drops, and every line keeps its
`[  pending ]` placeholder — the same degraded mode as a mid-run write
failure, announced once on stderr.

**Fixed-width invariant.** Every duration field is exactly 12 bytes
(`DURATION_FIELD_WIDTH` in `include/durationFormat.h`). The placeholder
`[  pending ]`, the saturation sentinel `[  >999.9s ]`, and every output
of `format_duration_12chars()` match that width — `static_assert`s and
the `DurationFormatTest` suite enforce this. If it ever broke, pwrite
would shift bytes and corrupt the file; the invariant is the safety net.

**Locale-independent format.** `format_duration_12chars` uses integer math
and the `PRIu64` integer specifier — deliberately avoids `%f`, which
honors `LC_NUMERIC` (decimal separator drifts to `,` in `de_DE` / `pl_PL` /
`fr_FR` etc.). The decimal point in the format string is a literal `.`
character, so the output is byte-identical across locales.
`DurationFormatTest.DecimalSeparatorIsLocaleIndependent` switches
`LC_NUMERIC=de_DE.UTF-8` at runtime and asserts the field still contains
`.` — the Dockerfile generates the locale so CI exercises this path.

**Cursor tracking, no ftello/fflush.** A `thread_local off_t cursor`
seeded from `lseek(patch_fd, 0, SEEK_END)` after the run-separator
header is written. Every line write advances `cursor` by the exact byte
count. Placeholder offset for a frame is then
`cursor_before_write + utils::PRETTY_TIME_LENGTH + 3` — the field is
spliced immediately after `"[<timestamp>] "`, before the optional
`addr:` column and the tree, which keeps the offset invariant under
`LOG_ADDR`.

**64-bit offsets everywhere.** The library (and each test variant library) is
compiled with a PRIVATE `_FILE_OFFSET_BITS=64`, so the cursor and pwrite patch
offsets use 64-bit `off_t` even on 32-bit Linux targets — per-function trace
files pass 2 GiB easily. PRIVATE is load-bearing: `off_t` never crosses the
public API, and the macro must not leak into consumer TUs where it would
change their own off_t-based ABIs.

**Single-writer assumption (documented limitation).** The cursor makes each
per-thread file single-writer by design: two *processes* pointed at the same
`CSLG_OUTPUT_FILE` with LOG_ELAPSED would each track a cursor from their own
startup EOF, and the other process's appends shift the real offsets — pwrite
would splice durations into foreign lines. Concurrent threads are fine
(separate per-thread files), sequential runs are fine (cursor re-seeded per
run). Documented in README's "Per-function timing" Cost section; the
multi-process analog of the unsupported `fork()`.

**Cursor integrity on write failure.** Each line goes out as one
`fwrite` of the newline-terminated string, and the returned byte count
is checked (the `'\n'` is the line-buffered flush point, so ENOSPC/EIO
surface as a short count). On the first failed write — or if the initial lseek
cannot determine EOF (non-seekable target) — the per-thread
`cursor_valid` flag drops permanently: an unknown number of bytes
reached the file, so every later cursor-derived offset would be a
guess. From then on new frames record a `-1` offset sentinel and the
exit handler skips their pwrite — their `[  pending ]` stays, the
documented degraded mode. Frames recorded while the cursor was still
valid keep correct offsets and are still patched. This prevents
duration bytes from being spliced into the middle of other lines
after a disk-full event.

**Crash-diagnostic feature.** A line on disk holds either a real
`[   1.234ms]` (function returned cleanly) or `[  pending ]` (still
executing at the crash). On crash, the chain of `[  pending ]` lines
near the tail identifies exactly which frames were active at the crash
site — useful debugging signal that's hard to get otherwise. See README's
"Per-function timing" section for an example.

**Per-frame state.** `FrameRecord` (the element type of the per-thread
`frames` stack) always carries the `logged` flag and the frame's `callee`,
`caller`, `level`, `function`, `hook_site` and `level_sites` for the
reconciliation (56 bytes per record in the default build, 88 with every option
on; it was one byte before the
reconciliation ran in every build). With LOG_ELAPSED
it also carries `std::chrono::steady_clock::time_point enter_time`, and —
shared with LOG_EXCEPTIONS under `CSLG_LINE_PATCHING` — the line's `off_t
line_start` (-1 when the cursor was untrusted) and `int glyph_offset` (where the
line has its tree glyph, -1 when it has none). The record is pushed by the enter hook and copied
out by the exit hook's pop, so enter/exit always operate on the matching frame.
The exit handler computes `now() - record.enter_time`, formats into a 12-byte
buffer, and patches it at `line_start + PLACEHOLDER_OFFSET_IN_LINE` through
`patch_line_bytes()`.

**What the span measures.** `FrameRecord::enter_time` is filled as the enter
hook's LAST step for the frame (after resolve, format, and the line
write) and the exit hook reads the clock FIRST (before its own format +
pwrite). A frame's reported duration therefore excludes the tracer's own
per-call work for that frame — without this, every leaf function's
duration would be dominated by hook overhead (microseconds even with
warm memoization caches, tens of microseconds cold). Hook overhead of
calls nested inside the function still lands in the parent's span;
parent ≥ child always holds because a child's whole span (hooks
included) sits inside the parent's body.

**No depth limit.** The `frames` stack grows on demand (see "Indentation /
Nesting Depth" below), so every frame at any depth has its own record and
gets its duration patched on a clean exit. The only frames without a record
are OOM overflow frames (growing the stack threw `bad_alloc`); those write no
line at all, so no unpatched placeholder is ever left behind by design.

**Drift guards.** Both the `PrettyTimeTest.LengthMatchesConstant` unit
test and an always-on runtime check in `trace_begin()` verify that
`pretty_time().size() == utils::PRETTY_TIME_LENGTH` — if anyone changes
either of the time-format strings without updating the constant, the
test fails (and the program aborts at startup with a FATAL message)
rather than silently corrupting trace files. The runtime check is a
manual if+abort rather than `assert()` so it also holds in NDEBUG
builds (README recommends RelWithDebInfo, which defines NDEBUG).

**Zero overhead when off.** All LOG_ELAPSED-only code lives inside
`#ifdef LOG_ELAPSED` blocks grouped per logical region (struct fields,
open path, enter handler, exit handler, close path). With
`LOG_ELAPSED=OFF` none of `<chrono>`, `<sys/stat.h>`, the patch_fd, the
per-frame arrays, the cursor, or the pwrite() call compiles. The
binary is byte-identical to today's default.

**Shutdown race.** `trace_shutdown` does NOT close `patch_fd` (or `fp`) for
other threads — see the top-level shutdown-coordination note in the
Trace File Lifecycle section. A worker already past the `get_thread_fp()`
nullptr check and mid-pwrite when shutdown runs simply completes its
pwrite against a still-valid fd; the duration lands normally. The only
visible shutdown artifact remains the torn-final-line case for `fprintf`.

### Indentation / Nesting Depth

A `thread_local` `current_stack_depth` counter in `trace.cpp`:
- Increments on each successfully resolved function entry
- Decrements on function exit (only if the entry was resolved)
- A per-thread `std::vector<FrameRecord>` stack (`frames`) tracks per-frame
  whether the entry was logged (file open AND resolution succeeded): every
  `__cyg_profile_func_enter` pushes and every `__cyg_profile_func_exit` pops
  **unconditionally** — pairing depends only on call structure, never on whether the
  trace file happens to be available. This keeps enter/exit matched across the
  trace-ready and shutdown boundaries (a frame entered before shutdown and exited
  after it still pops its own slot, so LOG_ELAPSED patches the right line). Depth is
  only adjusted for logged frames.
- The stack grows on demand (initial capacity `INITIAL_FRAME_CAPACITY` = 2048, doubled
  inside the enter hook's exception barrier), so there is no depth limit and every frame
  keeps its own record. Only if growing the stack throws `bad_alloc` does a frame become
  an "overflow frame": it is counted (`frame_overflow_count`), never logged and never
  touches the depth, so depth accounting stays exact even then. The previous fixed-size
  array assumed every frame past its limit had been logged; a filtered (unlogged) frame
  beyond depth 2048 then drove the depth permanently negative and flattened the rest of
  the thread's tree — pinned by `FilteredOverflowTest`.

The `utils::format()` function in `format.h` uses this depth to produce tree-style indentation
with `|  ` and `|_ ` prefixes.

**The tree is drawn for 256 levels** (`utils::MAX_DRAWN_DEPTH`; `tree_prefix_into()`
writes the prefix for call lines and event lines alike). A deeper line keeps the 255
`|  ` of level 256 and carries its depth as a number in front of its glyph:
`(depth 300) |_ name  (called from: file:line)`, an event line `(depth 300) !! throw
...`. The prefix takes three bytes per level and the line buffer is 2,048 bytes
(`FORMAT_BUF_SIZE`), so without the limit a line deeper than about 660 levels ended
inside its prefix, with no glyph, no name and no call site (2,338 of the 3,002 lines
of the 3,000-deep recursion of `cslg_overflow_depth_program`, whose test counted
timestamps and did not notice), and a deep recursion wrote megabytes of prefixes
(5.6 MB for that program, 2.7 MB now). A `static_assert` in `format.h` keeps the
longest possible prefix (timestamp, 64 bytes for the caller's columns, 256 levels,
a ten-digit depth number) below half of the buffer, so more than 1,000 bytes stay
for the name and the call site at any depth. Lines up to level 256 are unchanged.
Tools that read a trace find the depth of such a line in the number, not in the
count of `|  `.

### Frame Reconciliation After Non-Local Exits (every build)

On in every build, with no option and no macro: the level rules and the DWARF
inline-chain rules below run in the default library. `LOG_EXCEPTIONS` adds only
what needs the interposers or the patch descriptor: the marks on reclaimed lines,
the reclaim at the moment of a catch, and the event lines (next section).
Measured cost of the reconciliation: about 0.3 µs per traced call with the
library at -O0 and under 0.1 µs at RelWithDebInfo on the reference host
(README's cost table). It started life inside `LOG_EXCEPTIONS` and moved to every build
once its cost was measured: the two drifts it repairs (below) had been
documented limitations of the tracer since the beginning.

The positional enter/exit pairing above breaks silently whenever a frame leaves
WITHOUT running its exit hook: Clang emits no exit hook on the exception-unwind
path, and `longjmp` runs none on either compiler. The stale record makes every
later exit pop the wrong record (indentation drifts, LOG_ELAPSED patches the
wrong lines). Every `FrameRecord` carries the frame's `callee`, `caller`,
`level` and `function` (and, with LOG_EXCEPTIONS, `uncaught_at_enter`), and
the hooks apply the pure rules in `include/frameReconcile.h` (templates over the record type, so
`FrameRecord` stays private to `trace.cpp`; unit-tested with synthetic records
in `tests/unit/test_frame_reconcile.cpp`):

- **Level = canonical frame address (CFA)**, the stack pointer just before the
  call that created the frame. Deeper frames have LOWER levels; two functions
  called from the same place have the SAME level; an inlined copy has its
  host's level. The hook's own `__builtin_frame_address(0)` would NOT do: it
  also depends on the callee's frame size (a smaller callee called from the
  same place got a higher address, which made a dead frame look like a live
  ancestor — the first probe passed only by coincidence). `frame_level()` in
  `trace.cpp` derives the CFA from the hook's frame address plus a per-hook-site
  distance measured once with `_Unwind_Backtrace`: the walk matches the frame
  resuming at the hook's return address BY ADDRESS (so inlining of the helper
  cannot shift it) and reads the CFA from the NEXT context — libgcc stores in a
  context the CFA of the frame it just unwound, and LLVM libunwind reports the
  caller's stack pointer there, the same value. What is cached per site is a
  `LevelRule` (in the per-thread `level_rules` map, private `HookSite` key type,
  bounded by the number of hook call sites, plus a 256-slot direct-mapped front
  cache): a distance added either to the hook's frame address or, on x86, to
  the frame pointer the calling frame saved in the hook's frame. The second
  form is chosen when the measured CFA lies exactly two words above that saved
  pointer (the calling frame keeps a frame pointer), and it stays exact for
  frames whose size varies between activations — `alloca()`, variable-length
  arrays — where the distance from the hook's frame to the CFA changes with
  every call; such frames always keep a frame pointer. Later hooks pay one lookup
  in the front cache, inline in the two hooks (`frame_level()` is always_inline);
  the hash map, the measurement and the insertion are `frame_level_slow()`, out of
  line, where the walk that measures a site starts, in the place `frame_level()`
  had in the stack. A site the unwinder cannot describe gets the minimum distance (24
  bytes), which keeps its level at or below the true value and the ordering
  sound. The distance holds only while the hook's frame address keeps one
  distance from the hook's own CFA, which is why each hook is split in two:
  `__cyg_profile_func_enter` and `__cyg_profile_func_exit` have no locals, read
  their return address, their frame address and the frame pointer saved there,
  and hand them to `enter_hook()` and `exit_hook()` (noinline; at -O2 the call
  is a jump), which do the work. The two public hooks are noinline as well:
  link-time optimization of the library together with the program inlined
  them into the instrumented functions in a probe (GCC `-flto`, Clang `-flto`
  and `-flto=thin`), where the addresses they read are the instrumented
  function's own (pinned by `LtoLibraryTest`). A function that realigns its stack for
  over-aligned locals breaks the distance when GCC realigns through a dynamic
  realign argument pointer (DRAP, which it uses when the function also passes
  arguments on the stack): the frame pointer is then set after the
  realignment, 16 bytes lower or higher with the stack's alignment at the call.
  GCC 15 built the enter hook of the LOG_ELAPSED libraries that way for
  x86-64-v3 (AVX2), its default in Ubuntu 26.04's packages for that level,
  which GitHub's runners install. At -O2 it had realigned that hook since
  v1.0, with the frame pointer set first, which kept the distance; it switched
  to the DRAP when `format_into()` became always_inline (history item 16) and
  brought its `snprintf()` calls, which pass arguments on the stack, into the
  hook. CI's RelWithDebInfo job then failed four tests: the line of a running
  recursion frame left `[  pending ]`, the call after a jump one level too
  shallow, calls after a non-local exit two levels too deep. At -O3 (CMake's
  Release), for x86-64-v3, x86-64-v4 or with `-march=native` (znver3 on the
  reference host), GCC 15.2 used the DRAP in v1.0's hook already, in every
  variant of the library: v1.0's own suite, built so, failed two tests (calls
  under `main` at depth 0). GCC 13.3 and 16.2 never realigned the hook through
  a register (16.2 realigns it at -O3 with the frame pointer set first), and
  Clang 21.1 and 22.1 did not realign it in any build tried. `__builtin_dwarf_cfa()` is no way
  out: GCC computes it from the same frame pointer there. Pinned by
  `Avx2LibraryTest`. What keeps the two public hooks safe is that they have no
  locals and that on x86-64 and AArch64 all five arguments of their call go in
  registers: a realignment the compiler is told to make anyway (GCC's
  `-mincoming-stack-boundary=3`, Clang's `-mstackrealign`) sets the frame
  pointer first, which the review checked. On i386 some of the arguments go on
  the stack, and GCC with `-mincoming-stack-boundary=2` realigns the hooks
  through a register again (shown on a copy of the hooks; there are no 32-bit
  headers on the reference host, and the project is not built for i386).
  Cost of the split, counted with callgrind as the difference between 40,000
  and 20,000 traced calls of a leaf: 12 to 23 more instructions per traced call
  with the library at RelWithDebInfo (0.3 to 0.5 %), 36 to 53 more at -O0 (0.5
  to 0.8 %), where the hand-over is a real call. Inlining the front cache's part
  of `frame_level()` into the hooks, a later change, takes back more than that at
  RelWithDebInfo and part of it at -O0: 33 to 70 fewer instructions per traced
  call at RelWithDebInfo and 9 to 16 fewer at -O0, GCC and Clang, the default
  library and the one with LOG_EXCEPTIONS and LOG_ELAPSED (the hooks' own lines in
  `src/trace.cpp` alone: 55 to 59 and 8 to 16 fewer). The walks that measure a
  site are as many as before; with GCC each costs 0.7 % to 1 % more, with Clang
  within 0.7 % either way, and whole runs of seven test programs stay within
  0.06 % of before.
  NOT covered, as before the split: an INSTRUMENTED function that GCC realigns
  through a register (an over-aligned local such as `alignas(32)` or AVX spills,
  plus a call with arguments on the stack). Its frame pointer is set after the
  realignment too, so neither form of the rule is exact for it, and its level is
  off by 16 bytes or more for the alignments other than the one first measured.
  The error is smaller than such a frame, so it does no harm while frames enter
  and leave normally; after a `longjmp` out of such a function the records next
  to it are misjudged. An independent review's probe (two such functions left by
  `longjmp`, built by GCC 15, whose layout GCC 16 shares; old and new hooks
  alike) drew a marker one level too deep at -O0 and reclaimed a running caller
  at -O2, in all 20 runs of each.
  GCC's own unwind rule for such a frame is "the CFA is the word stored at the
  frame pointer minus 8" (`DW_CFA_def_cfa_expression`): a third form of the rule
  could read it, chosen when that word equals the measured CFA, at the price of
  a misfire where an ordinary frame happens to hold that value there (an -O0
  function may keep its first argument at that place). README lists the limit.
  `on_catch` does not use the cache at all: `measured_frame_level()`
  walks the unwinder for every catch, because a catcher whose frame size varies
  (or whose stack pointer is realigned for over-aligned locals) puts its landing
  pad — and the interposer called from it — at a different distance from its
  CFA on each catch, and a level that overshoots the catcher's own reclaims
  live records (the catcher's, even main's) for the rest of the thread. Pinned
  by `LogExceptionsTest.CatchInAVariableSizeFrameKeepsTheCatcherAlive` (an
  `alloca()` catcher called with 4096, 16 and 4096 bytes).
- **Enter** (`dead_records_on_enter`): pop records whose level is below the
  entering frame's (deeper, cannot be alive) and records at the SAME level with
  a DIFFERENT caller (reused stack slot after longjmp). Equal level with equal
  caller is kept: that is a live inline host or a recursive inlined copy — and
  also a frame re-called from the same site after longjmp'ing out, which the
  hook call it came through tells from the other two (next bullet).
- **The hook call a frame enters through** (`dead_records_from_same_hook_call`
  in `frameReconcile.h`; `reclaim_earlier_runs_on_enter`, `hook_site_bit`,
  `FrameRecord::hook_site` and `FrameRecord::level_sites` in `trace.cpp`).
  Every record keeps the return address of its enter hook's call. One such
  address belongs to one copy of one function: the function's own code, or one
  copy of it inlined into another function. So when a frame enters through a
  hook call that a record of its own level, callee and caller came through,
  that record is an earlier run of the same code in the same physical frame.
  Its exit hook has not run, or the record would be gone, and it cannot be
  running still: from inside a function its first instruction is reached again
  only by a call, and a call makes a deeper frame with another level. (Where
  GCC inlines a function into itself, every level is a copy of its own with a
  hook call of its own. Neither compiler turns recursion into a loop in an
  instrumented function, since the exit hook stands behind the call: checked
  on a tail-recursive function with GCC 16.2 and Clang 22.1, which both loop
  without the hooks and call with them.) So that record is dead, left by a
  longjmp or by an exception that ran no exit hook, and every record above it
  as well: a frame of this level that runs now contains this hook call, so its
  code ran when the earlier record was made, too; either that was the frame
  itself, whose record then lies below, or an earlier run of its code, whose
  record this rule reclaimed, with everything above it, when the frame was
  entered.
  All of that is about a hook call the COMPILER wrote for the entering
  function, so the rule acts only where the hook call is known to be that:
  an inline chain names the function there
  (`InlineEnterEvidence::names_function`), or the symbol table's function at
  the call starts at the callee (`hook_call_in_function`, filled by
  `resolve_enter_site()` from the lookup it makes anyway). The second needs no
  debug information and holds for a function that was not inlined. The
  evidence is asked only when a record is about to go, and is cached per hook
  call. Why the condition: a program can call the hooks by hand, from one
  place, for frames of its own making (an interpreter that traces its
  script's functions and keeps their frames in its own data, a loop that runs
  tasks). There a frame enters through the hook call of a frame that is still
  running, with the same level and the same two arguments. The first version
  of the rule took every hook call for the compiler's and reclaimed the
  running frames (the independent review's finding; a recursive script
  function was drawn flat, three lines marked `~_`). With the condition such
  a program is drawn as before the rule, with and without debug information.
  What is left to it: a hand-written hook call that stands inside the very
  function it names.
  It runs before the chains are read. What the chains did not
  settle, each drawn as a staircase (every try under the one before, until the
  function with the loop returned): (1) a function that is called again from
  the same place after a function INLINED INTO IT had left with it. The dead
  inlined record lies on top of the function's own, the rule that looked at
  the top record did not see it, and a function that is not inlined has no
  inline host to find it by. With Clang this is a loop that catches what its
  body throws (`for (...) { try { parse(x); } catch (...) {} }`, an inlined
  function of `parse()` throwing): two levels deeper per exception in a build
  without LOG_EXCEPTIONS, whose catch interposer reclaims by level. With both
  compilers it is a setjmp/longjmp retry loop of that shape. (2) A retry loop
  in a program without debug information, where the function that is called
  again was not inlined (the symbol table shows the hook call as its own; for
  an inlined one nothing does, and its tries stay a staircase there). (3) A
  retry loop through an overload that only calls another of its name, where
  GCC's bare names read as if the function were inlined into itself (README
  listed it as a limit, as it did the loop without a DWARF location). What
  the rule cannot see: a loop the compiler UNROLLED has a hook call of its own
  for every round (Clang at -O2 does that to a catch loop with a small,
  known number of rounds), so nothing enters twice through one hook call;
  with debug information the chains put such rounds beside each other,
  without it they stay a staircase. A record of the entering
  frame's callee, caller and level that came through ANOTHER hook call is
  another inlined copy of the function (inlined at two places of one
  function, or into itself); it may be running, and the chains decide about
  it as before.
  Cost. A search through the records of the entering frame's level at every
  such enter was too much under Clang, where the inlined functions of the
  standard library run the hooks as well, several levels of them in one
  physical frame (452,474 hook calls for 136,048 trace lines in the run
  below): 2.0 % more instructions. So every record carries `level_sites`, 64
  bits with one bit per hook call (the top six bits of the address times the
  golden-ratio constant) of the record and of the records below it that share
  its level without a gap. An enter whose bit is not in the top record's
  summary has no earlier run there and skips the search; a set bit means
  "perhaps". The record grew by one word, to 56 bytes in the default build and
  88 with every option. Counted with callgrind on a traced run of yaml-cpp's
  `parse` at RelWithDebInfo, the library with all three changes of history
  item 15 against the one before: 984.0 against 978.0 million instructions
  and 736.4 against 733.3 with GCC (two inputs; +0.6 % and +0.4 %), 1,536.1
  against 1,521.9 and 1,049.1 against 1,040.5 with Clang (+0.9 % and +0.8 %).
  Nearly all of it is this rule; the other two changes cost one instruction
  per call and nothing per call. In time, a million traced calls of a leaf in
  a loop (trace to `/dev/null`, one core, three rounds): 20 to 45 ns more per
  call, 1 to 2 % of the 2.0 to 3.0 µs a call costs, with the library built
  with and without optimization, with both compilers. Seen on the way and not changed: with GCC
  every access to the per-thread state in the hooks is a call of `__tls_init`
  (39 call sites in the enter hook, 2.5 % of all instructions of that run).
  Pinned by the unit tests, by `ExceptionUnwindTest.TriesOfALoopThatCatchesAreSiblings`
  (the catch loop; fails with Clang without the rule), by scenario K of
  `InlinedConstructorTest` and `InlinedConstructorMarksTest` (the overload
  loop; fails with both compilers without the rule), by
  `LongjmpTest.CallsAfterAJumpSitAtTheirTrueDepthWithoutDebugInformation` (a
  function that is not inlined, no debug information) and by
  `HandCalledHooksTest` (hooks called by hand, with and without debug
  information; fails without the condition).
- **Exit** (`exiting_record_index`): candidates are records with the same
  (callee, caller); a normally called hook takes the one with the identical
  level, a TAIL-CALLED hook (both compilers emit `jmp __cyg_profile_func_exit`
  at -O2 for void functions; detected as `__builtin_return_address(0) ==
  caller`) resolves to the CALLER's level and takes the closest candidate below
  it; otherwise the topmost candidate. Records above the match are dead and
  popped. No candidate at all → the topmost record with the same CALLEE whose
  level lies at or above the exit's. One frame can pass two callers: GCC's
  partial inlining (pass `fnsplit`, on at -O2) splits a function that starts
  with an early return, copies the start with the enter hook into the caller
  and leaves the body with the exit hook in `name.part.0`. The enter hook then
  passes the caller's own return address, the exit hook an address inside the
  caller. The record has the level of the function the start was copied into,
  which is above the part's own level and equal to what a tail-called hook
  resolves to. GCC splits where it sees that the body cannot throw (C code,
  `noexcept` functions, `-fno-exceptions`, bodies that call only functions it
  can see); Clang does not split. A record of the callee BELOW the exit's
  level is a deeper, dead activation and is not taken. None of those either →
  NO record: the function returns `count` and the exit hook pops nothing. Every
  enter pushes a record, so such a frame lost its record while it was running
  (a rule misjudged it, or the hook was called by hand), and its depth was
  given back then. The positional pop that used to stand here took the record
  on top, which belongs to another frame, whose exit then found none either:
  one wrong reclaim shifted every later line of the thread. A frame on a
  foreign stack, or under a foreign record, keeps the positional pop. Limit:
  when the function whose record is gone is active further out as well
  (recursion), that outer activation's record is taken. Pinned by
  `StrayExitTest` (driver `stray_exit_traced_program.cpp`, which calls the exit
  hook for a function that never entered), by `SplitFunctionTest` and
  `SplitFunctionMarksTest` (driver `split_function_traced_program.cpp` at -O2)
  and by the unit tests.
- **Inline chains** (`function_base_name`, `dead_records_above_match` in
  `frameReconcile.h`; `addressResolver::resolve_innermost_function` /
  `read_innermost_function` with the leaked `innermost_function_cache()`, the
  function that caught at a catch site; `reclaim_dead_inlined_records_on_enter`
  / `_on_catch` / `_above_parent` in `trace.cpp`). Frames inlined into a host
  share its level AND its caller, so the level rules cannot tell a dead inlined
  frame from a live inline host. DWARF can: `backtrace_pcinfo` (one callback
  per inlined level, under `s_resolver_mutex` like every symbolizer call)
  gives the chain of functions inlined into each other at an address,
  innermost first. Every function in it is a `ChainFunction` (next bullets): its
  demangled name, its BASE NAME (last component, no scope
  or parameter list — libbacktrace hands back linkage names where DWARF has them, so
  both sides are demangled full names run through the same
  `function_base_name`; a local entity's scope includes the enclosing
  function's parameter list and, for a lambda, a brace block, both of which the
  parser skips: "host(int)::{lambda(int)#1}::operator()(int) const" is
  "operator()", not "host" — the old cut at the first parenthesis gave a lambda
  the base name of its enclosing function, so a dead lambda inlined into its
  catcher matched the catcher's own name at the catch and was never reclaimed
  there; pinned by
  `LogExceptionsInlinedTest.CallAfterCatchingAnInlinedLambdaSitsUnderTheCatcher`)
  and whether the name was a linkage name. Every FrameRecord stores its `function`
  (a pointer into the resolver's leaked table of functions) for these comparisons,
  which `same_function` makes (see "Functions of one base name" below). Rules: at a
  CATCH, records at the catcher's
  level above the first record (from the top) whose function is the chain's
  innermost entry are dead; at an ENTER whose level equals the top record's
  (the evidence rule, next bullet), a top record with the entering frame's own
  callee/caller/level is a dead frame of another inlined copy of the function
  (a record that came through the SAME hook call is gone by then, see the
  bullet above) unless a chain shows the function inlined into itself (GCC's
  recursive inlining; LLVM never inlines recursively), then records above the
  record of the entering function's inline host are dead;
  at an ENTER by a normal call, `CachedLocation::function` — the innermost
  function containing the CALL SITE as the debug information names it, stored
  with every memoized location and handed back in
  `ResolvedFrameView::caller_function`
  at zero extra cost — is the direct parent, and records at the parent's
  level above the parent's record are dead (an inlined leaf that longjmp'ed out
  of a retry loop before the next call). Only a function the debug information
  names counts: the pointer is null unless the innermost DWARF
  entry at the call site names a function. `CachedLocation::function_base`
  (`ResolvedFrameView::caller_function_base`) is filled from
  `innermost_base_name()`, which falls back
  to the symbol table where DWARF names none, for the texts that need a name
  (the `function:???` call site, Clang's terminate stub), and the symbol table
  knows the PHYSICAL function only, whatever is inlined into it at that place.
  Taken for the direct parent, that name made every call from an inlined
  function reclaim that function's own record while it ran: with
  LOG_EXCEPTIONS its line was marked `~_`, with LOG_ELAPSED it read
  `[~ unwound ]`, and in every build its callee was drawn beside it. It
  happened wherever the debug information named no function for a call site:
  in a program built without `-g` or stripped of it (the symbol table or
  MiniDebugInfo kept), in one built with `-gsplit-dwarf` or Clang's
  `-gline-directives-only` (the line table stays in the program and prints
  file and line, the functions' entries are in `.dwo` files that libbacktrace
  does not read, or absent; `-g1`, `-gmlt`, `-gline-tables-only` and `-flto`
  keep them), and at the call sites libbacktrace lost before
  correction (4) (200 false marks in a Debug trace of 61,657 calls, on fmt's
  `always_inline` constructors). Measured on seven of the suite's programs
  after `strip --strip-debug`, as lines whose depth or mark differs from the
  same program's trace with debug information (GCC, default build type): 46
  with the symbol table's name, 16 of them marks on running frames; 25 with
  this rule, none of them a false mark, and 19 with the rule on hook calls as
  well (in the four configurations of GCC and Clang, default build type and
  RelWithDebInfo: 46 to 54 before, 19 with GCC and 32 with Clang after, where
  the frames exceptions leave add to them). The price: where a `longjmp`, or under
  Clang an exception, leaves a frame inlined into P and P then makes a call of
  its own, the dead record above P's is no longer reclaimed on the symbol
  table's word, because a running inlined frame looks exactly the same without
  debug information. It stays until P returns, and the lines in between sit
  one level too deep per such record (the lines that are left above). With debug
  information nothing changes: every trace of the suite's 58 program runs has
  the same tree before and after, in four configurations. Pinned by
  `InlinedWithoutDebugInfoTest.CallsFromInlinedFunctionsSitUnderThem`.
  The rule at a CATCH keeps to the same word: `read_innermost_function()`
  gives nothing where the debug information has a line for the catch site and
  names no function there. It used to give the symbol table's function, the
  physical function. In a program built with
  `-gsplit-dwarf`, a function that caught an exception and was inlined into
  its caller was then reclaimed at its own catch, while it went on running:
  its line read `[! unwound ] !_`, and what it wrote afterwards sat one level
  too shallow (in the driver below, with GCC and with Clang: the two lines of
  the catcher marked, and two catch lines and four calls at a wrong depth).
  The price is the parent rule's. Where an exception leaves a frame that
  Clang inlined into the catcher's physical frame, its record is no longer
  reclaimed at the catch on the symbol table's word; it stays until the
  catcher returns. Such a program is now traced exactly like one without
  debug information. Measured on 200 generated programs built with
  `-gsplit-dwarf` and traced with LOG_EXCEPTIONS and LOG_ELAPSED, all changes
  of history item 16 against the library before them: false marks (a mark on
  a frame that returned, or its line left pending) 421 before and none after;
  lines at a wrong depth 25,423 before and 18,047 after in the two GCC builds,
  30,562 before and 49,938 after in the two Clang builds; in each of the four
  builds the count after is the count of the same programs stripped of their
  debug information. The second independent review found the rule's false
  marks. Pinned by `SplitDwarfCatchTest`.
  An empty chain (no DWARF location)
  means nothing is known and nothing is popped; a name that is not found means
  the same. With a chain that starts at the function it is read for, none of
  the rules can pop a live record: a live host is always at or below the first
  match. The chain at a hook call does not always start there, which is what
  the evidence rule below is for. libbacktrace walks the inline chains of DWARF 4 and
  DWARF 5 alike, Clang's included, so no `-gdwarf-4` request exists any more
  (libbfd 2.46 did not walk Clang's DWARF 5 chains, and the library used to add
  `-gdwarf-4` to its INTERFACE compile options under Clang with LOG_EXCEPTIONS;
  a plain Clang build then fell back to reclaiming a dead inlined frame when its
  host exited). Pinned by `LogExceptionsInlinedTest` (driver
  `inlined_traced_program.cpp`, `always_inline` frames, compiled at -O2
  unconditionally), on Clang with its default DWARF 5.
- **The evidence at an enter** (`ChainFunction`, `chain_names_function`,
  `InlineEnterEvidence`, `add_inline_reading`, `dead_records_above_hosts` in
  `frameReconcile.h`; `addressResolver::resolve_enter_site` /
  `read_chain_functions` / `function_at_entry` / `named_function` with the
  leaked `enter_site_cache()`, keyed by hook site, and `named_function_cache()`;
  `instrumentation::inline_evidence_at_enter`). The chain is read at TWO
  addresses, inside the hook's call instruction and at the first instruction
  after it, and both are SEARCHED for the entering function; the entry after
  each occurrence is a candidate for its inline host. Why not chain[0] and
  chain[1] of the chain at the call, as it was: a hook call is not reliably
  attributed to the function it belongs to. Clang gives the call the function's
  own scope, so there the chain at the call always starts at the entering
  function. GCC gives it none (`reemit_insn_block_notes` leaves an instruction
  without a scope in the current block), so the call counts as part of
  whatever precedes it: the entering function's inline-entry marker when
  nothing was scheduled in between, and the HOST as soon as the scheduler moves
  one of the host's instructions there — a constructor that sets several
  members and then constructs one (observed: the inlined block gets an empty
  first range at the marker and starts again after the call). The chain at the
  call is then [host, host's host, ...]. Taking its second entry for the host
  reclaimed the host's own live record: with LOG_EXCEPTIONS its line was
  marked `~_`, and in every build its exit hook, finding no record, popped the
  next one, so every later line of the thread sat one level too shallow per
  such call and LOG_ELAPSED durations landed on the wrong lines (yaml-cpp at
  RelWithDebInfo, GCC 13.3 and 16.2: `YAML::EmitterState::Group::Group` marked
  at every call; 168 of 38,404 calls of one trace under the wrong parent). The
  first instruction after the call belongs to the entering function's body, so
  the chain there starts where the other should have.
  WHAT is searched for: the function as the debug information names it at the
  callee's ENTRY address (`function_at_entry`: the outermost DWARF function
  there, the symbol table's name where DWARF has none). That is the name a
  chain has for an inlined copy of the function, since both lead to one DWARF
  entry. The name a trace line prints will not do: for a GCC function with
  internal linkage it comes from the symbol table, which has
  "void leave<int>(int)" where DWARF has "leave<int>", and
  "run<host(int)::{lambda()#1}>" where DWARF has "run<host(int)::<lambda()> >".
  A first version searched for the printed name, never found such a function
  and left its dead records in place (a staircase in a retry loop whose leaf is
  a static function template). An entry names the entering function when the
  base names agree and, where both are linkage names, the demangled signatures
  agree too — that tells a delegating constructor or a forwarding overload
  from its target. (The linkage names themselves can differ for one function:
  GCC's DWARF has "C4" for an inlined constructor and "C2" for its out-of-line
  copy; demangled they read the same.) GCC's internal-linkage functions have
  bare DWARF names and stay ambiguous among their overloads.
  Rules: no chain names the function → nothing is known, nothing is touched (as
  with an empty chain); some chain contains it twice → it may be inlined into
  itself, the retry-loop rule is skipped; several host candidates → only the
  records above ALL of them go (the minimum of the per-candidate counts: what a
  wrong candidate would reclaim on top is exactly what may be alive, and a
  candidate without a record means nothing is known).
  The rule runs for EVERY frame whose level equals the top record's, logged or
  not, before the trace file is looked at, like the rule it replaces. Under
  Clang the inlined std functions push records without writing lines; a dead
  record left under one of them would be shielded from every later rule (a
  constructor called inside `std::make_unique` drawn under a frame an
  exception had left) and, in a loop that only calls such functions, pile up
  (one record per round). A first version ran the rule for logged frames only
  and did exactly that.
  Cost: one resolver lock per such enter, as before (the per-thread front
  caches do not cover it). A first sight of a hook site makes three DWARF
  lookups where the old rule made one, and `named_function` memoizes each
  function by the name it was reported under: the same few functions appear in
  the chains of thousands of sites, and demangling a template-heavy name costs
  more than the lookup that produced it. Measured with callgrind on a traced
  yaml-cpp parse built with Clang at RelWithDebInfo: 551 million instructions,
  against 650 million with the rule it replaces (a first version without the
  memo needed 913 million). Entries are bounded by the distinct functions in
  the chains read.
  Namesakes (`InlineEnterEvidence::found_by_base`, `InlinedCopies`,
  `add_inlined_copies`, `may_be_one_inlined_copy`, `namesake_may_be_running`
  in `frameReconcile.h`; `addressResolver::resolve_inlined_copies` with the
  leaked `inlined_copies_cache()`, `instrumentation::inlined_copies_at_enter`;
  `FrameRecord::hook_site`). When BOTH chains start at the host, the
  entering function is in neither. That is harmless as long as no entry is
  taken for it, and GCC's bare names make it harmful: a host with the entering
  function's base name IS taken for it, the host's own host becomes the only
  candidate, and the running host's record was reclaimed. Both chains start at
  the host when the first instruction after the hook call is not the entering
  function's either, which happens when nothing of its own follows: a
  constructor with nothing to do, whose exit hook comes next (an instruction
  without a location again). Two types of one name in an anonymous namespace,
  one a member of the other, reproduce it with GCC 13.3 and 16.2: the outer
  constructor's line was marked `~_`, lost its duration, and the inner
  constructor sat beside it. Lambdas in lambdas did not hit it in any probe.
  What tells the running host from a dead frame of the same name is WHICH
  inlined copy it is. libbacktrace reports with every chain entry but the
  innermost the place where the entry before it was called (`DW_AT_call_file`
  and `DW_AT_call_line` of that inlined copy, the same for every address inside
  the copy). `read_chain_functions()`, when asked for them, hashes those
  places, from an entry's own call site outward to the physical function, into
  one number per entry, and `resolve_inlined_copies(hook_site, callee)` keeps
  the numbers of the entries the evidence takes for the entering function
  (`InlinedCopies::numbers`; `incomplete` when an occurrence had none).
  Every record keeps the return address of its own enter hook's call
  (`hook_site`), which with its callee is all the resolver needs to answer the
  same question for the record's frame. The rule: when the function was found
  in a chain by its base name alone (one side had no signature), and one of
  the records about to be reclaimed has that base name, ANOTHER callee, and
  may be one of those copies (the two lists share a number, or one of them is
  not known in full), nothing is reclaimed. The running host shares the
  number because the entry taken for the entering function is the host's own
  copy; a dead namesake was called from another place. The copies are read
  LAZILY, only when records are about to be reclaimed, the function was found
  by its name alone and a record has that name: read at every enter (a first
  cut of this) they cost 1.7 % more instructions on a traced yaml-cpp parse
  under Clang, and 4.8 % when the places were joined into a text before
  hashing. A first version without
  the copies kept every namesake, and a review showed what that cost: three
  lambdas of one function that each leave by longjmp became a staircase, and
  under Clang a function with C linkage entered after a C++ function of its
  name had thrown sat under it. The exception keeps retry loops right: when a
  record of the entering function itself (the same callee) is among the
  records, the function was entered before in this physical frame and did not
  return, so that frame and what was entered inside it are dead, the namesake
  above it included (a retry calls from the same place, so the copies cannot
  tell there). The price that is left: two different functions of one name
  with internal linkage, inlined into one function and called on the SAME
  source line there (DWARF records no column for an inlined call that
  libbacktrace reports), the first left without its exit hook and the second
  entered right after it. The second is drawn under the first until the host
  makes its next traced call or returns. Clang's DWARF has a signature for
  every C++ function, so there it takes a function with C linkage among the
  two. Cost: one pointer per record and one store per push; everything else
  runs only when a record of the entering function's name is about to be
  reclaimed. Counted with callgrind on the traced yaml-cpp parse: 572.6 against
  571.3 million instructions under Clang, 530.8 against 530.7 million under GCC.
  Still open: (a) a function GCC inlines into ITSELF, entered where both chains
  start at its outer copy. The chains then show it once, and the outer copy's
  record has the entering frame's callee, caller and level, which is what a
  dead retry frame looks like. Not reproduced: in the recursive probe every
  chain showed the function twice. (b) The retry exception would give up a
  running host if an earlier frame of the entering function, dead before the
  host was entered, were still among the records when the function is entered
  inside the host where both chains start at the host. The dead frame has to
  survive the host's own enter for that, which takes the same-line coincidence
  of the price on top. A probe of the review showed it with the first version
  of the rule and `-gno-statement-frontiers`; with the copies it is drawn
  right, where the code before the rule marks the running host.
  A third limit is gone since the rule on hook calls: a retry loop in which
  one overload does nothing but call another of the same name was drawn as a
  staircase, because the chain after the call starts inside the callee and
  reads as if the function were inlined into itself (scenario K of the driver
  below). The evidence is cached per hook site
  like every other answer of the resolver, so `dlclose` + `dlopen` at the same
  addresses serves stale evidence. Pinned by
  `InlinedConstructorTest` and `InlinedConstructorMarksTest` (driver
  `inlined_constructor_traced_program.cpp` at -O2: the constructor shape, a
  delegating constructor, a forwarding overload with internal linkage, an
  inlined function entered right after an inlined one jumped out — the case the
  rule exists for —, a retry loop whose leaf is a static function template,
  a template called with a lambda, and the four namesake shapes: the running
  host, the dead namesake called from another line, the retry loop through two
  functions of one name, and the dead namesake called on the same line; the
  first shape and the running host fail on the unfixed code
  with GCC, not with Clang) and by the unit tests of the evidence functions.
- **The names on the records** (`CachedName::function`, `FrameRecord::function`,
  `ResolvedFrameView::callee_function`). The rules above find a record by its
  function and compare it with functions from the debug information:
  chain entries, the function a call site lies in. Two things follow.
  (1) The record's function is named by the debug information too.
  `resolve_function_name()` takes the outermost DWARF function at
  the callee's entry address where there is one; its name differs from the printed one
  for GCC's internal-linkage functions (printed from the symbol
  table, which has the parameter list). Function templates make the difference
  matter: the symbol table has "void leave<int>(int)" and, for a template
  called with a lambda, "run<host(int)::{lambda()#1}>", DWARF "leave<int>" and
  "run<host(int)::<lambda()> >". `function_base_name` also drops a return type
  that the last "::" did not cut off: "void leave<int>" used to be the base
  name of a template at global scope.
  (2) A frame that is NOT LOGGED has a name as well. Under Clang the std
  functions inlined into user code run the hooks and push records, the name
  filter drops their lines, and each is the inline host of whatever is inlined
  into it. Their records had no name, so the search for such a host went past
  it and stopped at the next record of that base name below — a user function
  named like the std function it calls. `YAML::Scanner::empty()` inlines
  `std::queue::empty()`, which inlines `std::deque::empty()`: at the enter of
  the last, the host "empty" was taken to be `Scanner::empty()`, the live
  record of `std::queue::empty()` above it was reclaimed, that function's exit
  popped the record of `Scanner::empty()`, and every exit after it the record
  of the frame below (yaml-cpp at RelWithDebInfo with Clang: 818 of 58,357
  calls of one trace under the wrong parent, 764 lines with no indentation
  left). The name cache therefore keeps the function of a filtered callee as
  well (from the dynamic symbol or the looked-up name: one demangling per
  callee, once; 571 million instructions instead of 551 million on the
  yaml-cpp run above), `resolve()` hands it out together with its `false`,
  and the enter hook stores it in the record of every frame it asked the
  resolver about. A record has no function only when the resolver was not asked
  (no trace file for the thread) or nothing names the callee. Pinned by
  `InlinedStdHostTest` and `InlinedStdHostMarksTest` (driver
  `inlined_std_host_traced_program.cpp` at -O2; scenario A fails on the unfixed
  code with Clang; scenario B is a frame that is not logged, entered above a
  dead record, which needs the rule at an enter to run for every frame) and by
  the `function_base_name` unit tests.
- **Functions of one base name** (`ChainFunction`, `chain_names_function`,
  `same_function` in `frameReconcile.h`; `addressResolver::named_function` with
  the leaked `named_function_cache()`). The parent rule, the rule at a catch and
  the host rule each take the first record from the top, among the records of
  one level, whose function is the wanted one. They used to compare BASE names,
  and two functions can share a base name: a `parse(text)` that forwards to
  `detail::parse(text)`, an overload that calls another overload, one lambda
  that runs another (both `operator()`). With the inner one inlined into the
  outer one and left by an exception or a jump, its dead record was taken for
  the outer function's: the match was on top, nothing lay above it, nothing was
  reclaimed, and the outer function's next calls (and with LOG_EXCEPTIONS the
  catch line) were drawn under the dead frame until the outer function
  returned. With Clang after an exception or a jump, with GCC after a jump.
  Now every function the rules handle is one `ChainFunction` of the resolver's
  table, which `named_function()` keeps per name as the debug information (or
  the symbol table) reported it: the demangled name, its base name, and whether
  the name was a linkage name, so that the demangled name is a full signature.
  A record points at its function (`FrameRecord::function`, from
  `CachedName::function`), a call site at its innermost function where the
  debug information names it (`CachedLocation::function`), a catch site at its
  innermost function (`innermost_function_at()`), and the evidence at an enter
  at its host candidates (`InlineEnterEvidence::hosts`, pointers to the entries
  of the chains, which `read_chain_functions()` hands out as pointers).
  `same_function(of_record, wanted)` is true when the two pointers are equal,
  or when the two are named the same way and the names agree: both with a
  signature and the signatures equal, or both without one and the base names
  equal. A function with a signature and one without are two functions: a
  wanted function is always named by the debug information, which names one
  function one way, with a linkage name or without. Equal pointers are the
  usual case (the record on top is the parent's or the host's, named from the
  same DWARF entry), so the comparison became cheaper: two pointers where it was
  two strings. Not equal pointers with equal signatures happen for one function
  under two linkage names (GCC's "C4" for an inlined constructor and "C2" for
  its out-of-line copy). The measured effect of all changes of history item 16
  together, counted with callgrind over 600,000 traced calls of a
  probe: 0.5 % fewer instructions with GCC and 1.4 % fewer with Clang (library
  at RelWithDebInfo), 1.8 % and 3.4 % fewer with the library at -O0; in time
  the difference is inside the spread between runs (2.0 us per traced call
  before and after with GCC, 2.7 to 4.0 us with Clang). (A first
  cut kept the host candidates as copies and compared their names: 8
  instructions more per traced call with GCC. And `utils::format_into` had
  stopped being inlined into the enter hook once the hook had grown, 29 more;
  it is `always_inline` now.)
  What signatures there are: Clang's DWARF has a linkage name for every C++
  function, GCC's for every function with external linkage. GCC's functions
  with internal linkage (static, anonymous namespace, lambdas) and all C
  functions have a bare name, and two such functions of one base name share
  one entry of the table: the case remains for them (5 lines one level too
  deep in a probe with two functions of an anonymous namespace and a longjmp,
  old and new alike; README lists it). The same functions with Clang: right.
  What the old confusion had hidden. The comparison by base name stopped at a
  record of the wanted name on top of the records, whichever function that
  was, and in four places that had kept a running frame alive by accident. A
  second independent review found three of them in a first version of this
  change, which went past the record on top and then reclaimed it, and a third
  review the fourth.
  (1) A wanted function that has no record at all. With GCC the standard
  library is not instrumented, so `std::less<Key>::operator()`, which calls
  the program's `operator<`, is the function a call site lies in and nothing
  more. The first version let a bare name match any signature: a lambda
  further down, a bare "operator()" in GCC's debug information, was taken for
  the std function, and a functor running above the lambda was reclaimed.
  Hence the rule for a signature on one side only. The comparison by base name
  had made the same mistake where a lambda's frame held a function of ANOTHER
  name (the review's probe with a `std::set` lookup: 6 lines at a wrong depth
  before, none now).
  (2) libbacktrace lost an inlined function behind an empty range and named
  the function around it for a call site (correction (6) under "The
  corrections to libbacktrace"). Where that function had the inlined one's
  base name, the old comparison found the inlined one's record on top.
  (3) The rule at a catch took the symbol table's function where the debug
  information names none (see "Inline chains"). Where that function had the
  base name of a catcher inlined into it, the same.
  (4) The reader could not read every name. With GCC's `-flto` the out-of-line
  code of a constructor of a type with internal linkage had no name in the
  debug information (correction (7) under "The corrections to libbacktrace").
  Its record was then named from the symbol table, with a signature, while an
  inlined copy of the same constructor had its bare name from the debug
  information. The rule for a signature on one side took the two for two
  functions; the comparison by base name had matched them. Three small
  programs built with `-flto` were right before and wrong with (1) to (3)
  alone: a call after a C function that LTO inlined into such a constructor
  had been left by an exception, a function of the constructor's base name
  underneath it, and a catch inside the constructor.
  (2), (3) and (4) hit functions of different names before as well; each got a
  correction of its own, which this change needs. Measured with all of them,
  the library before against the library after: 1,401 generated programs
  (functions of one name with external and with internal linkage, exceptions,
  jumps, destructors, recursion), each built by GCC and Clang without and with
  optimization, and 201 of them again at -O3, had 4,735 lines at a wrong depth
  and 60 false marks before and none after, and no program got worse. Another
  101 built with `-flto` had 1,611 and 289 before (nearly all in the GCC builds
  with optimization) and none after.
  Stripped of their debug information, every one has the same number of wrong
  lines before and after. The traces of yaml-cpp's `parse` on eight inputs,
  five of them malformed so that exceptions unwind, are identical before and
  after in all four configurations, with and without the marks (23.4 million
  lines). spdlog's example, whose runs differ by themselves, has the same pairs
  of parent and child in 23 of 24 comparisons; in the 24th, one run of the
  library before had 24 pairs more, which three repeats did not show again. For
  `-gsplit-dwarf` see the rule at a catch under "Inline chains".
  Pinned by `SameNameHostTest` and `SameNameHostMarksTest` (driver
  `same_name_traced_program.cpp` at -O2: another namespace with an exception,
  another namespace with a longjmp, another overload with a longjmp, one
  lambda that runs another with an exception, and a lambda that runs a functor
  which compares through `std::less`; with the base-name comparison 7 of its
  51 lines sit one level too deep with GCC and 13 with Clang, and with a bare
  name taken for any signature the functor of the last scenario is reclaimed
  while it runs) and by the unit tests of `same_function`.
- **Naming the innermost function for the reconciliation**
  (`addressResolver::innermost_base_name`, used for `CachedLocation::function_base`
  and for the innermost entry of an inline chain): the DWARF name whenever DWARF
  names the function, the symbol-table name otherwise. Inside inlined code the
  symbol table only knows the physical HOST, and the printed-name rule
  (`function_name_of`) prefers the symbol table unless DWARF gives a mangled
  `DW_AT_linkage_name` (to keep a static function's parameter list). No C
  function has one (C names are not mangled), and on GCC no internal-linkage
  C++ function has one (static, anonymous namespace, lambdas), so that rule
  would name the host. A call made from such an inlined function then matched
  the HOST's record, the live inlined parent above it was reclaimed, and every
  later exit popped the wrong record (the tree flattened for the rest of the
  thread, -O2). libbfd got this right through its lookup history: its first
  lookup inside such a function returned the host's symbol and later ones the
  DWARF name, and the inlined function's own enter hook made that first lookup
  when it read the inline chain. Pinned by
  `LogExceptionsInlinedTest.CallsFromInlinedInternalLinkageFunctionsSitUnderThem`
  (anonymous-namespace, static and lambda parents, a lambda passed to
  `std::for_each`, and a C parent from `inlined_c_part.c`). The symbol-table
  name is still what a text gets where DWARF names nothing; neither the parent
  rule nor the rule at a catch acts on it (see "Inline chains").
- **Thread-stack confinement**: `pthread_getattr_np` bounds, resolved once per
  thread inside the enter hook's barrier (the main thread's lookup reads
  /proc/self/maps). Records off the thread stack (fibers, sigaltstack) are
  never compared and a frame running off it gets the positional behavior —
  fibers stay exactly as (un)supported as before.
- `reclaim_dead_records(count, where)` pops the dead records and lowers the
  depth for the logged ones; `where` (`Reclaim::at_enter` / `at_exit` /
  `at_catch`) tells LOG_EXCEPTIONS which mark their lines get (below), and the
  `std::uncaught_exceptions()` read that decides between `!` and `~` at an
  enter runs only when there is something to mark, never on the hot path.
- `frame_level()` accepts a measured level distance only when the unwinder's
  CFA lies above the hook's frame AND on the thread's own stack; otherwise the
  site keeps the minimum distance (24 bytes), which underestimates the level
  and can only keep a dead record longer, never pop a live one.
- The exit hook sets the re-entrancy guard in every build (the level lookup's
  first sight of a hook site runs the unwinder and fills a hash map) and blocks
  cancellation only with in-place patching (`pwrite` is a cancellation point;
  the reconciliation itself has none).

**In-place markers.** The LOG_ELAPSED patch machinery (second non-O_APPEND
descriptor reopened through `/proc/self/fd`, per-thread byte cursor,
`cursor_valid`, fixed line layout) is shared: `CSLG_LINE_PATCHING` is defined
in `trace.cpp` when either option is on, and `FrameRecord` stores `line_start`
(-1 when the cursor was untrusted) plus `glyph_offset`, the offset of the tree
glyph within the line (-1 when the line has none); `patch_line_bytes(line_start,
offset_in_line, bytes, count)` is the one pwrite site. A frame that ended
abnormally gets its tree glyph patched by `mark_frame_end()`: the `|` of `|_ `
becomes `utils::FRAME_END_EXCEPTION` (`!`, the exit hook saw
`std::uncaught_exceptions()` rise: GCC's unwind path) or `FRAME_END_JUMP` (`~`,
reclaimed at an enter or exit hook: longjmp on both compilers, exceptions on
Clang). The glyph offset is `utils::tree_glyph_offset(depth, LINE_PREFIX_EXTRA)`
with `LINE_PREFIX_EXTRA` = duration column (13) + address column
(`utils::ADDR_COLUMN_WIDTH`, 27 on 64-bit) as compiled in, plus the width of the
depth number of a line deeper than 256 levels; `FormatTest.
TreeGlyphOffsetMatchesFormattedLines` pins it for every depth and column
combination. **A mark is patched only where the glyph was written.** The enter hook
does not store the depth and trust the formula: it asks
`utils::written_glyph_offset()`, which looks at the formatted line and answers with
the offset only when the bytes there are `|_`, and the record keeps that answer.
The mark of a frame whose line has no glyph at that place is not written at all.
Before, `mark_frame_end()` computed the offset from the depth, and for a line that
had been cut inside its prefix (deeper than about 660 levels, see "Indentation /
Nesting Depth") the byte landed in a later line or behind the end of the file: a
recursion 800 deep left by an exception damaged nine timestamps of its trace, one
3,000 deep left 36 damaged timestamps and 4,929 NUL bytes (a `pwrite` behind the end
of a file leaves a hole). Pinned by `DeepUnwindMarksTest`. With LOG_ELAPSED the duration field gets the same character in
byte 1 (`utils::set_duration_flag`; byte 1 is a space in every rendering,
pinned by `DurationFormatTest.FlagByteIsASpaceInEveryRendering`): `[!  1.234ms]`
for a measured exceptional exit, `[! unwound ]` / `[~ unwound ]`
(`utils::DURATION_UNWOUND` + flag) for frames whose exit hook never ran. Depth-0
lines have no glyph and are marked through the field only. Two pwrites per
abnormal exit (field + glyph); normal exits are unchanged.

Pinned in the default build by `ExceptionUnwindTest` (the marker after a catch
sits at the catcher's depth, on both compilers) and `LongjmpTest` (a jump over
two frames and a retry loop, driver `longjmp_traced_program.cpp`), and with
the option by `LogExceptionsTest` (driver `exceptions_traced_program.cpp`, all
scenario functions `noinline` so frames stay physical at every -O level) on
both compilers, including -O2 and the sanitizer builds.

### Exception Events (LOG_EXCEPTIONS)

`src/exceptions.cpp` interposes the C++ runtime's entry points and
`trace.cpp` turns each event into a line (`include/eventFormat.h`, pure and
unit-tested: `utils::EventLine`, `format_event_into`, `sanitize_what_into`;
the bridge between the two files is the internal `include/exceptionEvents.h`).

- **Interposition.** `cslg_cxa_throw`, `cslg_cxa_rethrow`,
  `cslg_cxa_begin_catch`, `cslg_rethrow_exception` and `cslg_terminate` are
  ordinary functions; the public names `__cxa_throw`, `__cxa_rethrow`,
  `__cxa_begin_catch`, `std::rethrow_exception` and `std::terminate` are WEAK
  ALIASES of them. The executable that links
  the library therefore defines those names, the dynamic linker resolves every
  call — from the program, from `libstdc++.so` itself, from any `.so` — to
  them first, and each forwards to the runtime's own implementation found once
  with `dlsym(RTLD_NEXT)`. Weak so that a program defining its own
  `__cxa_throw` still links (its strong definition wins; the alias is what
  lets `verify_interposers()` notice: the active definition is then not
  `cslg_cxa_throw`) — except in an ASan build (`__SANITIZE_ADDRESS__` /
  `__has_feature(address_sanitizer)`, `CSLG_ALIAS_LINKAGE`): Clang links its
  static ASan runtime first, that runtime defines `__cxa_throw` as a weak alias
  of its interceptor, and between two weak definitions the linker keeps the
  first, so ours would lose and no throw would be traced; sanitized builds use
  strong aliases (a program with its own `__cxa_throw` then fails to link,
  loudly). The three ABI aliases are declared inside `namespace
  __cxxabiv1`, where `<cxxabi.h>` declares them: GCC declares `__cxa_throw`
  itself at global scope (with a `void*` type_info parameter) as soon as any
  included header contains a throw expression, and Clang checks C-linkage
  declarations across namespaces, so only a declaration matching
  `<cxxabi.h>`'s own in scope and type satisfies both. The file must contain
  no throw/catch of its own and never allocates: an exception raised inside
  the `__cxa_throw` wrapper would replace the program's exception.
- **What the interposers report.** `__cxa_throw`: the type_info argument and
  the `what()` of the thrown object (`typeid(std::exception).__do_catch(type,
  &object, 1)` — libstdc++'s own handler-matching virtual — adjusts the pointer
  to the `std::exception` subobject correctly under multiple inheritance, then
  `what()`, which is `noexcept`), sanitized into a stack buffer. The `what()`
  call runs under the re-entrancy guard (`TracerScope` from `tracerScope.h`,
  the RAII scope the public API entry points hold too): an override compiled
  with instrumentation, and whatever
  it calls, would otherwise write a trace line attributed to `exceptions.cpp`
  on every throw and every catch. Pinned by
  `LogExceptionsTest.InstrumentedWhatOverrideLeavesNoLinesOfItsOwn`. `__cxa_rethrow`:
  `abi::__cxa_current_exception_type()`, no text. `std::rethrow_exception`:
  `exception_ptr::__cxa_exception_type()`, no text (the object is private to
  `exception_ptr`), suffix "via std::rethrow_exception". `__cxa_begin_catch`:
  forwards FIRST, then `__cxa_current_exception_type()`; for a native PRIMARY
  exception the thrown object follows the `_Unwind_Exception` header (Itanium
  ABI 2.4.2), so its `what()` is read the same way; a dependent exception (from
  `std::rethrow_exception`, class "GNUCC++" + 1) refers to its primary through
  a private layout, so `on_catch` reads its `what()` in `trace.cpp` by
  rethrowing `std::current_exception()` into a local handler
  (`current_exception_what()`; the interposers stay silent under the guard, so
  nothing is logged for that rethrow). The exception class is compared
  as the 64-bit INTEGER libstdc++ builds from "GNUCC++" + 0 / 1 — its bytes are
  reversed in memory on little-endian machines, a byte comparison never matches
  (the first attempt's bug). An exception object whose class is neither of the
  two was not thrown by the C++ runtime: the interposers label it instead of a
  type (`events::EventType`, a type_info or a label) — `(forced unwind)` for a
  class of 0, which is what glibc's `pthread_cancel` / `pthread_exit` unwind
  with (libstdc++ lets `catch(...)` see and rethrow it, naming no type), and
  `(foreign exception)` for any other class. `__cxa_rethrow` has no object at
  hand, so the catch interposer keeps the label of the last catch in
  `t_last_caught_label` for the rethrow line, which consumes it. Pinned by
  `LogExceptionsTest.ForcedUnwindOfACancelledThreadIsLabeledAtItsCatchAndRethrow`
  (a plain pthread worker cancelled inside a try block). The site passed to
  trace.cpp is the interposer's return address minus one, resolved by the new
  `instrumentation::resolve_site()` (the location half of `resolve_no_unwind`,
  same caches, same lock order) and the type name by
  `instrumentation::demangle_symbol()`.
- **Terminate.** Three detectors, each writing one terminate line
  (`events::on_terminate` with a `TerminateReason`) and setting the per-thread
  `t_terminating` flag first, so that the terminate handler's own rethrow and
  catch (the default one does that to print its message; a custom one may) are
  not traced. The frames active at that point keep `[  pending ]`.
  (1) *The runtime giving up.* When the unwinder finds no handler, libstdc++'s
  `__cxa_throw`, `__cxa_rethrow` and `std::rethrow_exception` call
  `__cxa_begin_catch` themselves ("terminate is a handler", in the runtime's own
  words) and then `std::terminate()`; an exception that cannot leave a
  `noexcept` function does the same through `__cxa_call_terminate` (GCC 13 and
  later), and a call site without unwind information through
  `__gxx_personality_v0`. The catch interposer recognizes these five by the
  caller's address lying inside them (`catch_means_terminate`: code ranges from
  `dladdr1(..., RTLD_DL_SYMENT)` on libstdc++'s OWN definitions — looked up in
  the library that defines the RTLD_NEXT `__cxa_begin_catch`, which no
  sanitizer intercepts; under GCC ASan the RTLD_NEXT `__cxa_throw` is libasan's
  interceptor, whose range would never match — resolved once, on the first
  catch): `!! terminate <type> "<what>"  (no handler found)` or `(thrown across
  a noexcept boundary)`, column `[ terminate]`, no site.
  (2) *Clang's stub.* Clang's noexcept landing pads call a hidden function in
  the executable, `__clang_call_terminate`, instead of `__cxa_call_terminate`.
  `on_catch` in `trace.cpp` sees that the resolved catch site's function name
  (`caller_function_base`, from the symbol table) is that stub, reclaims every
  record at or below the stub's level (the frames the exception unwound: GCC
  ran their exit hooks before its landing pad, Clang did not — the stub now
  occupies that stack slot, so nothing at its level can be alive), writes the
  noexcept terminate line instead of a catch line and returns true so the
  interposer marks the thread.
  (3) *`std::terminate` itself*, the fifth interposed entry point
  (`cslg_terminate`, alias of `_ZSt9terminatev`), for every remaining path: the
  program calling it in a handler or with no exception, a `std::thread` whose
  function threw, a noexcept violation compiled by GCC before 13:
  `!! terminate <type> "<what>"  (std::terminate called at: file:line)` with the
  call's site (and an address column entry under LOG_ADDR), the type from
  `__cxa_current_exception_type()` and the `what()` read like a dependent
  exception's (`current_exception_what()`); with nothing being handled the type
  reads `(no active exception)`, or `(exception in flight)` when one is
  uncaught. GCC's `__cxa_call_terminate` bypasses `std::terminate()` (it calls
  the handler directly), which is why (1) is not redundant with (3). Probed
  through every path on both compilers (`throw;` and `std::rethrow_exception`
  without an outer handler, noexcept functions and throwing destructors during
  unwinding, `std::thread`, custom handlers, a throw across `qsort`, direct
  calls); pinned by the six `LogExceptionsUncaughtTest` modes.
- **trace.cpp side.** `events::on_throw` / `on_catch` / `on_terminate` run with
  the re-entrancy guard set, cancellation blocked and an exception barrier
  (like the hooks) and write the line through `write_event_line()` at depth
  `current_stack_depth + 1`, advancing the byte cursor like a call line.
  `on_catch` first derives the catcher's level from the interposer's return
  and frame addresses (`frame_level()`, same cache as the hooks) and reclaims
  every record below it (`dead_records_on_catch`) marked `!` — this is where
  Clang's unwound frames are reclaimed and marked, at the moment of the catch.
  The enter hook likewise marks records it reclaims with `!` when
  `std::uncaught_exceptions() > 0` (a destructor running during unwinding
  reclaims the frames the exception already left) and `~` otherwise.
  `inside_tracer()` exposes the guard so the interposers forward silently for
  the tracer's own exceptions and handlers (the hooks' barriers,
  `get_call_stack()`'s throw).
- **Startup check.** `trace_begin()` calls `events::verify_interposers()`:
  for each of the five names, if `dlsym(RTLD_DEFAULT)` is not our function →
  one stderr WARNING (events through that name are not traced); else if
  `dlsym(RTLD_NEXT)` finds nothing → `cannot_forward()`: FATAL + abort, which
  is the `-static-libstdc++` / fully static case (no runtime definition to
  forward to, the program would otherwise die unexplained at its first throw).
  The root CMakeLists warns at configure time when the global flags contain
  `-static-libstdc++` or `-static` with LOG_EXCEPTIONS on.
- **Sanitizers.** GCC's `libasan.so` and Clang's static ASan runtime both
  define WEAK interceptors of `__cxa_throw` (and `_Unwind_RaiseException`)
  whose only job is `__asan_handle_no_return()`; TSan/UBSan define none. Our
  definition wins in both cases. GCC: RTLD_NEXT from the executable reaches the
  interceptor in libasan.so, chain intact. Clang: the interceptor is inside the
  executable and RTLD_NEXT skips it, so every throw wrapper calls
  `__asan_handle_no_return` itself through a weak reference. The full suite
  passes under GCC and Clang ASan+UBSan and TSan.
- **Cost.** The interposers add nothing per call. A throw or catch pays one
  cached site resolution, a memoized type name (`exception_type_name()`, a
  small leaked map with its own mutex: `__cxa_demangle` allocates and costs
  microseconds) and a line write, on top of the unwinder's own microseconds;
  the first catch resolves the five give-up code ranges once. The option adds
  nothing measurable per traced call: the reconciliation it once carried runs
  in every build, and its per-call work is kept off the -O0 hot path
  deliberately (the callee's function, with its base name, is looked up once into the name cache,
  `CachedName`, and handed to the hook as `ResolvedFrameView::callee_function` —
  parsing a base name per call with `std::string_view` at -O0 cost about a microsecond —
  and `frame_level()`, inline in the hooks, consults a 256-slot direct-mapped
  front cache before the per-site hash map, which `frame_level_slow()` asks out of
  line). Measured through an external CMake consumer on the reference host (hpet
  VM, trace to /dev/null): a throw+catch pair costs about 6 µs more with the
  option than without, mostly the two event lines (README's cost table has the
  numbers).

### Output Format

Each line in `trace.out` follows this pattern:
```
[DD-MM-YYYY HH:MM:SS.mmm] |_ functionName  (called from: filename.cpp:42)
```

Nested calls are indented with `|  ` prefixes, creating a visual call tree:
```
[14-03-2021 01:12:00.231] |_ main  (called from: /build/glibc-.../csu/../libc-start.c:310)
[14-03-2021 01:12:00.231] |  |_ A::foo()  (called from: .../src/main.cpp:28)
[14-03-2021 01:12:00.231] |  |_ B::foo()  (called from: .../src/main.cpp:33)
[14-03-2021 01:12:00.231] |  |  |_ A::foo()  (called from: .../src/main.cpp:18)
[14-03-2021 01:12:00.231] |  |_ fibonacci(int)  (called from: .../src/main.cpp:23)
[14-03-2021 01:12:00.231] |  |  |_ fibonacci(int)  (called from: .../src/main.cpp:23)
[14-03-2021 01:12:00.231] |  |  |  |_ fibonacci(int)  (called from: .../src/main.cpp:23)
```

A line deeper than 256 levels keeps the indentation of level 256 and carries its
depth as a number in front of its glyph (see "Indentation / Nesting Depth"):
```
[DD-MM-YYYY HH:MM:SS.mmm] |  |  ...  |  (depth 300) |_ functionName  (called from: filename.cpp:42)
```

With optional address logging when `LOG_ADDR` is defined:
```
[DD-MM-YYYY HH:MM:SS.mmm] addr: [0x00007fff12345678] |_ functionName  (called from: filename.cpp:42)
```

With `LOG_ELAPSED` defined, a 12-byte fixed-width duration field sits between
the timestamp and the rest (compatible with `LOG_ADDR`):
```
[DD-MM-YYYY HH:MM:SS.mmm] [   1.234ms] |_ functionName  (called from: filename.cpp:42)
[DD-MM-YYYY HH:MM:SS.mmm] [   1.234ms] addr: [0x00007fff12345678] |_ functionName  (called from: ...)
```

## File Structure

```
call-stack-logger/
|-- CMakeLists.txt              # Root CMake config (project definition, run target, symbol-export rule)
|-- CHANGELOG.md                # Release notes, first entry v1.0
|-- THIRD_PARTY.md              # Every third-party component of a built program, its license and notice obligation
|-- Dockerfile                  # Ubuntu 24.04 build environment
|-- docker-compose.yml          # Build, test, coverage services
|-- README.md                   # Project overview, build instructions
|-- CONTRIBUTING.md             # Contribution guidelines
|-- CONTRIBUTOR_AGREEMENT.md    # CLA for contributors
|-- LICENSE                     # GNU AGPLv3 full text
|-- LICENSE_COMMERCIAL          # Commercial license placeholder
|-- .clang-format               # Code formatting rules (WebKit-based, 110 col limit)
|-- .gitignore                  # Ignores build artifacts, IDE files, *.out
|-- include/
|   |-- callStack.h             # addressResolver struct, get_call_stack(), resolve() API
|   |-- durationFormat.h        # utils::format_duration_12chars (LOG_ELAPSED helper), flag byte, event words
|   |-- eventFormat.h           # LOG_EXCEPTIONS: exception event lines (throw/rethrow/catch/terminate), what() sanitizer
|   |-- exceptionEvents.h       # LOG_EXCEPTIONS: internal bridge, interposers (exceptions.cpp) -> trace state (trace.cpp); not public API
|   |-- format.h                # utils::format() - formats ResolvedFrame into string
|   |-- frameReconcile.h        # LOG_EXCEPTIONS: pure frame-stack reconciliation rules (levels)
|   |-- frontCache.h            # Per-thread direct-mapped cache in front of the resolver's shared maps (no lock on a warm hit)
|   |-- prettyTime.h            # utils::pretty_time() + PRETTY_TIME_LENGTH constant
|   |-- stdSymbolFilter.h       # is_std_library_symbol() — Clang runtime std filter
|   |-- traceFilePath.h         # utils::resolve_base_trace_path + make_absolute_trace_path + build_trace_filename
|   |-- tracerScope.h           # Internal: the re-entrancy guard's save/restore pair (trace.cpp) + TracerScope RAII; not public API
|   |-- types.h                 # ResolvedFrame struct definition
|-- src/
|   |-- CMakeLists.txt          # Build config (flags, std lib exclusion, library + executable)
|   |-- backtraceExtension.c    # Includes libbacktrace's elf.c; registers one object file at its load bias (cslg_backtrace_add_file)
|   |-- backtraceExtension.h    # Internal header for the two entry points above (needs libbacktrace's backtrace.h)
|   |-- callStack.cpp           # Core implementation: object registration, symbol and line resolution
|   |-- exceptions.cpp          # LOG_EXCEPTIONS: __cxa_throw/__cxa_rethrow/__cxa_begin_catch/std::rethrow_exception/std::terminate interposers
|   |-- trace.cpp               # __cyg_profile_func_enter/exit, trace file I/O, exception event lines
|   |-- main.cpp                # Demo program exercising various C++ features
|-- third_party/
|   |-- libbacktrace/
|       |-- CMakeLists.txt      # FetchContent download of the pinned commit (SHA-256 checked), the corrected copies of dwarf.c and elf.c, static library cslg_libbacktrace
|       |-- LICENSE             # libbacktrace's BSD-3-Clause license text
|       |-- cslg_unit_addrs_overlap.h # Part of the corrected dwarf.c: makes the list of all units' address ranges searchable where they overlap
|       |-- cslg_discarded_sections.h # Part of the corrected dwarf.c: drops the address ranges and line rows that sections the linker discarded left behind, and ranges that cover no address
|       |-- config/config.h     # Hand-written configuration (replaces the configure script's output)
|       |-- config/backtrace-supported.h
|       |-- config/cslg_backtrace_rename.h # cslg_vendored_ prefix for every libbacktrace function (a static link with another copy)
|-- tools/                      # The trace tools (MIT, tools/LICENSE): Python package `runtime-eyes` = Claude Code plugin root
|   |-- README.md               # The package's PyPI page and the plugin's README (holds the registry's `mcp-name:` line)
|   |-- pyproject.toml          # Package runtime-eyes 0.1.0 (hatchling), one command `runtime-eyes`, dependency mcp==2.3.0
|   |-- server.json             # The MCP Registry entry, io.github.TomaszAugustyn/runtime-eyes (uvx runtime-eyes mcp)
|   |-- .claude-plugin/plugin.json  # Plugin manifest (name runtime-eyes, version, author, homepage, license MIT) + icon.png
|   |-- skills/runtime-eyes/SKILL.md # The skill: when to run the scripts, how to read their output, points to setup.md
|   |-- runtime_eyes/
|       |-- cslg_trace.py       # Shared reader: lines, runs, run selection, worker files, call trees
|       |-- cslg_names.py       # Short form of standard-library type names and of call sites (crash tail and digest print it)
|       |-- cslg_crash_tail.py  # What was running when the program ended and what ended it (function + CLI)
|       |-- cslg_digest.py      # A call tree shortened by fixed rules to a character budget (function + CLI)
|       |-- cslg_to_perfetto.py # Chrome Trace Event JSON for ui.perfetto.dev (function + CLI)
|       |-- setup.md            # The setup instructions: the skill points here, the MCP tool tracing_setup returns it
|       |-- cli.py              # `runtime-eyes crash-tail | digest | perfetto | mcp`
|       |-- mcp_server.py       # The MCP server (official SDK, stdio): four tools wrapping the functions above
|-- .claude-plugin/marketplace.json # The repository as a Claude Code plugin marketplace named `call-stack-logger`
|-- bench/
|   |-- CMakeLists.txt          # Cost benchmark: two generated libraries with 2000 instrumented functions each; `bench` target
|   |-- bench.cpp               # Measures warm per-call, cold per-address and first-call-per-library costs, RSS
|   |-- run_bench.sh            # Builds and runs the benchmark in 8 option combinations against any checkout
|-- tests/                      # Unit and integration tests (BUILD_TESTS=ON, top-level builds only)
|   |-- tools/                  # The trace tools' tests (python3 -m unittest discover -s tests/tools) and samples
|   |   |-- support.py          # Paths, hand-written README examples, synthetic long traces
|   |   |-- perfetto_model.py   # How Perfetto orders and nests JSON events (from its source); the exporter's tests use it
|   |   |-- test_cslg_trace.py, test_names.py, test_crash_tail.py, test_digest.py, test_perfetto.py, test_mcp_server.py, test_cli.py
|   |   |-- test_skill.py       # The skill's text against the tools: pre-approved commands, options, section names
|   |   |-- samples/            # Eight instrumented sample programs (CMake project against the checkout) + make_traces.sh
|   |       |-- traces/         # Their committed traces (*.trace, worker files, hot_loop.trace.gz, deep_recursion.trace.gz)
|   |-- CMakeLists.txt          # FetchContent for Google Test, add subdirs, the DISABLE_INSTRUMENTATION inertness test
|   |-- disabled/
|   |   |-- CMakeLists.txt      # Consumer project: one program with callstacklogger::instrumented, one without
|   |   |-- program.cpp
|   |   |-- compare_binaries.sh # The two programs must be identical byte for byte (lists NEEDED, debug sections, exports on a difference)
|   |   |-- api_program.cpp     # Links the plain target; get_call_stack() must still name its ancestors
|   |   |-- run_checks.sh       # Runs compare_binaries.sh, then api_program (what ctest executes)
|   |-- unit/
|   |   |-- CMakeLists.txt      # Unit test executable (no instrumentation)
|   |   |-- test_duration_format.cpp # Tests for utils::format_duration_12chars()
|   |   |-- test_event_format.cpp # Tests for the exception event line formatter and what() sanitizer
|   |   |-- test_format.cpp     # Tests for utils::format()
|   |   |-- test_frame_reconcile.cpp # Tests for the LOG_EXCEPTIONS reconciliation rules
|   |   |-- test_front_cache.cpp # Tests for instrumentation::FrontCache
|   |   |-- test_pretty_time.cpp # Tests for utils::pretty_time() and to_ms()
|   |   |-- test_std_symbol_filter.cpp # Tests for is_std_library_symbol() mangled-name parsing
|   |   |-- test_trace_file_path.cpp # Tests for resolve_base_trace_path + make_absolute_trace_path + build_trace_filename
|   |   |-- test_zlib_inflate.cpp # Tests for the zlib inflater of the vendored libbacktrace (the corrected copy of elf.c)
|   |   |-- zlib_inflate_hook.c # C file that hands a compressed section to that inflater through libbacktrace's test entry point
|   |   |-- test_unit_ranges.cpp # Tests for the unit lookup of the vendored libbacktrace where units' address ranges overlap (the corrected copy of dwarf.c)
|   |   |-- unit_ranges_hook.c  # C file that includes the corrected dwarf.c and asks its own functions which unit an address belongs to, and which ranges and line rows its readers keep
|   |   |-- test_discarded_sections.cpp # Tests for what the vendored libbacktrace's readers keep of the debug information that discarded sections leave behind
|   |-- integration/
|       |-- CMakeLists.txt      # Traced programs + integration test runner
|       |-- traced_program.cpp  # Instrumented single-threaded program for testing
|       |-- threaded_traced_program.cpp # Instrumented multi-threaded program (per-thread files)
|       |-- chdir_traced_program.cpp # Instrumented; chdir()s before spawning a worker (relative CSLG_OUTPUT_FILE anchoring)
|       |-- log_elapsed_traced_program.cpp # Instrumented program with usleep() sentinels for LOG_ELAPSED tests
|       |-- overflow_depth_program.cpp # Instrumented; recursion past the frame stack's initial capacity
|       |-- filtered_overflow_lib.cpp  # Instrumented shared lib, stripped post-build; its file-local helper is never logged
|       |-- filtered_overflow_program.cpp # Instrumented; same recursion with an unlogged frame at every level
|       |-- exception_traced_program.cpp # Instrumented; throw/catch through instrumented frames, and a loop that catches what an inlined function throws (both compilers)
|       |-- longjmp_traced_program.cpp # Instrumented; longjmp over two frames and out of a retry loop (reconciliation)
|       |-- hand_called_hooks_traced_program.cpp # Instrumented; calls the two hooks by hand from one place for the nested frames of a script
|       |-- deep_unwind_traced_program.cpp # Instrumented; recursions 1,000 deep left by an exception and by longjmp (lines beyond the drawn levels, their marks)
|       |-- first_cold_catch_traced_program.cpp # Instrumented at -O2, LOG_EXCEPTIONS + LOG_ELAPSED; a catch-all handler that is the first code of its compilation unit (GCC 13: no line row at its entry)
|       |-- first_cold_catch_thrower.cpp # The function that throws for it, in a unit of its own
|       |-- stray_exit_traced_program.cpp # Instrumented; calls the exit hook for a function that never entered
|       |-- type_names_traced_program.c # Instrumented C; functions whose names are also manglings of types (f, i, Ss, Pi), and one with the old name of global constructors
|       |-- split_function_traced_program.cpp # Instrumented at -O2; a function GCC splits, whose two hooks pass different callers
|       |-- exceptions_traced_program.cpp # Instrumented LOG_EXCEPTIONS driver: every kind of non-local exit + markers
|       |-- throwing_lib.cpp      # Shared lib built without instrumentation whose only function throws
|       |-- uncaught_traced_program.cpp # Instrumented, LOG_EXCEPTIONS + LOG_ELAPSED; every path to std::terminate, one per mode (terminate line), incl. a std::thread
|       |-- inlined_traced_program.cpp # Instrumented at -O2, LOG_EXCEPTIONS; always_inline thrower chain and retry leaf (inline chains)
|       |-- inlined_c_part.c    # C part of the inlined driver: a C function (no DWARF linkage name) inlined into its host
|       |-- inlined_constructor_traced_program.cpp # Instrumented at -O2; inlined constructors, a delegating one, a forwarding overload, an inlined enter after a jump, templates with internal linkage, functions of one name, a retry loop through two overloads
|       |-- inlined_std_host_traced_program.cpp # Instrumented at -O2; std functions as inline hosts (unlogged under Clang): same-named user function, unlogged frame above a dead record
|       |-- same_name_traced_program.cpp # Instrumented at -O2; a function that forwards to an inlined function of its own base name (namespace, overload, lambda), left by an exception or a longjmp; a functor in a lambda that compares through std::less
|       |-- crash_traced_program.cpp # Instrumented, LOG_ELAPSED; abort()s mid-chain (pending-placeholder crash diagnostics)
|       |-- global_dtor_traced_program.cpp # Instrumented; global object dtor calls traced code during exit()
|       |-- cancel_traced_program.cpp # Instrumented; worker thread is pthread_cancel()ed while tracing
|       |-- callstack_api_program.cpp # Non-instrumented; exercises get_call_stack() API
|       |-- stripped_caller_lib.cpp # Shared-lib fixture, stripped of symtab/debug info post-build
|       |-- stripped_caller_program.cpp # Instrumented; callback invoked from the stripped lib
|       |-- dlopen_ctor_plugin.cpp    # Instrumented shared lib with a static initializer, dlopen()ed at runtime
|       |-- dlopen_ctor_traced_program.cpp # Instrumented; dlopen()s the plugin while another thread traces cold addresses
|       |-- dlopen_plugin.cpp       # Instrumented shared lib, dlopen()ed by a relative path
|       |-- dlopen_traced_program.cpp # Instrumented; dlopen("./plugin") then chdir before first call
|       |-- separate_debug_lib.cpp  # Instrumented shared lib whose DWARF moves to a .gnu_debuglink file post-build
|       |-- compressed_debug_lib.cpp # Instrumented shared lib built with -gz=zlib / -gz=zstd (CDL_NAME prefixes the symbols)
|       |-- debug_objects_traced_program.cpp # Instrumented; calls into the two libraries above
|       |-- shared_inline_functions.h # Three inline functions that several source files of one program use
|       |-- shared_inline_traced_program.cpp # Instrumented; main file of that program (its copies of the shared functions are the ones the linker keeps)
|       |-- shared_inline_user_of_all.cpp # Uses all three shared functions: its unit lists them as one address range
|       |-- shared_inline_user_of_one.cpp # Uses the middle one: its unit's range lies inside the other units' ranges
|       |-- shared_inline_note.cpp  # The function the shared ones call, in a file of its own so that every copy of them is the same
|       |-- discarded_section_traced_program.cpp # Instrumented, position-independent, linked with --gc-sections; main file
|       |-- discarded_section_plain_caller.cpp # Compiled without debug information: code that no compilation unit describes
|       |-- discarded_section_unused.cpp # Two functions nothing calls, one very long; the linker discards them and their ranges stay in the debug information
|       |-- discarded_section_mixed_unit.cpp # One unit with a function that runs and a long one nothing calls, whose line rows stay in the debug information
|       |-- empty_range_traced_program.cpp # Instrumented at -O2; an inlined function whose call site lies behind the empty address range of an inlined constructor
|       |-- lto_origin_traced_program.cpp # Instrumented, -O2 -flto, GCC only; an out-of-line constructor of a type with internal linkage, whose name is two references away in the debug information
|       |-- split_dwarf_catch_traced_program.cpp # Instrumented, -gsplit-dwarf, LOG_EXCEPTIONS + LOG_ELAPSED; a function that catches and is inlined into its caller
|       |-- add_minidebuginfo.sh  # Strips a binary the way Fedora does: MiniDebugInfo (.gnu_debugdata) instead of the symbol table
|       |-- other_libbacktrace.c # Stand-ins for a second libbacktrace's public functions (abort when called)
|       |-- damaged_objects_traced_program.cpp # Instrumented; deleted, planted, truncated and malformed plugin copies, FIFOs under debug-file names, addresses in no object
|       |-- reload_lib_a.cpp        # Instrumented shared lib, the larger of two loaded one after the other
|       |-- reload_lib_b.cpp        # Instrumented shared lib, loaded into reload_lib_a's old code segment
|       |-- dlopen_reload_traced_program.cpp # Instrumented; loads, calls, unloads lib a, then loads lib b (re-execs without ASLR)
|       |-- test_integration.cpp # All integration tests (single/multi-threaded + API)
|-- misc/
|   |-- social-preview.png      # GitHub social preview (1280x640): name, description, real digest lines; uploaded by hand in Settings
|   |-- make_social_preview.sh  # Renders it with ImageMagick from the digest of the uncaught-exception sample
|   |-- call-stack-logger-capture.gif      # Original demo capture (kept for reference)
|   |-- call-stack-logger-capture-new.gif  # Regenerated demo capture embedded in README
|   |-- gif_generator/          # Rebuilds the demo GIF from the current codebase
|       |-- README.md           # How to recapture inputs and render the GIF
|       |-- capture_inputs.sh   # Rebuilds the demo and captures real cmake/make/trace output
|       |-- demo_source.py      # Derives each version of src/main.cpp the GIF types and builds
|       |-- render.py           # Renders VS Code-style frames and encodes the GIF
|       |-- .gitignore          # Ignores the generated inputs/ and out/ directories
|-- .github/
    |-- workflows/
        |-- ci.yml              # GitHub Actions: build, test, code coverage
```

## Key Source Files In Detail

### `include/types.h`
Defines `instrumentation::ResolvedFrame` struct with fields:
- `timestamp` (string), `callee_address` (optional void*), `callee_function_name` (string),
  `caller_filename` (string), `caller_line_number` (optional unsigned int)

Its special members (default/copy/move constructors, assignments, destructor) are
declared explicitly as `= default` with `NO_INSTRUMENT`. An implicitly-defined
special member is emitted in whichever TU first needs it; for an instrumented
program that calls `get_call_stack()` that is the user's TU, where the hooks are
on and GCC's header-path exclude list cannot help (the member has no declaring
header). Without the explicit declarations every frame the user's code destroyed
produced a `ResolvedFrame::~ResolvedFrame()` noise line on both compilers.

### `include/callStack.h`
Declares the `addressResolver` struct (named `bfdResolver` until the libbfd
replacement) with:
- `ObjectFile` record per registered object (`load_bias`, `has_symtab`, `has_dwarf`),
  `DwarfEntry` / `Lookup` (what libbacktrace reports for one address: the
  innermost-first DWARF entries and the containing symbol) and `AddressInfo`
  (a `dladdr1` result plus the load bias, taken outside the mutex)
- Static methods: `ensure_object_loaded()`, `query_address()`, `resolve()`, `innermost_base_name()`,
  `resolve_function_name()`, `resolve_filename_and_line()`, `look_up()`,
  `function_name_of()`, `get_argv0()`, `object_file_path()`,
  `mapped_object_path()`
- Static state behind lazily-initialized function-local-static accessors —
  `objects()` (registered object files), `object_load_failed()` (negative cache),
  `name_cache()` / `location_cache()` (memoization), `argv0()` — so an instrumented
  static constructor in a user TU can never reach them before their dynamic
  initialization has run (same rationale as `g_trace()` in `trace.cpp`). Each
  instance is heap-allocated and deliberately LEAKED, also mirroring `g_trace()`:
  the caches are first used during tracing (after `trace_begin` registered
  `trace_shutdown` via atexit), so plain function-local statics would be
  destroyed BEFORE `trace_shutdown` runs (exit handlers are LIFO) — i.e. before
  `shutdown_complete` gates workers out of `resolve()`, letting a worker mutate a
  map mid-destruction (UAF). Leaking removes resolver static destruction
  entirely; the kernel reclaims everything and LSan sees reachable globals as
  live. The libbacktrace state is created on first use and never freed (the
  library has no counterpart to `backtrace_create_state`; its memory comes from
  `mmap`). Only the constant-initialized `s_resolver_mutex` (constexpr ctor)
  remains a plain static.
- No third-party header: the libbacktrace state is only forward-declared
  (`struct backtrace_state;`), so a consumer's compiler never needs
  libbacktrace's headers. `backtrace.h` is included by `callStack.cpp` and
  `src/backtraceExtension.h` only.
- `NameOf { innermost_function, outermost_function }`: the hooks name a callee by
  the innermost DWARF function at its entry address (`name_cache()`),
  `get_call_stack()` names a physical frame by the outermost function at its
  return address minus one (`frame_name_cache()`, `resolve_physical_frame()`);
  the two caches never share an answer
- Per-thread front caches of `name_cache()` and `location_cache()`:
  `t_name_front` / `t_location_front`, `thread_local` static members of type
  `FrontCache` (`frontCache.h`, forward-declared here so the public header stays
  free of it), defined in `callStack.cpp`; the hooks' warm path reads them without
  `s_resolver_mutex`
- Free functions: `get_call_stack()`, `resolve()`

**Public-API re-entrancy guard (load-bearing):** both free functions hold the
per-thread `t_in_instrumentation` guard for their whole duration (RAII
`TracerScope` in `include/tracerScope.h`, backed by
`enter_no_instrument_scope()` / `exit_no_instrument_scope()` exported from
`trace.cpp`; no-op definitions exist for `DISABLE_INSTRUMENTATION` builds; the
LOG_EXCEPTIONS interposers hold the same scope around their `what()` calls).
Without it, calling `get_call_stack()` from a **Clang-instrumented** program
self-deadlocks: the resolver holds `s_resolver_mutex` while running std
container/string template code, and the linker may resolve those COMDAT
instantiations to the copies compiled in the user's instrumented TU (any TU
including `callStack.h` emits them) — the enter hook then fires mid-resolver
and re-locks `s_resolver_mutex` (observed via `unordered_map::find` inside
`resolve_no_unwind`). GCC is immune only because its compile-time
exclude-file-list keeps user-TU std instantiations hook-free. Regression-pinned by
`CallStackApiTest.WorksFromInstrumentedProgram` (runs under `timeout 10`).

### `include/format.h`
`utils::format()` takes a `ResolvedFrame` and `current_stack_depth`, produces the formatted
log line with optional address, tree indentation, function name, and caller location.
Also here, for the lines of both kinds: `MAX_DRAWN_DEPTH` (256) and `tree_prefix_into()`,
which writes the tree prefix and, beyond that depth, the depth number;
`tree_glyph_offset()` and `depth_number_width()`, the layout as a formula; and
`written_glyph_offset()`, which reads the glyph's offset from a formatted line and is
what the tracer stores for a frame's mark. `format_into()` is `always_inline`: the
enter hook is its one caller on the hot path, and GCC had stopped inlining it there
(29 instructions per traced call, counted with callgrind).

### `include/prettyTime.h`
`utils::pretty_time()` returns current time as `"DD-MM-YYYY HH:MM:SS.mmm"` string.
**Note:** Uses `localtime_r()` (thread-safe POSIX variant). Also exposes
`utils::PRETTY_TIME_LENGTH = 23` — the guaranteed output length, depended on by
LOG_ELAPSED to derive the placeholder byte offset without magic numbers.
`PrettyTimeTest.LengthMatchesConstant` enforces the constant matches actual output.

### `include/durationFormat.h`
`utils::format_duration_12chars(uint64_t ns, char out[13])` renders a nanosecond
duration into a fixed 12-byte field with auto-scaled SI units (`[ 123.456ns]`,
`[ 123.456us]`, `[ 123.456ms]`, `[ 123.456s ]`, saturating at `[  >999.9s ]`).
Also exposes the `DURATION_PLACEHOLDER` ("[  pending ]") and `DURATION_SATURATION`
constants. The 12-byte width is a hard invariant — `static_assert`s and the
`DurationFormatTest` suite enforce every code path matches it. Used only when
LOG_ELAPSED is enabled.

### `include/frameReconcile.h`
The LOG_EXCEPTIONS reconciliation rules as pure `NO_INSTRUMENT inline` templates over
any record type with `callee`, `caller` and `level` fields: `FrameKey`, `StackBounds`,
`on_thread_stack()`, `dead_records_on_enter()`, `dead_records_on_catch()`,
`exiting_record_index()`, `dead_records_from_same_hook_call()` (a frame entered again
through the hook call of a record of its level; acted on only where
`InlineEnterEvidence` shows the hook call as the entering function's own), and for
inlined frames `function_base_name()`,
`dead_records_above_match()`, `ChainFunction` with `chain_names_function()` and
`same_function()` (whether a record's function is the wanted one: the same entry of
the resolver's table, or named the same way with the same name: two signatures that
agree, or two bare names), and the
evidence at an enter: `InlineEnterEvidence`, `add_inline_reading()`,
`dead_records_above_hosts()`, and for functions of one name `InlinedCopies`,
`add_inlined_copies()`, `may_be_one_inlined_copy()` and
`namesake_may_be_running()`. `exiting_record_index()` answers "no record" with the
record count when not even the callee alone finds one. No globals, no I/O — see "Frame
Reconciliation After Non-Local Exits" for the rules and `test_frame_reconcile.cpp` for
the shapes covered.
`trace.cpp` supplies the levels (`frame_level()`) and applies the results.

### `include/frontCache.h`
`instrumentation::FrontCache<Value, SLOTS>`: a direct-mapped cache of `(key, const
Value*)` entries, `SLOTS` a power of two, indexed by Fibonacci hashing of the key
(the top bits of the key times the 64-bit golden-ratio constant, so that addresses
that differ in their low bits only spread over the slots). `find()` returns the
pointer stored for a key or nullptr, `store()` overwrites the slot. Plain data, no
constructor, no destructor: a `thread_local` instance is zero-initialized in TLS
and never destroyed. The resolver keeps one per thread in front of `name_cache()`
and `location_cache()` (see "Symbol Resolution Pipeline"); the values are pointers
to those leaked maps' nodes, valid for the process lifetime, which is why no
synchronization and no invalidation is needed. Unit-tested in
`test_front_cache.cpp`.

### `include/traceFilePath.h`
Three pure `NO_INSTRUMENT inline` helpers used by `trace.cpp` to compute per-thread trace
file paths:
- `utils::resolve_base_trace_path(const char* env_value)` — returns `env_value` if
  non-null/non-empty, else `DEFAULT_TRACE_FILENAME` ("trace.out")
- `utils::make_absolute_trace_path(path, cwd)` — prefixes a relative `path` with `cwd`
  (no doubled `/` when cwd is the root); returns `path` unchanged when it is already
  absolute or when `cwd` is null/empty (`getcwd()` failed). The `getcwd()` call itself
  stays in `trace_begin()`
- `utils::build_trace_filename(base, is_main, tid)` — returns `base` unchanged for the
  main thread, or `base + "_tid_<tid>"` for worker threads

Pure: no globals, no I/O, no syscalls — unit-tested in `test_trace_file_path.cpp`.

### `include/stdSymbolFilter.h`
`instrumentation::is_std_library_symbol(const char* mangled_name)` — checks an
Itanium C++ ABI mangled name for known std library / C++ ABI runtime prefixes
(see "Excluding Standard Library" above for the pattern table). Pure string
parsing with no dependencies; compiled on both compilers so
`test_std_symbol_filter.cpp` covers every pattern regardless of toolchain, but
consulted only under `#ifdef __clang__` in `callStack.cpp` (GCC excludes std
headers at compile time). Applied both to `dladdr()`'s `dli_sname` and to the
symbolizer's name in `resolve_function_name()` — the latter catches
symbols with no (or a different, nearest-exported) dynamic symbol.

### `src/backtraceExtension.c`
The extension of libbacktrace: includes `elf_corrected.c`, the copy of the pinned
`elf.c` with the corrected zlib inflater that configure writes into the build tree, and exports
`cslg_backtrace_create_state()` (a THREADED state with the lazy executable
discovery disabled, one per object file) and
`cslg_backtrace_add_file(state, path, load_bias, …)` (registers one ELF file
at its load bias through the internal `elf_add()` and installs the lookup
functions). Every file `elf.c` opens goes through `cslg_open_checked()`
(relative names against the last opened file's directory, regular files only,
the layout check). Compiled into the `cslg_libbacktrace` static library in
place of `elf.c`, with hidden visibility, every libbacktrace function renamed
(`cslg_vendored_` prefix, `config/cslg_backtrace_rename.h`: hidden visibility
keeps the symbols out of the dynamic symbol table but not out of a static link
with another libbacktrace, where `backtrace_pcinfo` & co. would be defined
twice), `-O2` in every build type and the sanitizer flags of the build. See
"Symbol Resolution Pipeline" for why it exists and what the open does.

### `src/callStack.cpp`
The core implementation. Key functions:
- `demangle_cxa()` - Wraps `abi::__cxa_demangle` with RAII; `demangle_function_name()` -
  the same for the name of a function, only when `is_mangled_name()` says the demangler
  reads it as a name, every other name as it is
- `collect_pcinfo()` / `collect_syminfo()` - The C callbacks libbacktrace invokes
  (copy the strings, catch everything)
- `addressResolver::ensure_object_loaded()` - Creates the object's own libbacktrace state and registers the object file at its load bias once, caches by `dli_fbase`
- `addressResolver::query_address()` - `dladdr1(RTLD_DL_LINKMAP)`: the `Dl_info` plus `link_map::l_addr`, outside the mutex
- `addressResolver::look_up()` - `backtrace_pcinfo` (innermost first) + `backtrace_syminfo` for one address
- `addressResolver::function_name_of()` - BFD's name rule: DWARF linkage name, else the symbol table's name unless it only repeats the DWARF name or adds a clone suffix
- `addressResolver::resolve_function_name()` - Resolves callee address to demangled function name,
  and gives the base name the frame's record carries where that is not the printed name's: the
  debug information's name for the function, and the name of a callee the std filter drops
- `addressResolver::resolve_filename_and_line()` - Resolves caller address to source file and line.
  A DWARF position needs a file and a non-zero line (libbacktrace reports a
  compilation unit's file with line 0 for an address no line row covers); anything
  less degrades through the same fallbacks as no debug information
  (`func:???` → dynamic symbol's name → `<unknown function>`)
- `addressResolver::resolve()` - Entry point for the hooks: steps the hook's return-address
  argument back one byte into the call instruction, then delegates to `resolve_no_unwind()`
- `addressResolver::resolve_no_unwind()` - Memoized callee-name + caller-location resolution
  on two addresses taken verbatim (shared by the hooks and `get_call_stack()`)
- `addressResolver::get_argv0()` - Reads `/proc/self/cmdline` for executable path
- `addressResolver::object_file_path()` - Picks the file to register: `/proc/self/exe` for
  the main executable (PATH-found argv[0] is no path), else the mapping's absolute path from
  `mapped_object_path()` (`/proc/self/maps`, immune to a relative `dlopen` path + later
  `chdir`), else `dli_fname`
- `get_call_stack()` - Uses `backtrace()` to build the full call stack (room for 1000
  frames first, doubled while `backtrace()` fills it — no depth limit);
  each frame goes through `addressResolver::resolve_physical_frame(return_address,
  caller)`, which names the frame after the OUTERMOST function at `return_address - 1`
  (`NameOf::outermost_function`, cached in `frame_name_cache()`). The hooks keep the
  innermost rule and `name_cache()`: a callee's ENTRY address names the function
  itself there (BFD's choice, byte for byte), while a RETURN address at -O2 often
  sits in a helper inlined right after the call — the range-for's iterator
  constructor after `get_call_stack()`, an ostringstream constructor — and the
  innermost function would name the frame after the helper (it did, under BFD
  too; the API drivers used to keep their printing in separate noinline
  functions to dodge it). The one-byte step back also keeps a call that ends a
  function from naming the frame after the function that follows it
- `resolve_site()` / `addressResolver::resolve_location()` - Location-only lookup of an
  instruction address (a throw or catch site) through the location cache, via
  `resolve_event_site_location()`: `resolve_filename_and_line()` plus a check that the
  line row covering the address did not leak across a symbol boundary. GCC 13 at -O2
  gives a landing pad's entry (the `call __cxa_begin_catch`, first instruction of the
  function's cold partition) no location, so the row of the code before it in
  `.text.unlikely` — another function's line — covers it; the symbol table bounds
  what the line table cannot: when the line at the containing symbol's first byte
  (`backtrace_syminfo`'s `symval`) equals the line at the byte before the symbol, the
  row leaked, and the site is taken from the first instruction after the call (the
  handler's first statement, resolved to its outermost inline frame), or left without a
  line when that leaks too. Where NO row covers the entry (the handler is the first
  code of its compilation unit that has a line, so nothing of the unit lies before
  it), the site of a catch gets the handler's first statement in the same way:
  `SiteCall::returns_into_its_handler`, which `on_catch` passes, says that the call at
  the site returns, so the next instruction is the handler's. The sites of the other
  events keep their `function:???` there, since the calls behind them do not return
  and what follows one of them is some other code. Pinned by `FirstColdCatchTest`
  (GCC 13: `caught at: cold_catch_catcher(int) [clone .cold]:???` without it).
  GCC 16 and Clang give the entry the clause's line, so the
  check changes nothing there. Found by CI's GCC RelWithDebInfo job on Ubuntu 24.04
  (`LogExceptionsTest.CatchLinesNameTypeMessageAndExactSite`), which still passes with
  the symbol table read through libbacktrace (BFD's walk also counted zero-size and
  NOTYPE symbols and a section's first byte as a stop; neither matters for a landing
  pad, which sits at the start of a sized FUNC symbol); `demangle_symbol()`
  - the public demangler (LOG_EXCEPTIONS event lines); `innermost_function_at()` /
  `addressResolver::resolve_innermost_function()` - the innermost function at an address
  as the debug information names it, memoized (the function that caught, for the
  reconciliation of inlined frames at a catch; null where the address has no DWARF
  location or the debug information names no function for it);
  `inline_evidence_at_enter()` / `addressResolver::resolve_enter_site()` - what the two
  chains around an enter hook's call say about the entering function (`InlineEnterEvidence`),
  memoized per hook site; `function_at_entry()` names that function as the debug
  information does at its entry address, `read_chain_functions()` gives each chain with
  full names and, when asked, per entry the number that tells which inlined copy it is (a
  hash of the call sites DWARF records for the copy and for every copy around it),
  and `named_function()` memoizes the demangled form of every name the two see;
  `inlined_copies_at_enter()` / `addressResolver::resolve_inlined_copies()` - which inlined
  copies the entries taken for the entering function are, read only when the namesake rule
  asks and memoized per hook site
- The location cache stores `CachedLocation { file, line, function_base,
  function }`: the base name of the innermost function containing each
  call site rides along with the location and reaches the enter hook as
  `ResolvedFrameView::caller_function_base`, together with the function itself where the
  debug information names it (`caller_function`, null otherwise; a name from the symbol
  table is the physical function's and names no frame's parent)

### `src/exceptions.cpp`
The LOG_EXCEPTIONS interposers (`cslg_cxa_throw`, `cslg_cxa_rethrow`,
`cslg_cxa_begin_catch`, `cslg_rethrow_exception`, `cslg_terminate` with the public
names as weak aliases), the `what()` extraction, the terminate detection and
`events::verify_interposers()`; compiles to nothing without the option or with
`DISABLE_INSTRUMENTATION`. Talks to `trace.cpp` only through `include/exceptionEvents.h`
(`events::on_throw` / `on_catch` / `on_terminate` / `inside_tracer`). See "Exception
Events (LOG_EXCEPTIONS)" in the Architecture section.

### `src/trace.cpp`
The instrumentation entry points:
- `trace_begin()` - Constructor: captures the main TID, resolves the base path,
  registers `trace_shutdown` via `atexit()`, runs the LOG_ELAPSED drift guard.
  Opens NO file — every thread's file (main included) is opened lazily on its
  first traced call, so API-only consumers never get a stray trace file
- `trace_shutdown()` - atexit handler: flushes every registered thread's file, clears
  the registry, sets `shutdown_complete` (no `trace_end` destructor exists — it was
  removed as dead code; see the comment in trace.cpp)
- `__cyg_profile_func_enter()` / `__cyg_profile_func_exit()` - The hooks: read their return
  address, their frame address and the frame pointer saved there, and hand them to the two
  functions below. They have no locals and, on x86-64, pass all five arguments in
  registers, so the compiler has no reason to realign their stack through a register, and
  they are noinline, so that link-time optimization cannot move them into the
  instrumented functions (see "Level = canonical frame address" for why both matter)
- `enter_hook()` - Resolves, logs function entry, pushes to resolution stack
- `exit_hook()` - Pops resolution stack, decrements depth if frame was logged
- Guarded by `#ifndef DISABLE_INSTRUMENTATION`

### `src/main.cpp`
Demo program testing instrumentation with:
- Static member method (`A::foo()`)
- Lambda expressions
- Constructor (`B::B()`)
- Non-static methods with STL usage (`B::foo()` with `std::sort`)
- Constexpr function (`fibonacci(6)`)
- Variadic function templates (`print()`)
- Inline function (`cube()`)

## Build System

### CMake

```bash
mkdir build && cd build
cmake ..                                    # Default logging
cmake -DLOG_ADDR=ON ..                      # Include addresses in output
cmake -DLOG_EXCEPTIONS=ON ..                # Reconcile the frame stack after exceptions / longjmp
cmake -DDISABLE_INSTRUMENTATION=ON ..       # No instrumentation at all
make                                        # Build
make run                                    # Build and run (generates trace.out)
```

### Compilation Flags

| Flag | Purpose |
|------|---------|
| `-finstrument-functions` | Enable function entry/exit hooks (user code, both compilers) |
| `-finstrument-functions-exclude-file-list=...` | Exclude std lib and project headers (GCC only) |
| `-Wl,--export-dynamic-symbol=<hook>` (×2, +5 interposers with LOG_EXCEPTIONS) | Export the hooks (plugins loaded with `dlopen` bind to them) and the interposed runtime entry points; `-rdynamic` with `CSLG_EXPORT_ALL_SYMBOLS=ON` or a linker without the option |
| `-Wl,--undefined=<hook>` (×2, through `callstacklogger::instrumented` only) | Make the linker take the two hooks from the library even when no object file has asked for them yet. A program built with GCC's `-flto` has not: the calls are written at link time. GNU ld 2.42 and gold then bound them to glibc's own empty hooks and the program ran untraced (`cslg_require_hooks()` in the root CMakeLists) |
| `-g` | Debug symbols (DWARF: file and line numbers, inline chains) |
| `-Wall` | All warnings |
| `-std=c++17` | C++17 standard (for `std::optional`, structured bindings, etc.) |

### Preprocessor Defines

| Define | Effect |
|--------|--------|
| `LOG_ADDR` | Include function addresses in trace output |
| `LOG_ELAPSED` | Record per-function duration via in-place pwrite() patching of a 12-byte placeholder spliced after the timestamp. See "Per-function timing" below. |
| `LOG_EXCEPTIONS` | Trace throw/rethrow/catch/terminate as event lines and mark the lines of the frames an exception or a longjmp left (the frame reconciliation that keeps the tree exact runs in every build). Needs the shared libstdc++. See "Frame Reconciliation After Non-Local Exits" and "Exception Events" above. |
| `DISABLE_INSTRUMENTATION` | Compile without any instrumentation hooks; `callstacklogger::instrumented` then contributes nothing (API users link `callstacklogger::callstacklogger`) |
| `CSLG_EXPORT_ALL_SYMBOLS` (CMake option) | Link tracing programs with `-rdynamic` instead of exporting only the hooks |
| `BUILD_BENCH` (CMake option) | Add the `bench` target (top-level builds) |


### Link Dependencies

| Library | Purpose |
|---------|---------|
| `cslg_libbacktrace` (static, built from the vendored sources, linked PRIVATE) | Symbol table and DWARF reader (libbacktrace), with hidden symbols |
| `-ldl` (`CMAKE_DL_LIBS`) | Dynamic linking (`dladdr1`) |
| `Threads::Threads` | `pthread_setcancelstate` in the hooks |

No binutils library: `-lbfd`, the zstd probe and `binutils-dev` / `binutils-devel` /
`libzstd-devel` are gone. libbacktrace decompresses zlib- and zstd-compressed debug
sections itself.

### System Requirement

- CMake 3.14, a C++17 compiler (GCC or Clang), glibc; network access at configure
  time for the pinned libbacktrace download (or `FETCHCONTENT_SOURCE_DIR_CSLG_LIBBACKTRACE`
  pointing at a local copy). `libc6-dbg` (Debian/Ubuntu) is optional and gives libc
  frames a file and a line. The test suite uses `objcopy` and `strip` (shipped with
  the compiler) for its fixtures.

### Library Targets

The build produces three CMake targets:

- `callstacklogger` (static library, position-independent, plus alias
  `callstacklogger::callstacklogger`) — the library itself (`callStack.cpp` +
  `trace.cpp` + `exceptions.cpp`, with `cslg_libbacktrace` linked PRIVATE). As an
  INTERFACE it propagates `-g`, the exported-symbol link options
  (`cslg_set_consumer_link_options()` in the root CMakeLists: `--export-dynamic-symbol`
  for the two hooks and, with LOG_EXCEPTIONS, the five interposers; `-rdynamic` as the
  fallback for linkers without the option and behind `CSLG_EXPORT_ALL_SYMBOLS`), the
  include path and `-ldl` to consumers. A consumer link that hides archive symbols
  (`-Wl,--exclude-libs,ALL`) exports nothing of the library, not even with the
  `--export-dynamic-symbol` entries: instrumented plugins then bind their hook calls to
  glibc's own no-op `__cyg_profile_func_enter/exit` (libc.so.6 exports both) and go
  untraced silently, and `verify_interposers()` warns for all five interposers
  (README's plugin section says so). The narrow export is the one visible
  difference to `-rdynamic`: an executable stripped of its symbol table without a
  separate debug file keeps no names for the resolver (`StrippedExecutableTest`); the
  hooks and interposers are everything the library needs exported — names come from
  the symbol table and DWARF of the files, not from the dynamic symbol table. Link
  plain `callstacklogger` when you want the on-demand `get_call_stack()` API without
  per-call `-finstrument-functions` hooks. The `LOG_ADDR` / `LOG_ELAPSED` macros are PRIVATE compile definitions on this target: only
  `callStack.cpp` and `trace.cpp` test them (nothing in `include/` does), and as
  PUBLIC definitions they leaked into every consumer TU, where any unrelated
  identifier spelled `LOG_ADDR` (an enum member, say) broke under the macro. The
  integration test runner learns about the flags through its own
  `CSLG_DEFAULT_HAS_*` definitions instead.
- `callstacklogger_instrumented` (INTERFACE, plus alias `callstacklogger::instrumented`) —
  bundles `INSTRUMENT_FLAGS` (compile-time `-finstrument-functions` plus GCC's
  exclude-file-list) and links `callstacklogger`. **The single target users link to get
  full tracing.** It also asks the linker for the two hooks by name
  (`-Wl,--undefined=__cyg_profile_func_enter` and `..._exit`, `cslg_require_hooks()` in
  the root CMakeLists). A program built with GCC's link-time optimization needs that:
  an object compiled with `-flto` does not list the hooks among the symbols it needs,
  because the calls are written when the code is generated, at link time, after the
  library's archive has been searched. GNU ld 2.42 (Ubuntu 24.04) and gold then bind
  the calls to glibc's own hooks, which do nothing (libc.so.6 exports both), and the
  program runs untraced without a word. Measured: GCC 16.2 with `-flto` and gold on
  Fedora 44, no trace line and `U __cyg_profile_func_enter@GLIBC_2.2.5`, 10 lines with
  the request; the suite's LTO fixture on Ubuntu 24.04 (GCC 13.3, ld 2.42), 21 lines
  with the request and none when linked again without it. GNU ld 2.46 takes the hooks
  from an archive of ordinary objects by itself (not from one whose objects were
  compiled for link-time optimization too: the test suite's variant libraries in a
  build with `CMAKE_INTERPROCEDURAL_OPTIMIZATION=ON`, see "Running Tests"), and
  Clang's objects list them (`-flto` and `-flto=thin`, with ld and with lld), so
  nothing changes there. Of the shipped targets the request is on this one ONLY,
  not on the plain library: README tells users to link
  `callstacklogger::callstacklogger` on targets that are not to be traced, and a
  program that links it without calling the API has nothing of the library in it
  today (17 KB against 2.1 MB in a probe, no startup constructor, with
  `LOG_EXCEPTIONS` no event lines). That has a price that is not new: a HOST that is
  not instrumented itself and links the plain library without calling its API has no
  hooks, so its instrumented plugins bind to glibc's and are not traced; such a host
  passes the two options itself (README's plugin section). With
  `DISABLE_INSTRUMENTATION=ON` the target is empty — no flags, no `-g`, no
  exports, no library — so a release build that keeps it in the link line is the same
  binary as one that never linked it (`tests/disabled/` proves it through
  `ctest --build-and-test`: NEEDED libraries, debug sections and exported symbols of
  the two programs must match); a program that uses the on-demand API links
  `callstacklogger::callstacklogger` explicitly.
- `runDemo` (executable) — only built when the project is top-level (`CSLG_TOP_LEVEL`).
  Skipped when cslg is pulled in via `add_subdirectory` or FetchContent so user projects
  don't get it built as a side effect.

External users integrate by `FetchContent_MakeAvailable` or `add_subdirectory` and then:
```cmake
target_link_libraries(my_app PRIVATE callstacklogger::instrumented)
```
No per-target `target_compile_options` or link-option boilerplate needed — everything
propagates through the INTERFACE. See README "Integrating into your own project".

`cslg_keep_debug_info(<target> [INSTALL_DESTINATION <dir>])` (root CMakeLists.txt,
global once the project is added) is the one explicit call a consumer may make: a
POST_BUILD step that writes `<target-file>.debug` (`objcopy --only-keep-debug`)
and adds a `.gnu_debuglink` to the target file. The link survives a later
`strip --strip-all` (verified: only `.gnu_debuglink` remains), so a stripped
binary shipped with its `.debug` file next to it (or under `/usr/lib/debug`)
keeps a complete trace. An INTERFACE target cannot attach post-build commands
to a consumer's targets, hence the explicit call. Side effect to remember:
once the link exists, libbacktrace
reads the debug file (and CRC-checks it over its full length) INSTEAD of the
binary's own sections, even while the binary still has them — identical data,
one more open and one CRC pass per object at its first traced call. Pinned by
`StrippedExecutableTest.StrippedWithDebuglinkResolvesFully`, whose fixture
calls the helper and then strips. The complementary runtime side: when the
EXECUTABLE is registered with neither a symbol table of its own (`has_own_symtab`:
a `.symtab` section or a MiniDebugInfo `.gnu_debugdata` section, both reported by
the extension's section walk; libbacktrace's own `found_sym` is also true for a
bare `.dynsym`) nor any DWARF, `ensure_object_loaded()` prints one
`[call-stack-logger] WARNING` on stderr — the trace would otherwise stay
empty without explanation. Shared libraries are not reported (system
libraries come stripped). Pinned by
`StrippedExecutableTest.StrippedWithoutSymbolsDegradesGracefully`; the
default build, the debuglink fixture and the MiniDebugInfo fixture (Fedora's
way of stripping, made by `tests/integration/add_minidebuginfo.sh`; the
warning looked for `.symtab` only and said nothing could be named while the
trace was full of names) must stay silent.

## Testing

Tests are built when `BUILD_TESTS=ON` is passed to CMake AND cslg is the top-level
project (`BUILD_TESTS AND CSLG_TOP_LEVEL` in the root `CMakeLists.txt`). A parent
project that consumes cslg via `add_subdirectory` / FetchContent and happens to
have its own `BUILD_TESTS=ON` (a very common option name) therefore never gets
cslg's test tree or the Google Test download as a side effect. Every cslg test
target and ctest name carries a `cslg_` prefix (`cslg_unit_tests`,
`cslg_integration_tests`, `cslg_traced_test_program`, ...) so they can never
collide with a parent's own `cslg_unit_tests` / `cslg_integration_tests` targets. Google
Test is fetched via FetchContent (downloaded once, cached for offline use).

### Unit Tests (`tests/unit/`)

Test pure/deterministic functions from the include headers:
- `test_format.cpp` — tree indentation, address formatting, line numbers, buffer handling;
  `OversizedLineIsTruncatedSafely` exercises the 2048-byte buffer clamp with a
  3000-char function name (result exactly buffer-size − 1 bytes, prefix intact);
  `TreeGlyphOffsetMatchesFormattedLines` and `PrefixWidthConstantsMatchOutput` pin the
  in-place patch layout (`tree_glyph_offset`, `TIMESTAMP_PREFIX_WIDTH`,
  `ADDR_COLUMN_WIDTH`) against real `format()` output for depths 1–5, 255 to 257 and
  up to 100,000, with and without the duration splice and the address column, and
  that `written_glyph_offset()` reads the same offset from the line; the deepest
  drawn level has one segment per level, a deeper line carries `(depth N) ` and keeps
  a 1,000-character name and its call site at any depth; `written_glyph_offset()`
  answers "none" for a depth-0 line, a line cut inside its prefix, a line read with
  the wrong layout and an empty line
- `test_pretty_time.cpp` — timestamp format, length, milliseconds, `to_ms()` conversion;
  `LengthMatchesConstant` enforces `pretty_time().size() == utils::PRETTY_TIME_LENGTH`
  (LOG_ELAPSED depends on this for byte-offset derivation);
  `PrefixCacheRollsOverAcrossSeconds` crosses a real second boundary (≤ ~1 s wait)
  and proves the per-thread strftime prefix cache invalidates
- `test_std_symbol_filter.cpp` — `is_std_library_symbol()` mangled-name parsing:
  every documented pattern (`__cxa_*`, `St`, substitutions, cv-qualifiers, `_ZZ`
  local entities, `__gnu_cxx` / `__cxxabiv1` / `__gnu_debug`) plus negatives that
  must never be filtered (user symbols, class literally named `St`, `_Z4Stopv`)
- `test_trace_file_path.cpp` — `utils::resolve_base_trace_path()` (env var handling with
  null/empty/absolute/relative/special-char paths), `utils::make_absolute_trace_path()`
  (relative prefixed with cwd, absolute untouched, null/empty cwd keeps the relative
  path, root and trailing-slash cwd never double the separator, `./` and `../` left
  unnormalized) and `utils::build_trace_filename()` (main vs worker thread suffix,
  small and LONG_MAX TIDs)
- `test_duration_format.cpp` — exhaustive coverage of `utils::format_duration_12chars()`:
  zero, ns / us / ms / s ranges and boundaries, saturation at 1000s and UINT64_MAX,
  framing characters, fixed 12-byte width invariant, buffer-overflow canary; the free
  flag byte (`FlagByteIsASpaceInEveryRendering`), `DURATION_UNWOUND`'s width and
  `set_duration_flag()` touching only byte 1
- `test_event_format.cpp` — `sanitize_what_into()` (plain copy, control characters to
  spaces, cut with `...` at the capacity, null and tiny buffers) and
  `format_event_into()` (throw line layout, depth 0/1/2 prefixes, catch without
  `what()`, rethrow suffix, `???` fallbacks, the terminate line without a site, the
  column order with the LOG_ELAPSED word and the LOG_ADDR site address, newline and
  clamping like call lines, the depth number of an event line beyond the drawn levels)
- `test_frame_reconcile.cpp` — every rule in `frameReconcile.h` against synthetic
  records: deeper records reclaimed at enter, reused slot (equal level, different
  caller) reclaimed, equal level with equal caller kept (inline host / same-site
  retry), scans stopping at the first kept record, foreign-stack records and frames
  left alone, unknown bounds treated as one stack; catch reclaiming everything below
  the catcher and nothing at its level; exit matching exact level, tail-called
  closest-below, dead records above the match, recursion runs before and after
  longjmp, the callee's record at or above the exit's level when none carries the
  caller too (a split function, its innermost activation, never a deeper record,
  never in place of a record with the caller), "no record" when no record carries
  the callee, the positional fallback on a foreign stack;
  `function_base_name` (scopes, templates, parameter lists, anonymous namespaces,
  `operator()` and `operator<`, the return type of a template dropped, names as
  DWARF has them) and `dead_records_above_match` (pops only above the
  first match within the equal-level group, nothing without a match or when the
  match is on top); the evidence at an enter: `chain_names_function` (base name,
  signature where both sides have one, bare names, a template under the name DWARF
  has for it), `add_inline_reading` for the chains the compilers produce (both
  start at the function; the chain at the call
  starts at the host; the chain after the call starts inside an inlined callee;
  no chain names the function; a function that is not inlined; recursion; a
  delegating constructor; same-named functions without signatures) and
  `dead_records_above_hosts` (one host, the minimum over several, zero when a
  candidate has no record or there is none); the namesake rule:
  `InlineEnterEvidence::found_by_base` (set when either side lacks a signature,
  empty when both have one or nothing was found), `add_inlined_copies` (one
  number however often the chains name the same copy, two for a function inside a
  namesake, the overload of a function with a signature left out, `incomplete`
  for an occurrence without a number and for the physical function),
  `may_be_one_inlined_copy` (a shared number, or a list that is not known) and
  `namesake_may_be_running` (a record of that base name and another callee among
  the dead ones that may be the same copy; only those are looked at, and only
  namesakes are asked which copy they are; a record without a name is nobody's
  namesake; another copy does not count; an earlier frame of the entering
  function among them makes the namesake dead), plus the shapes end to end: the
  host taken for the entering function keeps its record, a dead namesake called
  from another place goes, and so does a dead record of another name;
  `dead_records_from_same_hook_call`, with a record type that also has the hook
  call: a record from the entering frame's hook call at its level is dead, for an
  inlined function and for one that is called again from the same place (which the
  level rule keeps), with everything above it; the lowest such record decides;
  another copy of the function (another hook call) is not proven dead; the same hook
  call at another level is a running frame (recursion); the search stays in the top
  group of the level; the hook call alone is not enough (another callee or caller);
  a host that is called again takes its inlined frames along;
  `same_function`: the same object, another object with the same signature (one
  constructor under two linkage names), one base name with two signatures (false:
  another namespace, an overload), two bare names (the base name decides), a bare
  name against a signature (two functions, either way round), another base name, a
  function without a name and null; a lambda's record with its bare name is not
  taken for a function of the standard library that has no record, for the match by
  function and for the host rule; the dead record
  of an inlined function of the host's base name no longer hides the host, for the
  match by function and for the host rule, while a search from inside the inlined
  function finds its own record on top and bare names behave as before; host
  candidates are functions, so two overloads named as the host are two candidates
  and only what both agree on is dead

- `test_front_cache.cpp` — `instrumentation::FrontCache` with integers as values and
  made-up addresses as keys: an empty cache misses every key, a null key included;
  a stored value is found again and a different key misses; keys in different slots
  coexist; two keys of one slot (found by searching for a collision) evict each
  other; slots stay in range; 256 addresses 8 bytes apart occupy at least 200 of
  the 1024 slots (a plain modulus would pile them up).
- `test_zlib_inflate.cpp` (`ZlibInflateTest`, 4 tests) — the zlib inflater of the
  vendored libbacktrace, reached through `zlib_inflate_hook.c`, a C file in a static
  library of its own (`cslg_zlib_inflate_hook`, so that libbacktrace's include
  directories stay out of the C++ tests) that calls libbacktrace's test entry point
  `backtrace_uncompress_zdebug()`. Four streams the uncorrected inflater rejects when
  they end three bytes past a four-byte boundary (the `.debug_line_str` section that
  was found unreadable, a string table in one block, the same in two blocks with a
  stored block between them, and 17 letters packed without matches) are placed at
  all four positions, each in a heap block that ends with the stream's last byte, so
  that a sanitizer build also reports a read past the input. Every one must unpack to
  its text; cut at every length, and with one byte changed, every one must be
  rejected; and a stream that stops after the empty stored block of a flush, with up
  to three bytes behind it, must be rejected at every position. Against the pinned
  `elf.c` the first test fails for each of the four streams at exactly that position,
  and a build with the address sanitizer reports the read past the input in the cut
  test, as it does with the first of the two changes alone.
- `test_unit_ranges.cpp` (`UnitRangesTest`, 15 tests) — which compilation unit the
  vendored libbacktrace finds for an address when units' address ranges overlap.
  `unit_ranges_hook.c`, a C file in a static library of its own
  (`cslg_unit_ranges_hook`), includes the corrected copy of `dwarf.c` (configure hands
  it the path; the one external function of that file is renamed so that the library's
  own copy stays the only one) and runs the file's own functions on made-up ranges:
  `add_unit_addr()` for each range in order, the sort with `unit_addrs_compare`, the
  function under test, then `dwarf_lookup_pc()` for each address, with units that
  have an empty line table and a name that points back at them. The tests are layouts
  written out (units that share no code, a unit's adjacent ranges, one range inside
  another, the three layouts upstream's pass missed, several units with one range,
  ranges that overlap in part, an address no unit covers) and 20,000 random layouts
  of two kinds, compared with a search through all ranges that models the merging of
  adjacent ranges. Four more are about entries that are no ranges of code (the hook
  takes the file's load address for them): two discarded sections' ranges over two
  units' real code, where the addresses between and behind the real ranges must stay
  unknown; the four values linkers write for a discarded section; a range that ends
  before it starts; and 20,000 random layouts of real code with such entries mixed
  in, where an address behind the start of some range of code that no range of code
  covers has to stay unknown. Against the pinned `dwarf.c` nine of the fifteen fail.
- `test_discarded_sections.cpp` (`DiscardedSectionsTest`, 7 tests) — what the
  vendored libbacktrace's readers do with the debug information of a discarded
  section, through two more functions of `unit_ranges_hook.c`. One gives
  `add_ranges()` a range as a `DW_AT_low_pc` / `DW_AT_high_pc` pair for a file loaded
  at a given address and reports whether the caller's function received it: a range
  of code arrives with the load address added (also one that starts at address 2 or
  at the third-highest address), a range that starts at 0, 1, -1 or -2 does not,
  loaded at an address or not moved at all. The other runs `read_line_program()` on
  a line number program the test writes opcode by opcode (set address, special
  opcode, copy, end of sequence) and returns the rows that were kept: a sequence of
  code keeps its rows; a sequence at 0 between two sequences of code loses all of
  its rows, whichever opcode adds them, and the sequences around it keep theirs;
  the same for 1, -1 and -2, while 2 and -3 are addresses like any other; and each
  `DW_LNE_set_address` inside a sequence decides for the rows behind it (GCC
  without the assembler's help writes one per row). The seventh test is about
  ranges that cover no address: an empty one and one that ends before it starts
  are not handed on, loaded at an address or not moved, and a range of one byte
  is.

### Integration Tests (`tests/integration/`)

- `traced_program.cpp` — small instrumented program with varied call patterns (free functions,
  static methods, templates, constructors, inline functions, STL usage via `func_with_stl()`,
  self-recursion via `recursive_countdown(3)` — same callee at three depths, and
  internal-linkage callees: a `static` function, an anonymous-namespace function and a
  lambda, which `InternalLinkageFunctionsResolved` asserts are traced by name)
- `test_integration.cpp` — executes `cslg_traced_test_program`, parses trace output, verifies:
  function names resolved, nesting depth correct (including one-entry-per-level
  recursion via `RecursionProducesOneEntryPerLevel`), caller info present, timestamp
  format, run separator, CSLG_OUTPUT_FILE redirection, std library functions excluded,
  exact trace line count (catches std library pollution regressions)
- Built as the following non-variant targets (the per-flag
  `cslg_traced_test_program_<variant>` executables come from a loop and are described with
  their tests below): `cslg_traced_test_program` (compiled WITH `INSTRUMENT_FLAGS`),
  `cslg_noninstrumented_test_program` (compiled WITHOUT — simulates
  `DISABLE_INSTRUMENTATION`), `cslg_threaded_traced_test_program` (spawns 4 worker
  threads via `std::thread`, exercises per-thread trace files),
  `cslg_callstack_api_program` (compiled WITHOUT `INSTRUMENT_FLAGS`; exercises the
  public on-demand `instrumentation::get_call_stack()` API by walking a known
  nested chain and printing each resolved frame; its leaf prints inside the
  range-for right after the `get_call_stack()` call and the worker leaf builds
  its ostringstream in place ON PURPOSE — at -O2 the resume point then sits in an
  inlined std helper, and the frames must still read `print_stack_from_leaf` /
  `worker_stack_leaf`, which pins the outermost-function naming of physical
  frames),
  `cslg_callstack_api_program_instrumented` (same source compiled WITH
  `INSTRUMENT_FLAGS` — proves the on-demand API and the per-call hooks coexist
  in one process; `CallStackApiTest.WorksFromInstrumentedProgram` checks both
  the printed stack and the trace file), `cslg_stripped_caller` (shared
  library, `strip --strip-all`-ed post-build) with `cslg_stripped_caller_program`
  (instrumented; its callback is invoked from a file-local function inside the
  stripped library), `cslg_overflow_depth_program` (instrumented; recurses 3000
  frames — past the frame stack's initial capacity), `cslg_filtered_overflow_lib`
  (instrumented shared library, stripped post-build; its file-local helper is
  unnameable and hence never logged) with `cslg_filtered_overflow_program`
  (instrumented; the same recursion calling into that helper at every level),
  `cslg_exception_traced_program` (instrumented; throws and catches through
  instrumented frames), `cslg_longjmp_traced_program` (instrumented; `longjmp`s
  over two frames and out of a retry loop), `cslg_hand_called_hooks_traced_program`
  (instrumented; calls the hooks by hand from one place for nested frames),
  `cslg_deep_unwind_traced_program` and
  `cslg_deep_unwind_traced_program_log_exceptions_elapsed` (instrumented; recursions
  1,000 deep left by an exception and by `longjmp`, against the default library and
  the `callstacklogger_log_exceptions_elapsed` variant library),
  `cslg_first_cold_catch_traced_program_log_exceptions_elapsed` (instrumented at -O2,
  two source files; a catch-all handler that is the first code of its compilation
  unit, against the `callstacklogger_log_exceptions_elapsed` variant library),
  `cslg_empty_range_traced_program` and
  `cslg_empty_range_traced_program_log_exceptions_elapsed` (instrumented at -O2; an
  inlined function behind the empty address range of an inlined constructor, against
  the default library and that variant library),
  `cslg_lto_origin_traced_program` (instrumented, compiled and linked with `-O2 -flto`;
  built only by GCC and where CMake finds link-time optimization supported; the
  `cslg_traced_test_program_lto` variant of `LtoLibraryTest` is built under the same
  condition),
  `cslg_split_dwarf_catch_traced_program_log_exceptions_elapsed` (instrumented, built
  with `-gsplit-dwarf`; a function that catches and is inlined into its caller,
  against the `callstacklogger_log_exceptions_elapsed` variant library),
  `cslg_stray_exit_traced_program`
  (instrumented; calls the exit hook for a function that never entered),
  `cslg_type_names_traced_program` (instrumented C; functions whose names are also
  manglings of types),
  `cslg_split_function_traced_program` and
  `cslg_split_function_traced_program_log_exceptions_elapsed` (instrumented at -O2; a
  function GCC splits, against the default library and the
  `callstacklogger_log_exceptions_elapsed` variant library),
  `cslg_inlined_constructor_traced_program` (instrumented at -O2; inlined
  constructors and the other shapes of the evidence rule) and
  `cslg_inlined_constructor_traced_program_log_exceptions_elapsed` (the same
  driver against the `callstacklogger_log_exceptions_elapsed` variant library),
  `cslg_inlined_std_host_traced_program` and
  `cslg_inlined_std_host_traced_program_log_exceptions_elapsed` (instrumented at -O2;
  std functions as inline hosts, against the same two libraries),
  `cslg_same_name_traced_program` and
  `cslg_same_name_traced_program_log_exceptions_elapsed` (instrumented at -O2; a
  function that forwards to an inlined function of its own base name, against the
  same two libraries),
  `cslg_traced_test_program_remapped` (the traced program compiled with
  `-fdebug-prefix-map`), `cslg_shared_inline_traced_program` (instrumented; three
  source files that share inline functions), `cslg_discarded_section_traced_program`
  (instrumented; a position-independent executable linked with `--gc-sections`, with
  one source file compiled without debug information),
  `cslg_global_dtor_traced_program` (instrumented; a global
  object's destructor calls traced code during exit() — both its ctor window,
  pre-trace_begin, and its dtor window, post-trace_shutdown, must be silent no-ops),
  `cslg_dlopen_plugin` (instrumented shared library, not linked) with
  `cslg_dlopen_traced_program` (instrumented; dlopen()s the plugin via a RELATIVE
  path, then chdir()s to `/` before the first traced call into it),
  `cslg_dlopen_ctor_plugin` (instrumented shared library with a static initializer,
  not linked) with `cslg_dlopen_ctor_traced_program` (instrumented; dlopen()s and
  dlclose()s the plugin in a loop while another thread resolves thousands of
  never-seen callees), `cslg_chdir_traced_program` (instrumented; chdir()s into a
  subdirectory after main()'s lazy open but before spawning a worker thread),
  `cslg_cancel_traced_program` (instrumented; a worker thread is pthread_cancel()ed
  while tracing) and `cslg_cancel_traced_program_log_elapsed` (the same driver
  against the `callstacklogger_log_elapsed` variant library), and
  `cslg_crash_traced_program_log_elapsed` (instrumented; linked against the
  `callstacklogger_log_elapsed` variant library, abort()s mid-chain — see
  `LogElapsedCrashTest` below).
  The `DisableInstrumentationTest.NoTraceOutputWithoutInstrumentation` test runs
  the non-instrumented version and verifies zero trace entries are produced.
- `OverflowDepthTest.DepthBeyondMaxStaysConsistent` — runs `cslg_overflow_depth_program`
  (recursion 3000 deep, ~950 frames past the frame stack's initial capacity of 2048).
  Verifies every enter still produced a timestamped line (3002 total: main + 3000
  recursion + marker) and that `post_overflow_marker()`, traced after all exits, sits
  at the same depth as the first recursion frame — pins on-demand growth end-to-end.
  Every one of the 3000 recursion lines must be whole: glyph, name and call site, at
  its own depth, with the depth number from level 257 on and no line longer than half
  the line buffer (2,338 of them had no name before the drawn levels were limited).
- `FirstColdCatchTest.CatchLineHasItsFileAndLine` — `first_cold_catch_traced_program.cpp`
  with `first_cold_catch_thrower.cpp`, compiled at -O2 against the LOG_EXCEPTIONS +
  LOG_ELAPSED variant. `cold_catch_catcher()` is the first function of its file and
  catches with `catch (...)`; the function that throws is in the other file, so that
  the handler is the first code of its unit that has a line. The catch line must name
  the driver's file and the line of the catch clause (the handler is on that line),
  and the handler's call must sit under the catcher. GCC 13 gives the handler's entry
  no line of its own: without the case for a site that has no row, the line read
  `caught at: cold_catch_catcher(int) [clone .cold]:???` there (Ubuntu 24.04, also
  with the library before the rows of discarded sections were dropped, since this
  unit has none). GCC 16 and Clang give the entry the clause's line; the test is
  plain there.
- `DeepUnwindTest` (1 test, default library) and `DeepUnwindMarksTest` (3 tests,
  LOG_EXCEPTIONS + LOG_ELAPSED variant) — drive `deep_unwind_traced_program.cpp`: a
  recursion 1,000 deep left by an exception, another left by `longjmp`, and a call
  after each from the function that started it and from main. Both fixtures assert
  the depth of all 2,000 recursion frames (2 to 1001) and of the four calls
  afterwards. The marks fixture asserts that the trace holds no NUL byte, that every
  line has the fixed layout (timestamp, 12-byte column, tree elements, an optional
  depth number, one glyph, text), that each of the 1,000 frames the exception left
  carries `!` on its glyph and in its duration field and each of the 1,000 the jump
  left `~` and `[~ unwound ]`, that no other line is marked and none stayed
  `[  pending ]`; and that the throw line sits at depth 1002 with its depth number
  and the catch line at depth 2. With the old layout and marks placed by formula all
  five tests of the three suites fail (658 damaged lines in the marks trace).
- `Avx2LibraryTest.EveryFrameHasItsLineAndTheCallsAfterwardsTheirDepth` — the
  deep-unwind driver built as `cslg_traced_test_program_log_exceptions_elapsed_x86_64_v3`
  against the LOG_EXCEPTIONS + LOG_ELAPSED library built at -O2 with
  `-march=x86-64-v3` (`callstacklogger_log_exceptions_elapsed_x86_64_v3`), with the
  depth assertions of `DeepUnwindTest`. Built only where a configure check compiles
  `__builtin_cpu_supports("x86-64-v3")` with that flag (`CSLG_HAVE_X86_64_V3`), and
  skipped on a processor without that level. With the enter hook before it was
  split, GCC 15.2 realigned the hook's stack through a register there (see "Level =
  canonical frame address" under "Frame Reconciliation After Non-Local Exits"), and
  the test failed in 10 of 10 runs: `deep_marker()` after the jump sat at depth 1
  instead of 2 in five of them, CI's failure on Ubuntu 26.04 (whose GCC builds for
  that level by default), and at depth 3 in the other five. Which way the levels go
  wrong depends on where the stack begins, which address randomization decides: a
  running frame reclaimed, or a dead one kept (an independent review counted 15 and
  15 in 30 runs). With GCC 16.2 and Clang the test passes with either hook.
- `FilteredOverflowTest.UnloggedFramesBeyondInitialCapacityKeepDepthExact` — runs
  `cslg_filtered_overflow_program` (same recursion, plus a call at every level into
  `cslg_filtered_overflow_lib`, an instrumented shared library stripped after the build whose
  file-local helper has no symbol left for `dladdr()` or the symbolizer — its enter hook fires but
  writes no line). Asserts exactly one line per logged enter (6003) and that the markers
  traced afterwards sit at their true depths
  (`marker_a`/`marker_b` level with the first recursion frame, `marker_b_child` one
  deeper) — the regression that a fixed-size stack with a logged-or-not guess for deep
  frames cannot pass.
- `ExceptionUnwindTest.DepthConsistentAfterCatch` — runs
  `cslg_exception_traced_program` (throw through two instrumented frames, catch one
  level up, then a marker call). The marker must trace at the same depth as the
  catcher on both compilers: on GCC the exit hooks fire on the unwind path, on
  Clang they do not and the reconciliation reclaims the two stale records at the
  marker's enter (it used to be skipped under Clang, where the drift was a
  documented limitation).
- `ExceptionUnwindTest.TriesOfALoopThatCatchesAreSiblings` — the same driver's
  `exception_loop()` calls `loop_parse()` three times from one place, and each call
  ends in an exception thrown by `loop_checked()`, which is `always_inline` and so
  inlined into `loop_parse()` in every build type. The three tries must sit at depth
  2 with their inlined frame at 3, and the call after the loop at 2. GCC runs the
  exit hooks while the exception unwinds; with Clang the records stay, and without
  the rule on hook calls the tries sat at depths 2, 4 and 6.
- `LongjmpTest.CallsAfterAJumpSitAtTheirTrueDepth` — runs
  `cslg_longjmp_traced_program`: a `longjmp` over two instrumented frames followed
  by a call at the jumper's level, and a retry loop whose leaf jumps out three times
  from one call site. Asserts the depths of every frame and marker: the jumped-over
  records are reclaimed at the next hook on both compilers, in the default build.
  (`CSLG_COMPILER_IS_GNU` still exists for the LOG_EXCEPTIONS tests that expect
  GCC's measured, marked durations on unwound frames.)
  `LongjmpTest.CallsAfterAJumpSitAtTheirTrueDepthWithoutDebugInformation` asks the same
  of the program after `objcopy --strip-debug` (a post-build copy,
  `cslg_longjmp_traced_program_without_debug_info`): the three tries of the retry loop
  are told from a running inline host by their hook call, which the symbol table shows
  to stand in the tried function's own code. Without the rule on hook calls they sat
  at depths 2, 3 and 4.
- `TypeNamesTest.CFunctionsKeepNamesThatSpellATypeMangling` — runs
  `cslg_type_names_traced_program`, a C program whose functions `Pi`, `Ss`, `i` and `f`
  call each other in that order, after which `main` calls `_GLOBAL__I_type_names`. Each
  of the first four lines must name its function as it is, at its depth, and no line may
  name `int*`, `std::string`, `int` or `float`; with every name given to
  `abi::__cxa_demangle`, the four lines read those types. The last line must read
  "global constructors keyed to type_names", as it always did: the demangler reads that
  form as a name, and a test of `_Z` alone would have printed it raw.
- `StrayExitTest.ExitHookWithoutARecordLeavesTheOtherFramesAlone` — runs
  `cslg_stray_exit_traced_program`: `stray_host()` calls `__cyg_profile_func_exit` by
  hand for a function that never entered, then calls `stray_child()`. The child must
  sit under `stray_host` and the marker at main's level, both times. With the
  positional pop the stray exit took the record of `stray_host`, whose own exit then
  took main's, and the rest of the trace was flat.
- `SplitFunctionTest` (1 test, default library) and `SplitFunctionMarksTest` (2 tests,
  LOG_EXCEPTIONS + LOG_ELAPSED variant) — drive `split_function_traced_program.cpp`,
  compiled at -O2. `split_prepare()` returns at once when there is nothing to do and
  otherwise runs a long body of calls GCC can see into, so GCC splits it (`nm` shows
  `split_prepare(SplitState&) [clone .part.0]`) and its exit hook passes another
  caller than its enter hook. A lambda run by `std::for_each` and a constructor
  called by `std::make_unique` follow, which no other rule can place. The fixtures
  assert the depth of every call; the marks fixture also that no line is marked, none
  stayed `[  pending ]` and each has its duration. With an exit rule that insists on
  the caller (a first version of the "no record" answer) the lambda and the
  constructor sat under `split_prepare`, whose line read `[~ unwound ] ~_`; the
  positional pop got this driver right. Clang does not split.
- `InlinedConstructorTest` (1 test, default library) and `InlinedConstructorMarksTest`
  (3 tests, LOG_EXCEPTIONS + LOG_ELAPSED variant) — drive
  `inlined_constructor_traced_program.cpp`, compiled at -O2. Scenario A is the shape
  that broke: `ConState::started` inlines `ConGroup::ConGroup(int)`, which sets five
  members and then runs the inlined `ConChanges::ConChanges()`; B is a delegating
  constructor, C a forwarding overload with internal linkage, D an inlined function
  entered right after an inlined one jumped out. E and F are functions whose printed
  name is not the one DWARF has: a retry loop whose leaf is a static function
  template (three siblings, not a staircase), and scenario D with a template called
  with a lambda. G to J are two functions of one name with internal linkage,
  which GCC's DWARF cannot tell apart by name: in G one is a member's constructor
  with nothing to do, inlined into the constructor of the type that holds it, and
  the outer one must keep its record; in H a namesake that did jump out is told from
  a running host by the line its inlined copy was called on (a sibling); I is a
  retry loop through both, three siblings; J is H with both calls on one source
  line, the price that is left (the second function one level too deep with GCC
  until the host's next call, which the test expects, and at its depth with
  Clang). K is a retry loop in which one overload only calls another of its name
  and that one jumps out: three pairs of siblings, which only the hook call can say
  (with GCC's bare names the chains read as if the function were inlined into
  itself; without the rule on hook calls the tries sat at depths 2, 4 and 6 with GCC
  and Clang alike, since the inlined overload's dead record lies on top of the
  other's). Both fixtures assert the depth of every call and
  marker; the marks
  fixture also that only the nineteen frames a `longjmp` left are marked (`~_`,
  `[~ unwound ]`), that no placeholder stayed `[  pending ]`, and that the durations
  of the three nested frames of A are ordered. On the code before the first fix all four fail
  with GCC 13.3 and 16.2 (depths `{1, 0, 0}` for the three `started` calls) and pass
  with Clang. Without the namesake rule three of the four fail with GCC on scenario
  G; without the comparison of the inlined copies two fail on scenario H. (Scenario
  I failed without the namesake rule's retry exception, depths `{2, 4, 6}`, until
  the rule on hook calls: its outer function now proves its earlier frame dead
  before the chains are read.)
- `InlinedStdHostTest` (1 test, default library) and `InlinedStdHostMarksTest` (2 tests,
  LOG_EXCEPTIONS + LOG_ELAPSED variant) — drive `inlined_std_host_traced_program.cpp`,
  compiled at -O2. Scenario A: `StdHostQueue::empty()` inlines `std::queue::empty()`
  and `std::deque::empty()`; the call after it must sit under its caller and the
  marker at main's level. On the unfixed code with Clang every line after `empty()`
  lost its indentation. Scenario B: an inlined function is left by an exception, then
  `std::make_unique` (not logged under Clang) is entered in the same physical frame
  and calls a constructor, which must sit under the catcher and not under the frame
  the exception left. The marks fixture asserts that only the two frames the
  exception left are marked (`!`) and that no placeholder stayed. With GCC the
  standard library has no hooks and both scenarios are plain.
- `SameNameHostTest` (1 test, default library) and `SameNameHostMarksTest` (2 tests,
  LOG_EXCEPTIONS + LOG_ELAPSED variant) — drive `same_name_traced_program.cpp`,
  compiled at -O2: a function that forwards to an `always_inline` function of its own
  base name, which is left without returning while the outer function goes on. A:
  `same_parse(int)` and `detail::same_parse(int)`, left by an exception twice and
  returning once. B: `same_load()` and `detail::same_load(int)`, left by a `longjmp`
  twice. C: the overloads `same_convert(int)` and `same_convert(int, int)`, a
  `longjmp`. D: one lambda that runs another, an exception. Both fixtures assert the
  depth of every call; the calls the outer function makes after the inner one was
  left (`same_recover`, `same_marker`) are the lines that sat one level too deep with
  the comparison by base name: 7 of the 51 lines with GCC (B and C), 13 with Clang
  (all four). E is the other side of the comparison, a wanted function without a
  record: a lambda runs `SameFunctor::operator()`, which compares two keys through
  `std::less`, so that the program's `operator<` is called from inside
  `std::less<SameKey>::operator()`. Nothing is left there; the functor must stay
  under the lambda and `operator<` under the functor. With a rule that takes a bare
  name for any signature, GCC's bare "operator()" of the lambda is taken for the std
  function and the functor is reclaimed while it runs (three of the tests fail).
  The marks fixture asserts that the six lines an exception left carry
  `!`, the six a jump left `~`, no other line is marked and none stayed
  `[  pending ]`.
- `CallStackApiTest.GetCallStackResolvesAncestors` — runs `cslg_callstack_api_program`,
  captures stdout, verifies the on-demand stack contains the expected ancestor
  functions (`print_stack_from_leaf → callstack_mid → callstack_top → main`) in
  innermost-first order.
- `BadOutputPathTest.OpenFailureIsNonFatalAndWarns` — runs `cslg_traced_test_program`
  with `CSLG_OUTPUT_FILE` pointing to a non-existent directory, captures stderr,
  verifies the program exits 0 (graceful degradation) and emits the documented
  `[call-stack-logger] WARNING` with the attempted path.
- `BadOutputPathTest.SymlinkOutputPathIsRejectedAndWarns` — points
  `CSLG_OUTPUT_FILE` at a symlink; `O_NOFOLLOW` must refuse it (ELOOP), the
  program still exits 0 with the documented warning, and the symlink's target
  stays empty (pins the security behavior).
- `DlopenConstructorTest.InstrumentedPluginConstructorDoesNotDeadlock` — runs
  `cslg_dlopen_ctor_traced_program` under `timeout 30`: one thread resolves ~2400 never-seen
  callees (distinct template instantiations, so each call is a cache miss) while another
  `dlopen()`s/`dlclose()`s `cslg_dlopen_ctor_plugin` in a loop. The plugin's instrumented
  static initializer fires the enter hook with glibc's loader lock held; with `dladdr()`
  under `s_resolver_mutex` the two threads deadlocked on every run (exit 124). Pins the
  lock-order rule in `resolve_no_unwind()`. The loop is bounded (20,000 rounds): the two
  threads compete for `s_resolver_mutex` with an unfair handoff, and an unbounded loop starved
  the cold path for 1–42 s per run on Ubuntu 24.04 in every configuration, which the
  timeout reported as the deadlock; the real deadlock strikes within the first rounds and
  never reaches the bound.
- `DlopenPluginTest.RelativeDlopenPathResolvesAfterChdir` — runs
  `cslg_dlopen_traced_program`: the instrumented plugin is dlopen()ed as
  `./libdlopen_plugin.so` and first entered after `chdir("/")`, so `dli_fname`
  no longer names the file. Asserts no `<could not open ...>` fallback, both
  plugin functions traced by name, and the helper's caller attributed to
  `dlopen_plugin.cpp` — pins the `/proc/self/maps` path lookup in
  `object_file_path()`.
- `StrippedCallerTest.CallerInStrippedLibraryDoesNotHang` — regression test for
  the `resolve_filename_and_line()` infinite loop: the instrumented callback's
  caller address lies in a file-local function of the stripped
  `libcslg_stripped_caller.so`, so `dladdr` yields no symbol and the symbolizer
  finds neither a symbol nor a line; the resolver must return the
  `<unknown function>:???` fallback (asserted on the callback's line) instead of
  spinning forever while holding `s_resolver_mutex`. The program runs under
  `timeout 10`, so a regression fails
  fast with exit code 124 instead of hanging the suite.
- `LogAddrFlagTest` (2 tests) exercises the build-time CMake option `-DLOG_ADDR=ON`.
  The flag has its own library variant in `tests/integration/CMakeLists.txt` —
  `callstacklogger_log_addr` — built from the same sources with the macro defined, and
  a `cslg_traced_test_program_log_addr` that links it. `LogAddrFlagTest.AddressPrefixAppearsInTrace`
  asserts every entry in the variant's trace has the `addr: [0x<hex>]` prefix, while
  `LogAddrFlagTest.NoAddressPrefixWithoutFlag` is a negative test on the default
  build to guard against the macro accidentally becoming always-on.
- `threaded_traced_program.cpp` — spawns 4 worker threads (each calling a
  `worker_top → worker_mid → worker_leaf` chain), then runs `main_only_post_join()`
  on the main thread after join. Prints `MAIN_TID=<n>` to stdout so the test fixture
  can verify the main file's header thread ID.
- `ThreadedIntegrationTest` fixture (11 tests) uses `mkdtemp()` for a unique temp
  directory per test, runs the threaded program with `CSLG_OUTPUT_FILE=<tmpdir>/…`,
  enumerates all produced files, and verifies: main file exists, N=4 worker files
  exist with distinct numeric TIDs in filenames, every file has the run-separator
  header with the "thread ID: <n>" suffix, main's header contains the MAIN_TID from
  stdout, each worker's header TID matches its filename suffix, worker files contain
  the full `worker_top/mid/leaf` chain, main-only post-join calls appear only in
  the main file (no cross-contamination), no std library pollution in worker files
  (important on Clang — `std::thread` internals would explode the trace without
  the runtime filter), all worker files have identical function entry counts
  (proves deterministic per-thread traces).
- `LogElapsedFlagTest` fixture (5 tests) drives `cslg_traced_test_program_log_elapsed`
  built from `log_elapsed_traced_program.cpp` (a dedicated driver with an
  `elapsed_outer → elapsed_middle → elapsed_inner` chain and a `usleep(10000)`
  sentinel inside `elapsed_inner`). Verifies: every entry line carries a 12-byte
  duration field, no `[  pending ]` placeholders remain after clean exit, parent
  durations ≥ child durations along the nested chain (proves per-frame indexing
  of `FrameRecord::enter_time` / `placeholder_offset` is correct under LIFO frame
  stacking), `elapsed_inner` reports ≥10 ms (the usleep), and every line parses
  cleanly against a strict `[ts] [dur] … (called from: file:line)` regex (proves
  pwrite never spills past its 12-byte window).
  `LogElapsedDefaultBuildTest.NoDurationFieldWithoutFlag` is a negative test
  on the default build (skipped when the build is configured with
  `-DLOG_ELAPSED=ON`, via `CSLG_DEFAULT_HAS_LOG_ELAPSED`);
  `LogExceptionsDefaultBuildTest.NoEventLinesOrMarksWithoutFlag` is the same
  kind of guard for `LOG_EXCEPTIONS`: the default-build exception driver's
  trace must carry no `!! ` event line and no `!_` / `~_` mark (skipped via
  `CSLG_DEFAULT_HAS_LOG_EXCEPTIONS`).
- `LogElapsedCrashTest` (2 tests) — drives `cslg_crash_traced_program_log_elapsed`
  (built from `crash_traced_program.cpp` against the same
  `callstacklogger_log_elapsed` variant library): calls a helper that completes
  (usleep(1000) inside, so its patched duration must be ≥ 1 ms), then abort()s
  at the bottom of a `crash_outer → crash_middle → crash_leaf` chain.
  Asserts the program terminated abnormally, every frame active at the crash
  (main + the chain) kept its `[  pending ]` placeholder, and the completed
  helper's line carries a real patched duration — pins README's
  "Crash diagnostics" feature end-to-end (line-buffered mode guarantees the
  enter lines reach the kernel before the crash).
- `ChdirTest.RelativeOutputPathIsAnchoredToStartupDirectory` — starts
  `cslg_chdir_traced_program` inside a `mkdtemp()` directory with a RELATIVE
  `CSLG_OUTPUT_FILE`. The driver chdir()s into `sub/` between the main thread's
  lazy open and the worker's, so an unanchored base path would drop the worker
  file into `sub/`. Asserts the main file and exactly one worker file sit in the
  startup directory with their expected content, and `sub/` holds no trace file.
- `GlobalDtorTest.InstrumentedGlobalDestructorAtExitIsSafe` — runs
  `cslg_global_dtor_traced_program`, asserts exit 0, the destructor's
  `GLOBAL_DTOR_RAN` stdout marker, and normal main()-time tracing. Pins the
  exit-window behavior (hooks disabled both pre-trace_begin and
  post-trace_shutdown); under the ASan/TSan CI jobs it also proves no
  exit-time use-after-free hides in the shutdown sequence.
- `LogElapsedMultiRunAppendTest.SecondRunPatchesCorrectlyAfterAppend` — runs the
  LOG_ELAPSED program twice into the same file, so the second run seeds its byte
  cursor from `lseek(SEEK_END)` on a non-empty appended file. Asserts two run
  separators, zero `[  pending ]` leftovers, and a duration field on every entry
  in both runs — a mis-seeded cursor would fail all three.
- `LogElapsedThreadedTest.PerThreadFilesPatchIndependently` — drives
  `cslg_traced_test_program_log_elapsed_threaded` (the threaded driver built against
  the LOG_ELAPSED library variant, linked with Threads::Threads). Asserts 4
  worker files exist and every per-thread file (main + workers) is fully
  patched — proves per-thread cursor / patch_fd isolation.
- `LogExceptionsTest` fixture (4 tests) drives `cslg_traced_test_program_log_exceptions`,
  the `LOG_EXCEPTIONS` variant built from `exceptions_traced_program.cpp` (linked with
  Threads and the non-instrumented `cslg_throwing_lib`). The driver runs every kind of
  non-local exit — an exception caught two frames up with a destructor helper traced
  during unwinding, a throw four recursion levels down, throws from inside libstdc++ and
  from the shared library, `throw;`, `std::rethrow_exception`, a throw inside a catch
  handler, `longjmp` over two frames followed by a call at the same level, a
  same-call-site `longjmp` retry loop, void recursion (tail-called exit hooks at -O2),
  and an exception caught inside a worker thread — and calls a marker after each. The
  tests assert every marker's exact depth on both compilers, the depths of the unwound
  frames and of the cleanup helper, level-by-level pairing of the recursive frames, and
  the worker thread's own file; and the in-place marks: frames left by an exception
  carry `!_` (GCC) or `~_` (Clang, found dead when the catcher returns), frames skipped
  by longjmp carry `~_` on both, frames that returned normally keep `|_`. All driver
  functions are `noinline`; the driver prints `<TAG>=<line>` for its throw and catch
  statements for later exact-site assertions. The same driver runs as
  `cslg_traced_test_program_log_exceptions_elapsed` (`LogExceptionsElapsedTest`, 6
  tests: no `[  pending ]` survives, `[!  1.234ms]` on GCC / `[~ unwound ]` on Clang
  for exception exits, `[~ unwound ]` for longjmp frames, plain durations for normal
  exits, catcher ≥ mid ≥ thrower on GCC, every line still matches the fixed layout)
  and as `cslg_traced_test_program_log_exceptions_all` with LOG_ADDR too
  (`LogExceptionsAllFlagsTest`, 3 tests: the mark lands on the glyph beside an intact
  address column, marked and unmarked lines at one depth stay aligned, event lines
  carry the site address). The event tests in `LogExceptionsTest` assert, against the
  `<TAG>=<line>` numbers the driver prints, the exact throw lines (type, `what()`,
  file:line, depth under the thrower), throws seen from inside libstdc++ and from the
  non-instrumented shared library, both rethrow forms, every catch clause's line, the
  sanitized messages (control characters, a 300-byte text cut to 127, `throw 42`),
  the order of events along the flow (throw, cleanup helper, catch, marker; a throw
  inside a handler), and the worker thread's own events; `LogExceptionsElapsedTest`
  adds the event column words. `LogExceptionsInlinedTest` (4 tests) drives
  `cslg_traced_test_program_log_exceptions_inlined`, built from
  `inlined_traced_program.cpp` and `inlined_c_part.c` at -O2 with `always_inline`
  frames: the call after a catch whose thrower chain was inlined into the catcher sits
  under the catcher, the catch line too, the inlined frames carry `!_`; a retry loop
  whose longjmp'ing leaf is inlined keeps its marker at the loop's depth with every
  leaf marked `~_`; the call after catching what an inlined lambda threw sits under
  the catcher; and calls made from inlined functions without a DWARF linkage name
  (GCC's internal-linkage functions, a lambda passed to `std::for_each`, a C
  function) sit under them, unmarked — all four need the DWARF inline chains (read
  from Clang's default DWARF 5 as well). `LogExceptionsUncaughtTest` (6 tests) drives
  `cslg_uncaught_traced_program_log_exceptions_elapsed` in one mode per test (its
  command-line argument): the plain uncaught throw (the process must die, the last
  line is the `terminate` line at the thrower's depth + 1, the throw line precedes
  it with the exact site, no rethrow/catch of the terminate handler leaks, the
  active frames keep `[  pending ]` and the completed helper has its duration);
  `throw;` and `std::rethrow_exception` with no outer handler (exactly the program's
  own catch and rethrow lines at their reported sites as children of the handler's
  function, then `(no handler found)` — with the what() of the dependent exception —
  and no event attributed to the runtime); an exception escaping a `noexcept`
  function (`(thrown across a noexcept boundary)` as a child of that function on
  both compilers, the unwound frames marked `!`, no catch line); a handler calling
  `std::terminate()` (its catch, then `(std::terminate called at: file:line)` with
  the what()); `std::terminate()` with no exception (`(no active exception)`); and
  a `std::thread` whose function throws (the events land in the worker's own
  trace file, found next to the main one: the throw line and, last, the terminate
  line — `(no handler found)` with a current libstdc++ thread routine, which has
  no handler of its own, so the worker's frames stay `[  pending ]`; the main
  file, blocked in `join()`, carries no event).
  The driver sets stdout unbuffered, since the abort would discard its reported lines.
- `SeparateDebugFileTest.DebuglinkFileSuppliesNamesAndLines` — the fixture library's
  DWARF was moved post-build to `<lib>.debug` (`objcopy --only-keep-debug`,
  `--strip-debug`, `--add-gnu-debuglink`); the test checks the ELF section names
  (no `.debug_info`, a `.gnu_debuglink`) and that the helper's call site inside the
  library resolves to `separate_debug_lib.cpp:<line>`.
- `CompressedDebugSectionsTest` (2 tests) — call sites inside libraries built with
  `-gz=zlib` and `-gz=zstd` resolve to file and line; each test first requires its
  library's `.debug_info` to carry a compression header of the right type
  (`ELFCOMPRESS_ZLIB` / `ELFCOMPRESS_ZSTD`), so a toolchain that ignored the flag cannot
  leave a decoder untested; the zstd test skips when the toolchain lacks `-gz=zstd`
  (`CSLG_HAVE_ZSTD_DEBUG`).
- `DamagedObjectTest` (11 tests) — `cslg_damaged_objects_traced_program` copies the
  dlopen plugin: deleted after loading → `<could not open object file>` /
  `<could not open caller object file>:???` and no name from the vanished file;
  the same with a copy planted under `<path> (deleted)`, which must not be read;
  a copy planted as `./linux-vdso.so.1` while a vdso address is resolved at the
  plugin function's offset, which must not be read as the vdso; a copy whose
  first `.debug_info` unit claims DWARF version 99 → names from the symbol table,
  `:???` for lines;
  truncated right after the last PT_LOAD (the loader still maps it, the section
  headers are gone) → the same texts and exit 0 — the file-size guard in
  `backtraceExtension.c` is what keeps this from a SIGBUS; with `e_shstrndx` set far
  past the section header table, and with a build-ID note claiming 16 MiB → the same
  texts (SIGBUS and SIGSEGV without the layout check); addresses in no object
  (`0x1`, a heap block) through the public `resolve()` → `<address to object not found>`.
  Three more cases load `cslg_debuglink_plugin`, a copy of the plugin whose DWARF data
  sits in `cslg_debuglink_plugin.debug`, which names a dwz alt file by the RELATIVE
  name `cslg_debuglink_plugin.alt` (made with `objcopy` after the build): a truncated
  ELF file under the alt name next to the debug file, which is also the current
  directory → names and lines from the debug file (SIGBUS without the check); a FIFO
  under the debug file's name next to the plugin → names from the symbol table, no
  hang; a FIFO under the alt name in the current directory → names and lines, no hang
  (libbacktrace looked relative alt links up there). A hang shows as exit 124 from
  the 60-second `timeout`.
- `DlopenReloadTest.LibraryLoadedIntoAnUnloadedOnesRangeIsNamedAfterItself` —
  `cslg_dlopen_reload_traced_program` loads `cslg_reload_lib_a`, calls into it (so it is
  registered), unloads it, reserves the old library's non-code tail with a temporary
  `MAP_FIXED_NOREPLACE` mapping and loads the smaller `cslg_reload_lib_b`, which then
  lands inside a's old code segment at another base; b's frames must carry b's names.
  The driver re-executes itself once without address randomization (an uninstrumented
  constructor sets `ADDR_NO_RANDOMIZE`), and the test skips when b did not land inside
  a's old code (`RELOAD_OVERLAP=0`, e.g. where seccomp refuses the personality call).
  Fails with one shared libbacktrace state (b named `reload_a_pad…`).
- `OtherLibbacktraceTest` (2 tests) — `cslg_other_libbacktrace_traced_program` is the
  traced program plus `other_libbacktrace.c`, which defines `backtrace_create_state`,
  `backtrace_pcinfo` and `backtrace_syminfo` the way a second, statically linked
  libbacktrace would (each aborts when called): it must link (without the rename the
  link fails with multiple definitions) and trace exactly like the default build; and
  `nm -g --defined-only` on `libcslg_libbacktrace.a` must list only `cslg_`-prefixed
  globals (compiler instrumentation's `__` names aside), so a libbacktrace update that
  adds an external function the rename does not cover fails there first.
- `ExportListTest.EveryExportedNameIsDefinedByTheLibrary` — every name the narrow
  export passes to `--export-dynamic-symbol` (`CSLG_HOOK_SYMBOLS` and
  `CSLG_INTERPOSED_SYMBOLS` in the root CMakeLists, handed to the test as
  `CSLG_EXPORTED_SYMBOLS`) must be a `T` or `W` symbol of the
  `callstacklogger_log_exceptions` archive (`nm --defined-only`). A misspelled name
  exports nothing and no linker reports it: `std::rethrow_exception`'s entry read
  `_ZSt17rethrow_exceptionSt13exception_ptr` for a while, harmless only because GNU ld,
  lld and gold all export a program's override of a libstdc++ symbol on their own.
- `PieTest.PieAndNonPieExecutablesResolveAlike` — `traced_program.cpp` built with
  `-fPIE -pie` and with `-fno-pie -no-pie`; both traces must equal the default build's
  line for line (timestamp, duration and address columns aside). Pins the load-bias
  rule (`l_addr`, not `dli_fbase`).
- `RemappedSourcePathTest.CompletePathInTheLineTableIsTakenAsItIs` —
  `cslg_traced_test_program_remapped` is the traced program with
  `-fdebug-prefix-map=<its source directory>=/cslg-remapped-source`, so its source
  shares only the root with any build directory and Clang lists it in the line table
  by its complete path. Every call site inside it must read
  `/cslg-remapped-source/traced_program.cpp`; with the uncorrected reader Clang's read
  `<build directory>//cslg-remapped-source/traced_program.cpp`. Without the fixture the
  case shows only when the suite's source and build directories share no directory but
  the root (a build directory beside the source tree is not enough; CI builds inside
  it), which `IntegrationTest.CallSitesNameTheSourceFileItself` then catches: every call
  site inside `traced_program.cpp` must resolve (`realpath`) to that file and contain
  no `//`.
- `SharedInlineFunctionsTest.CallSitesBehindSharedFunctionsKeepTheirLines` —
  `cslg_shared_inline_traced_program` is three source files that use the inline
  functions of `shared_inline_functions.h`: the main file all three, a second file all
  three, a third the middle one. The linker keeps the main file's copies, and the three
  units list them as one range, as one range again, and as a range inside those two;
  `only_here()` of the main file lies behind them, where the uncorrected libbacktrace
  finds no unit. The shared functions call `shared_note()`, defined in a file of its
  own so that every copy of them is byte for byte the same (GNU ld points a unit at
  the kept copy only when the discarded one has its size). Of the 19 calls, only
  `main`'s own call site (in libc) may lack a line: seven notes are called from the
  header, one from the main source. Against the pinned `dwarf.c` the note called by
  `only_here()` reads `(called from: only_here(int):???)`, in a GCC build without
  optimization: 5 of the program's call sites are lost there. Clang, and GCC at -O2,
  align functions, so a unit's ranges do not merge and the layout does not arise; in
  those builds the test passes either way.
- `DiscardedSectionTest.CodeWithoutDebugInformationIsNotNamedAfterADiscardedFunction`
  — `cslg_discarded_section_traced_program` is four source files (the fourth belongs
  to the test below; these are the first three) built with `-fPIE
  -ffunction-sections` and linked with `-pie -Wl,--gc-sections`: the main file with
  debug information, `discarded_section_plain_caller.cpp` without it (`-g0` as a
  source property, behind the target's `-g`), and `discarded_section_unused.cpp` with
  two hidden functions that nothing calls, one of them over 100 KB long. The linker
  drops both, and their ranges stay in the debug information at address 0, over the
  first bytes of the file's image, where `run_callback()` of the file without debug
  information lies. The test first requires that `nm` no longer lists the long
  function as code (a build with `--coverage` keeps its counters as data symbols
  named after it, and a check for the name alone failed there, in the configuration
  of CI's coverage job), then that the trace names `run_callback(void (*)())`, that
  its two calls
  read `(called from: run_callback(void (*)()):???)`, and that no line contains
  "unused". With a list of unit ranges that takes a discarded section's range for
  code the line read `long_unused(unsigned long)` and the two call sites named
  `discarded_section_unused.cpp`: in all four configurations with the first version
  of `cslg_resolve_unit_addrs_overlap()`, and with GCC without optimization with the
  pinned `dwarf.c` too, where upstream's own pass runs.
- `DiscardedSectionTest.RunningFunctionKeepsItsLinesBesideADiscardedOneOfItsUnit` —
  the same program's fourth source file, `discarded_section_mixed_unit.cpp`: one unit
  with `runs_beside_the_discarded_function()`, which makes sixteen calls back to
  back, each on a line of its own, and prints the first of those lines; and
  `long_and_never_called()`, 4,096 inlined copies of a function of two statements on
  two lines, so that its rows of the line table change line every few bytes for
  130 KB. The linker discards the long function (the test requires that `nm` no
  longer lists it), and its rows stay behind at address 0, over the first bytes of
  the image, where the running function lies. The running function comes first in
  the file, so where a row of each kind has the same address the discarded one is
  the later one and wins. Every one of the sixteen calls must name its own line.
  Against the reader before correction (5), 11 of the 16 named line 59 or 60, the two
  lines of the inlined function (GCC, default build type).
- `EmptyRangeTest` (1 test, default library) and `EmptyRangeMarksTest` (2 tests,
  LOG_EXCEPTIONS + LOG_ELAPSED variant) — drive `empty_range_traced_program.cpp`,
  compiled at -O2. `empty_load()` inlines `empty_convert()`, which calls
  `empty_leaf()`; the argument of `empty_convert()` is built by a constructor that
  only stores a number, which GCC inlines, optimizes away and describes with an empty
  address range inside the range of the inlined `empty_convert()`. Nothing throws or
  jumps. Both fixtures assert the depth of every call: `empty_leaf()` under
  `empty_convert()`, eight times. The marks fixture asserts that none of the 36 lines
  is marked and none stayed `[  pending ]`. Against the reader before correction (6),
  with GCC, the eight lines of `empty_convert()` read `[~ unwound ] ~_` and the eight
  of `empty_leaf()` sat beside them. The try block and the depth count the driver
  keeps are there for the shape of the compiled code: without them GCC 16 puts the
  empty range at the very start of the other one, where it hides nothing. Clang
  writes no such entry; the driver is plain there.
- `LtoOriginTest.CallOfAnOutOfLineConstructorSitsUnderIt` — `lto_origin_traced_program.cpp`,
  compiled and linked by GCC with `-O2 -flto` (with Clang, or where CMake's
  `check_ipo_supported` says no, the test skips). `LtoSession`, a type in an anonymous
  namespace, has a constructor that is not inlined. It calls `lto_step()`, which is
  inlined into it and leaves by `longjmp` in two of three rounds, and then makes a
  call of its own. That call must sit under the constructor (depth 3), the host's call
  beside the constructor (depth 2). Before correction (7) the constructor's code had
  no function in the debug information, the parent rule did nothing, and the call sat
  at depth 4, under `lto_step()`, in the two rounds that jump. The test's first
  assertion is that the program was traced at all. The fixture's own link options
  ask for nothing: an object compiled with `-flto` does not announce its calls of the
  hooks, and the program is traced only because `callstacklogger::instrumented`
  requests them from the linker (see "Library Targets"). With GNU ld 2.42 on Ubuntu
  24.04 the test fails at that assertion without the request (GNU ld 2.46 on Fedora
  44 takes the hooks from the library without help).
- `LtoLibraryTest.CallsAfterAJumpSitAtTheirTrueDepth` — the longjmp driver built as
  `cslg_traced_test_program_lto` against `callstacklogger_lto`, a library of its own
  without options, both with CMake's `INTERPROCEDURAL_OPTIMIZATION` at -O2, so that the
  optimizer at link time sees the hooks and the instrumented functions together (the
  library asks the linker for the hooks through `cslg_require_hooks()`, as every
  variant does). Built where the
  LTO-origin fixture is. Asserts what `LongjmpTest` asserts. Without `noinline` on the
  two public hooks the optimizer inlined them into the instrumented functions
  (`jump_outer()` had no call of a hook left), and the retry loop's three tries sat at
  depths 2, 3 and 4 in 5 of 5 runs (GCC 16.2, default build type and RelWithDebInfo).
- `InlinedWithoutDebugInfoTest.CallsFromInlinedFunctionsSitUnderThem` — the inlined
  driver after `objcopy --strip-debug` (a post-build copy,
  `cslg_traced_test_program_log_exceptions_inlined_without_debug_info`; the test first
  requires that it has no `.debug_info` and still has `.symtab`). What
  `LogExceptionsInlinedTest.CallsFromInlinedInternalLinkageFunctionsSitUnderThem`
  expects of the program with debug information must hold without it (the two share
  `expect_calls_from_inlined_functions_under_them()`): every call made from an inlined
  function sits under that function, the host's next call beside it, no line is
  marked. With a parent taken from the symbol table the seven inlined functions were
  marked `~_` and their callees sat one level too shallow.
  (The driver's retry loop, whose leaf is inlined, is not asked about there: without
  debug information nothing shows the leaf's hook call as its own, and its three
  tries are a staircase, as before the rule on hook calls.)
- `SplitDwarfCatchTest` (2 tests) — `split_dwarf_catch_traced_program.cpp`, built with
  `-gsplit-dwarf` against the LOG_EXCEPTIONS + LOG_ELAPSED variant: the program has
  its line table and none of its functions' entries (the first test requires
  `.debug_line` and `.debug_addr` and a call site with its file and line).
  `split_inner_catcher()` catches what `split_may_throw()` throws, goes on, and is
  inlined into `split_outer_host()`; `first::split_work()` does the same inside
  `second::split_work()`, a function of its base name. The second test asserts the
  depth of every call and that only the four frames the exceptions left are marked.
  With the symbol table's function taken for the one that caught, the two lines of
  `split_inner_catcher()` that caught read `[! unwound ] !_`, and its calls and the
  catch lines sat one level too shallow, with both compilers.
- `HandCalledHooksTest` (2 tests) — `cslg_hand_called_hooks_traced_program`:
  `run_script()` calls the two hooks by hand, each from one place, for the functions
  of a small script whose `fact()` calls itself three levels deep and then `print()`;
  the machine does not recurse, so every enter comes through one hook call at one
  stack level with the same arguments while the outer frames run. The script's frames
  must sit at depths 1, 2, 3, 4 and `print()` at 5, then the next `fact()` at 1 again:
  for the program as built and for its copy without debug information
  (`_without_debug_info`, made after the build). With a rule that takes every hook
  call for the compiler's, all five `fact()` lines sat at depth 1.
- `StrippedExecutableTest` (3 tests) — the traced program after `strip --strip-all`
  with a `.gnu_debuglink` debug file next to it, produced by `cslg_keep_debug_info()`
  before the strip (trace equal to the default build's, no warning); stripped the way
  Fedora strips, with MiniDebugInfo (`add_minidebuginfo.sh`, built only where `xz` is
  installed, else the test skips: names with `:???`, no warning); and without anything
  (exit 0, the bare-executable warning on stderr, a well-formed trace; empty with the
  narrow symbol export, names with `:???` under `-rdynamic` —
  `CSLG_PROGRAMS_EXPORT_ALL_SYMBOLS` tells the test which).
- `cslg_disabled_instrumentation_is_inert` (ctest, only with `DISABLE_INSTRUMENTATION=ON`)
  — `ctest --build-and-test` configures `tests/disabled/` as a Release consumer project
  (with `FETCHCONTENT_SOURCE_DIR_CSLG_LIBBACKTRACE` pointing at the already-downloaded
  sources; `--build-config Release`, and the programs at the top of the build tree
  whatever the generator, multi-config ones included) and runs `run_checks.sh`: first
  `compare_binaries.sh` on the program built with and without
  `callstacklogger::instrumented`, which must be identical byte for byte (both files
  must exist and be ELF files; on a difference the script lists the NEEDED libraries,
  debug sections and exported symbols of both), then `api_program`, which links
  `callstacklogger::callstacklogger` and must print a line starting with
  `(anonymous namespace)::api_leaf()  (called from: `, one for `api_middle` and one for
  `main  (called from: ` — a bare "main" would also match `__libc_start_call_main`'s
  frame. The API keeps working with the hooks compiled out, it only has to be linked
  explicitly. The leaf prints its frames right after the `get_call_stack()` call on
  purpose: at -O2 that return address lies in an inlined std helper, and the frame must
  still be named after `api_leaf`, the outermost function there.
- `LogElapsedCombinedFlagsTest` fixture (4 tests) runs the both-flags
  variant `cslg_traced_test_program_log_elapsed_addr`. Asserts the
  ordering "timestamp → duration → addr" via regex, the tree column stays
  byte-aligned across same-depth lines (proves the fixed-width LOG_ELAPSED
  prefix preserves alignment under the LOG_ADDR layout), no pending leftovers,
  and the `addr: [0x...]` column never gets corrupted by pwrite (catches any
  byte-stomping past the 12-byte field, since the addr column starts ~13 bytes
  after the placeholder).

### Running Tests

```bash
cmake -DBUILD_TESTS=ON ..
make
ctest --output-on-failure
```

With `-DDISABLE_INSTRUMENTATION=ON` the integration suite is skipped at configure
time (it asserts on trace output the disabled hooks can never produce); unit tests
still build and run.

The suite also passes with `-DCMAKE_INTERPROCEDURAL_OPTIMIZATION=ON`, which optimizes
every target at link time (no CI job builds it). Two things make that work. The
library variants the tests build (`cslg_add_flag_variant()`) ask the linker for the
two hooks, as `callstacklogger::instrumented` does (`cslg_require_hooks()`): a
program optimized at link time does not list them among the symbols it needs, and
without the request the 17 tests whose programs link a variant and nothing else that
pulls the hooks in had empty traces, the hooks bound to glibc's empty ones (`U
__cyg_profile_func_enter@GLIBC_2.2.5`, GNU ld 2.46). And three fixtures compile their
own files without link-time optimization (`cslg_compile_without_lto()`, which adds
`-fno-lto` only where the target would get it), because the layout their tests need
exists only when every source file is compiled on its own; their link stays
optimized, since the libraries' archives then hold the compiler's intermediate code,
which with Clang only an optimizing link can read (a first attempt that switched the
whole target off failed to link with Clang: `file format not recognized`). The three:
`cslg_shared_inline_traced_program` (one copy of each shared function per file;
optimized at the link, GCC and Clang kept one copy and inlined the other files'
functions into `main`), `cslg_discarded_section_traced_program` (GCC generates the
code of all four files at the link, where the file compiled with `-g0` got debug
information and, without optimization, the functions that nothing calls stayed in the
program) and `cslg_split_dwarf_catch_traced_program_log_exceptions_elapsed` (GCC
writes no split DWARF for code it generates at the link). Before, 20 tests failed
with GCC 16.2, at RelWithDebInfo and without a build type alike, and one with Clang
22.1.

The one test program that crashes by design (`cslg_crash_traced_program_log_elapsed`)
disables core dumps itself. When experimenting with builds whose programs might crash
unexpectedly — a patched hook, a probe — run them as `prlimit --core=1:1 -- ctest ...`
(or wrap the single binary the same way): a core limit of exactly one byte makes the
kernel skip the `core_pattern` handler (systemd-coredump) entirely, so desktop crash
reporters stay quiet. `ulimit -c 0` is not enough — the handler is still invoked and
still logs the crash.

### Code Coverage

Requires `lcov` 2.0+ (Ubuntu 24.04, Fedora 40+). Older lcov versions use different flags.

```bash
cmake -B build -DBUILD_TESTS=ON -DCOVERAGE=ON
cmake --build build
cd build && ctest --output-on-failure && cd ..
lcov --capture --directory build --output-file coverage.info --ignore-errors mismatch,negative,inconsistent,inconsistent
lcov --remove coverage.info '/usr/*' '*/tests/*' '*/_deps/*' --output-file coverage.info
genhtml coverage.info --output-directory coverage-report
```

Notes:
- `COVERAGE=ON` compiles the C++ and the C sources with `--coverage
  -fprofile-update=atomic`; the C flags matter for `src/backtraceExtension.c` (the
  open wrapper and the layout check), and the libbacktrace sources compiled with it
  leave the report with the rest of `_deps/` — unless `FETCHCONTENT_SOURCE_DIR_CSLG_LIBBACKTRACE`
  points elsewhere, in which case that directory needs a `--remove` pattern of its own
  (README says so). The atomic
  counter updates are load-bearing: the multi-threaded `cslg_threaded_traced_test_program`
  runs the instrumented library (`trace.cpp`) on 4 worker threads that would otherwise
  race on the default non-atomic gcov counters. A lost update can drive a counter
  negative, and lcov 2.x's `geninfo` treats a negative count as a *fatal* error
  (`Unexpected negative count '-1'`), producing a nondeterministic coverage-job failure.
  Atomic updates remove the race; the `negative` entry in `--ignore-errors` is a
  belt-and-suspenders tolerance for any residual artifact.
- `--ignore-errors mismatch` bypasses lcov 2.0 strict checks that fail on gtest code.
- `inconsistent` (listed twice: once turns the error into a warning, twice also
  silences the warning) covers gcov 15's function records for Google Test's
  `TEST()` macros: a test's class and its functions share the macro's source line,
  gcov reports different end lines for them, and lcov 2.0 stops with "mismatched
  end line for ..._Test8TestBodyEv". Seen when GitHub's `ubuntu-latest` moved to
  Ubuntu 26.04 (gcc 15.2, lcov 2.0) in October 2026; master's last run on
  Ubuntu 24.04 (gcc 13.3) had no such records. The records are all in the test
  files, which `--remove '*/tests/*'` drops from the report anyway; reproduced in
  an `ubuntu:26.04` container on untouched unit test files.
- `--no-external` is NOT used: in lcov 2.0 it uses `--directory` as the base for
  "external" checks, which would wrongly exclude our `src/` files (outside `build/`).
  Instead, explicitly filter system headers via `--remove '/usr/*'`.

### Sanitizers

The `SANITIZE` CMake option applies ASan/UBSan/TSan to every cslg-owned target
(library + demo + test programs). The flags are attached as **PRIVATE** compile and
link options via the `cslg_apply_sanitizers(target)` helper defined at the root
`CMakeLists.txt` — never as INTERFACE on `callstacklogger`. This is deliberate:
external users who integrate via `add_subdirectory` / FetchContent must not inherit
sanitizer flags, otherwise their production builds would get sanitized at link time.

Accepted values: `address`, `undefined`, `address+undefined`, `thread`. ASan and TSan
are mutually exclusive. MSan is not supported (needs a fully MSan-instrumented
libstdc++/libc). Invocation:
```bash
cmake -B build-asan -DBUILD_TESTS=ON -DSANITIZE=address+undefined
cmake -B build-tsan -DBUILD_TESTS=ON -DSANITIZE=thread
```

LeakSanitizer runs without a suppression file (the libbfd suppressions of earlier
releases are gone): libbacktrace allocates through `mmap`, which LSan does not track,
and keeps what it read for the process lifetime by design; the resolver's own caches
are reachable from static storage. The ASan runs pass without suppressions on GCC and
Clang. The Clang builds need `libclang-rt-18-dev` (added to the Dockerfile) —
GCC ships its sanitizer runtimes with `g++`.

docker compose services: `sanitize-asan` and `sanitize-tsan` (GCC), plus
`sanitize-asan-clang` and `sanitize-tsan-clang` (Clang). All run the full test suite
under the respective sanitizer.

GitHub Actions CI runs the two GCC sanitizer services on every push and PR:
`sanitize-asan` (ASan + UBSan + LSan) and `sanitize-tsan` (TSan). Clang sanitizer
runs are not part of CI to keep the maintenance surface small — they remain
available locally via docker-compose. The sanitizer flags also reach
`cslg_libbacktrace` (`cslg_apply_sanitizers`), so the vendored symbolizer runs
sanitized too.

## CI/CD

GitHub Actions (`.github/workflows/ci.yml`) runs on push/PR to `master` with nine jobs,
all on `ubuntu-latest`, which has been Ubuntu 26.04 since October 2026. Those runners
install Ubuntu's packages for x86-64-v3 (`amd64v3` in the apt log), whose GCC 15.2 is
configured `--with-arch-64=x86-64-v3` and so builds AVX2 code by default, unlike the
plain amd64 packages of the same release (checked in an `ubuntu:26.04` container with
`APT::Architecture-Variants "amd64v3"`). A failure seen only in CI's GCC jobs can come
from that; adding `-march=x86-64-v3` to the C and C++ flags reproduces their builds.
The jobs:
- **gcc**: builds with `BUILD_TESTS=ON` and `COVERAGE=ON`, runs tests via `ctest`, generates and uploads the lcov HTML coverage report.
- **gcc-optimized**: builds with `-DCMAKE_BUILD_TYPE=RelWithDebInfo` (the build type README
  recommends to integrators), runs tests — pins caller resolution and the documented
  inlining semantics under optimization (the return-address mechanism, and the
  `get_call_stack()` chain the API test keeps physical with `noinline` +
  `-fno-optimize-sibling-calls`). Locally available as the `test-optimized` docker
  compose service.
- **clang**: builds with `-DCMAKE_C_COMPILER=clang -DCMAKE_CXX_COMPILER=clang++`, runs
  tests. Both compilers: libbacktrace and `src/backtraceExtension.c` are C, and with
  the C++ compiler alone they were compiled by GCC in every "Clang" job.
- **clang-optimized**: the same with `-DCMAKE_BUILD_TYPE=RelWithDebInfo`. Clang at -O2
  lays the instrumented code out differently from GCC at -O2 and from Clang at -O0
  (tail-called exit hooks, its own inlining and landing pads, no exit hook on the
  unwind path); the reconciliation and the LOG_EXCEPTIONS paths meet that combination
  only here — the inlined driver is built at -O2 in every job, the rest of the suite
  is not. Locally the `test-clang-optimized` compose service.
- **disabled-instrumentation**: `-DDISABLE_INSTRUMENTATION=ON` with every `LOG_*`
  option on, build plus the unit tests and the inertness check of `tests/disabled/`
  (the integration tests are skipped at configure time by design). Nothing else
  builds that configuration, whose `#ifdef` seams between the options and the kill
  switch would otherwise rot unnoticed. Locally the `test-disabled` compose service.
- **export-all-symbols**: `-DCSLG_EXPORT_ALL_SYMBOLS=ON` with every `LOG_*` option on,
  the full suite. Links every tracing program with `-rdynamic`, as every release
  before v1.0 did and as the root CMakeLists falls back to with a linker without
  `--export-dynamic-symbol` (GNU ld before binutils 2.35). No other job builds it, and
  `StrippedExecutableTest.StrippedWithoutSymbolsDegradesGracefully` has a branch
  (`CSLG_PROGRAMS_EXPORT_ALL_SYMBOLS`: names from the dynamic symbol table, `:???`
  lines) that only this job runs. Locally the `test-export-all` compose service.
- **trace-tools**: the tests of the trace tools, and the one job without a compiler. It
  installs the `runtime-eyes` package from `tools/` with pip on Python 3.10, the oldest
  version the package declares, and runs `python3 -m unittest discover -s tests/tools -v`.
  The package brings the pinned MCP SDK, so the server tests run too (they are skipped
  where `mcp` is not installed). No compose service: the Docker image has no Python. See
  "Trace Tools, Skill and MCP Server".
- **sanitize-asan**: builds with `SANITIZE=address+undefined`, runs tests under ASan + UBSan + LSan (no suppressions).
- **sanitize-tsan**: builds with `SANITIZE=thread`, runs tests under TSan.

Clang sanitizer runs are intentionally NOT in CI — Clang's LSan drifts across toolchain versions and would add maintenance noise. Available locally via docker-compose. None of the jobs installs `binutils-dev` any more; the seven that run the integration tests install `libc6-dbg` (file and line for libc frames) and, for coverage, `lcov`.

## Code Style

- **Formatter:** clang-format with WebKit-based style
- **Column limit:** 110
- **Indent:** 4 spaces (no tabs)
- **Braces:** Attach style (K&R / same-line)
- **Pointer alignment:** Left (`int* ptr`)
- **Namespace indentation:** None
- **Short functions:** Inline only allowed on single line
- **Include sorting:** Enabled
- **Template declarations:** Always break after

## Namespaces

- `instrumentation::` - All symbol resolution and call stack logic
- `utils::` - Formatting and time utilities
- Anonymous namespace in `callStack.cpp` for `demangle_cxa()` and `own_frame()`;
  `is_std_library_symbol()` lives in `include/stdSymbolFilter.h` (namespace
  `instrumentation`, consulted only under Clang)

## Design Decisions & Caveats

1. **Linux-only:** Relies on `/proc/self/cmdline`, `/proc/self/exe`, `/proc/self/maps`,
   `dladdr1`, libbacktrace's ELF/DWARF reader, `backtrace`, `localtime_r`, `O_NOFOLLOW`.
   Supports both GCC and Clang compilers.
   **Std library exclusion uses a two-tier approach:**
   - GCC: compile-time via `-finstrument-functions-exclude-file-list` (auto-discovered paths)
   - Clang: runtime via `is_std_library_symbol()` mangled name filter in `resolve_function_name()`
   Both compilers use plain `-finstrument-functions` for user code. The callstacklogger library
   is compiled WITHOUT instrumentation flags (split compilation) because all its functions
   have `NO_INSTRUMENT`. This avoids linker errors with constexpr libstdc++ functions (e.g.,
   `basic_string::_M_init_local_buf`) that have no out-of-line symbol in libstdc++.so — the
   library uses `std::string` extensively but doesn't need instrumentation. A thread_local
   re-entrancy guard in
   `__cyg_profile_func_enter` prevents recursive instrumentation from within the resolve
   pipeline (critical for Clang). Shutdown uses `atexit()` to disable instrumentation
   before the destructors of user statics constructed pre-`trace_begin` run (exit
   handlers are LIFO; resolver-side statics are deliberately leaked, so no ordering
   with them exists at all). The enter hook is additionally an **exception barrier**: its
   resolve/format/log work runs inside `try/catch(...)` with state mutations placed after
   the last throwing operation, so an OOM-time `bad_alloc` can never propagate out of the
   hook into the traced program — the frame just goes untraced and pairing stays intact
   (the exit hook performs no throwing operations and needs no barrier).
2. **Full multi-threaded support:** Each thread writes to its own independent trace
   file. Main → `CSLG_OUTPUT_FILE` (or `trace.out`); workers → `<base>_tid_<gettid>`
   where `<gettid>` is the Linux kernel TID from `syscall(SYS_gettid)` (cached per
   thread in `t_state.cached_tid` to avoid a syscall per trace call).
   Per-thread state lives in the `PerThreadState` thread_local struct; per-thread
   `FILE*` lives in an RAII `PerThreadTraceFile` member whose destructor runs on
   thread exit. **Zero mutex on the hot write path** — each thread writes to its own
   FILE*. `open_files_mutex` is taken only during open (once per thread) and during
   shutdown (to fflush the registry). `s_resolver_mutex` serializes every call into
   libbacktrace and the shared memoization caches (libbacktrace's lazy per-unit
   parsing must not run twice); a warm traced call never takes it — the per-thread
   front caches of `frontCache.h` answer it (see the memoization paragraph in the
   resolution pipeline); `dladdr1()` runs outside it (lock-order rule, see there)
   and file I/O is fully parallel.
   **Shutdown does NOT close other threads' descriptors** — it only fflushes — to
   avoid UAF on the stdio FILE struct and fd-number-reuse for patch_fd (see the
   Trace File Lifecycle section above). Per-thread destructors close on thread exit.
   Worst-case shutdown artifact is one torn final line per thread. `fork()` is
   not supported — child inherits parent's thread_local FILE* pointers.
   `localtime_r` replaces `std::localtime` for thread-safe timestamp formatting.
3. **Caller comes from the hook argument, not a stack walk:** `addressResolver::resolve()`
   resolves `caller - 1`, where `caller` is the return address both compilers pass to
   `__cyg_profile_func_enter`. Nothing in the hook or resolver depends on the shape
   of the call chain, so helpers may be inlined or split freely and the library needs
   no `noinline` attributes or unwind tables of its own (see "Caller Location From
   the Hook's Return Address").
4. **Append mode:** Trace output is opened with `O_APPEND | O_NOFOLLOW` - multiple runs
   accumulate, separated by timestamped headers; output is line-buffered (`_IOLBF`)
   with `0600` permissions (owner read/write only). Note `O_NOFOLLOW` rejects a
   symlink only as the FINAL path component — intermediate directories are still
   followed, so the trace path should point at a trusted directory, and the library
   must not be used in setuid/setgid binaries (the path comes from the environment).
5. **Configurable output:** Set `CSLG_OUTPUT_FILE` environment variable to redirect trace
   output to a custom path (defaults to `"trace.out"`). A relative path is resolved
   against the working directory at program start (see Trace File Lifecycle)
6. **Performance overhead:** The first call for each callee/call-site address triggers
   full symbol resolution (object registration on the very first address of an object,
   then the symbol-table and DWARF lookups); repeat calls hit the per-address memoization caches
   (see Symbol Resolution Pipeline) and cost a hash lookup plus the file write. Still
   a debugging/tracing tool, not for production use. The warm path allocates nothing:
   the enter hook formats from pointers into the caches (`ResolvedFrameView`) into
   stack buffers (`pretty_time_into`, `format_into`). Measured on a Fedora 44 VM with
   the `hpet` clocksource (GCC 16, library at -O0, trace written to `/dev/null`): about
   2.7 µs per warm traced call, of which the frame reconciliation is about 0.3 µs
   (under 0.1 µs at RelWithDebInfo), and a few hundred `malloc` calls for 200,000 traced
   calls — all of them from the cold path — down from about 4.4 µs and three `malloc`s
   per call before the unwinder removal and the view-based hook. On a `tsc`
   clocksource the `clock_gettime`-bound parts shrink by another microsecond or so.
   Since the per-thread front caches a warm call takes no lock: in a hot loop it
   costs about 10 % less than through the shared maps (2.96 µs against 3.26 µs in
   the lock probe, library at -O0) and the same with 4 and 8 threads tracing at
   once, where the shared mutex alone made it 4.0 and 5.3 µs.
7. **Header-only utilities:** `format.h`, `prettyTime.h`, `durationFormat.h`,
   `traceFilePath.h`, `stdSymbolFilter.h`, `frontCache.h` contain inline implementations in headers
   (definitions in headers, not just declarations).
8. **Per-function timing (`LOG_ELAPSED`)**: opt-in. Each thread opens a SECOND
   non-O_APPEND fd to its trace file (reopened via `/proc/self/fd/<fd>` so it is
   pinned to the same inode as the first fd) solely so `pwrite()` honors explicit
   byte offsets (Linux silently redirects pwrite to EOF when the fd has O_APPEND).
   Enter handler writes a 12-byte `[  pending ]` placeholder spliced after the
   timestamp; exit handler patches it in place with the SI-auto-scaled duration.
   Placeholder offset derived from `utils::PRETTY_TIME_LENGTH` (no magic
   numbers); a unit test plus an always-on runtime check in `trace_begin()`
   (active in NDEBUG builds too) guard against format-string drift. Crash-safe: lines that don't get patched stay as
   `[  pending ]`, identifying which frames were active at the crash. Zero
   overhead when `LOG_ELAPSED=OFF` — all code is `#ifdef`-guarded, the binary
   is byte-identical to a build without the option. See "Per-Function Timing
   (LOG_ELAPSED)" in the Architecture section above.
9. **Exceptions under Clang and `longjmp` (both repaired in every build):** Clang's
   `-finstrument-functions` does not emit `__cyg_profile_func_exit` on the
   exception-unwind path — frames unwound by a throw never run their exit hook. GCC
   emits the exit call on the exceptional path too (like a cleanup), so its enter/exit
   stay paired (verified empirically with a minimal probe at -O0 and -O2 on both
   compilers). `longjmp`/`setjmp` runs no cleanups at all, so jumped-over frames' exit
   hooks never fire on either compiler. Both used to leave one stale entry per skipped
   frame on the per-thread frame stack: `current_stack_depth` and tree indentation
   drifted deeper for the rest of the thread, and with `LOG_ELAPSED` subsequent exits
   popped the stale slots, patching durations onto the wrong (already-unwound) lines
   while the frames that kept running stayed `[  pending ]`. The frame reconciliation
   (see "Frame Reconciliation After Non-Local Exits") repairs both: records keyed by
   stack LEVEL disambiguate recursive frames — which is what an earlier idea, a
   callee-address self-heal, could not do, and why it was rejected — and the dead
   records are reclaimed at the next hook. What stays compiler-specific is what the
   unwound frames' own lines show: GCC's exit hooks ran (measured durations under
   `LOG_ELAPSED`), Clang's did not (`[  pending ]`, or `[~ unwound ]` with
   `LOG_EXCEPTIONS`). Documented in README's "Compiler-specific instrumentation";
   pinned by `ExceptionUnwindTest` on both compilers and by `LongjmpTest`.
10. **The hooks are opaque to `pthread_cancel`:** both hooks that contain cancellation
   points (the enter hook: `fwrite`, the lazy `open`, the symbolizer's reads; the LOG_ELAPSED exit
   hook: `pwrite`) run with cancellation disabled via `pthread_setcancelstate`. This is
   load-bearing: GCC and Clang emit the hook call as non-throwing, so the instrumented
   function has no unwind entry for that call site and ANY unwind leaving a hook —
   a C++ exception or glibc's forced unwind for cancellation — terminates the process
   (verified: a `throw` from a probe hook is never caught by the caller's `catch`; a
   cancellation landing in `fwrite` inside the hook died with "FATAL: exception not
   rethrown" / `std::terminate`). The same fact is why the enter hook's `catch (...)`
   barrier must never let anything escape. With cancellation disabled the tracer adds
   no cancellation points: a pending request is acted on at the program's own next
   cancellation point. Pinned by `PthreadCancelTest` (2 tests, `cslg_cancel_traced_program`).
   Asynchronous cancellation stays unsupported. The library links `Threads::Threads`
   for `pthread_setcancelstate` (in libc since glibc 2.34, libpthread before).
11. **Not traced by design:** hooks that fire before `trace_begin` (global
   constructors that happen to run first — cross-TU constructor order is not
   defined) or after `trace_shutdown` (later `atexit` handlers, static
   destructors) find `get_thread_fp()` returning nullptr and log nothing. Frames
   still on the stack when `exit()` is called never run their exit hook, so with
   `LOG_ELAPSED` their lines keep `[  pending ]` exactly like after a crash
   (README "What is not traced").
12. **Signal handlers must not be instrumented (known limitation):** the hooks
   allocate, lock `s_resolver_mutex`, and use stdio — none async-signal-safe
   (libbacktrace's own README calls its lookups async-signal-safe after a first
   call; that does not make the hooks so). A signal
   interrupting a thread mid-`malloc` whose handler runs instrumented functions
   re-enters the allocator on the same thread and can deadlock. (The
   `t_in_instrumentation` guard incidentally covers signals landing *inside* the
   resolve pipeline, but not the interrupted-allocator case.) Signal handlers
   should live in a TU compiled without `-finstrument-functions` or carry
   `NO_INSTRUMENT`. Documented in README's Thread Safety section.

13. **The symbolizer is libbacktrace, vendored, registered per object (the license fix):**
   libbfd is GPL-3.0-or-later and made every shipped instrumented program a GPL
   program, which the commercial license cannot cover; `THIRD_PARTY.md` has the
   before/after tables. libbacktrace (BSD-3-Clause) replaced it in v1.0 with the
   one-state-plus-extension design described in the resolution pipeline (why the
   public API alone could not register plugins and dlopen()ed libraries, the
   `elf_add()` dependency, the load-bias rule, the name mapping that keeps the
   output byte-identical except for the retired `<bfd_error>` texts). Alternatives
   considered and why not: elfutils' libdw (LGPL-3.0-or-later / GPL-2.0-or-later),
   libdwarf (LGPL-2.1), cpptrace and backward-cpp (MIT, but they resolve through
   libdwarf, libdw or libbfd), LLVM's DebugInfo (permissive but enormous), LIEF
   (DWARF only in the paid edition), `addr2line` / `llvm-symbolizer` as a child
   process (far too slow per call, tools needed on the target), an own DWARF parser
   (weeks of work libbacktrace has done). The vendored C code is compiled at -O2 in
   every build type; unoptimized, the first lookups in an object took about twice as
   long (`bench/`). Measured with `bench/run_bench.sh` on the reference host against
   the libbfd build: the warm per-call cost is unchanged, the cold cost per new
   address is within 10 % at -O0 and about 30 % lower at RelWithDebInfo, the
   one-time registration of an object (2000 functions) is 10–15 % slower (libbacktrace
   builds its unit address map and sorts the symbol table up front, where BFD parsed
   DWARF lazily), and the resident memory after tracing is about half.

## Trace Tools, Skill and MCP Server (`tools/`)

Three Python readers for the trace files, a Claude Code skill and an MCP server, all
MIT-licensed (`tools/LICENSE`, copyright Tomasz Augustyn) while the library stays
AGPLv3. One rule shapes the layout: **each tool's code exists in exactly one place.**
`tools/` is at once the Python project root (`pyproject.toml`, package `runtime_eyes`),
the Claude Code plugin root (`.claude-plugin/plugin.json`, `skills/runtime-eyes/SKILL.md`)
and the folder the MCP Registry entry (`server.json`) describes, so the installed skill runs
`python3 ${CLAUDE_PLUGIN_ROOT}/runtime_eyes/cslg_*.py` with plain Python, the wheel ships
the same files, and a plain checkout runs them as scripts. Each script's top-level code is
a function returning the text it prints (`crash_tail(path, full_names)`, `digest(path,
budget, depth, focus, thread, slowest, full_names, flat, count, only, called_from, compare,
frequent, by_line, brief)`,
`to_perfetto(path, output)` returning a one-line summary) plus an
argparse wrapper; `cli.py` dispatches the `runtime-eyes` subcommands to those `main()`s and
`mcp_server.py` wraps the functions as the four MCP tools (`trace_crash_tail`,
`trace_digest`, `trace_to_perfetto`, `tracing_setup`). The scripts import the shared modules
as `from . import cslg_trace` with a fallback to `import cslg_trace` (`cslg_names` likewise),
which is what lets one file serve both as a package module and as a plain script.

- **Reader (`cslg_trace.py`).** One regex per line; the first traced function of a run is at
  depth 0 (no glyph), `|  ` per level plus a glyph (`|_`, `!_`, `~_`, `!!`) below. A line
  deeper than the 256 levels the library draws (`MAX_DRAWN_DEPTH`) has `|  ` 255 times, then
  `(depth N) `, then its glyph, and its depth is N; `tree_prefix()` writes that prefix, and
  the digest draws its lines and its summary lines with it, so its layout stays the trace's.
  A line of an older library (`|  ` for every level) still reads by the count. The
  12-character field is parsed into status (`done`, `pending`, `unwound`, `saturated`,
  `event`), flag byte and nanoseconds; a `what()` text may contain unescaped quotes, so the
  message is what lies between the first ` "` and the last `"`. A header starts a run; a file
  without any header (the README's examples) is one run. Malformed lines are counted, never
  fatal. `select_latest_run(path)` resolves a main or worker file to the main file's last run
  plus the worker files whose last header is at or after it (`<main>_tid_<id>` by name);
  `find_trace_files(dir)` lists main files with their workers. Trees are built iteratively
  (a 3000-deep recursion would exceed Python's recursion limit), and the digest's bottom-up
  passes walk the lines in reversed pre-order for the same reason. A run with a header and
  no call line (what a binary stripped of its symbols leaves behind, with a warning on its
  standard error) gets the shared message `NO_CALL_LINES` from both readers; the crash tail
  used to answer it with its advice for a missing duration column. `few_calls_hint(runs)`
  gives both readers one question for a run with fewer than `FEW_CALLS` (5) call lines:
  whether every target that holds the program's code is linked with the instrumented
  target. A program whose code lies in a library target that was not linked leaves `main`
  and a call or two (two call lines in the yaml-cpp trial of 2 December 2026), and the
  readers used to print such a trace without a word. `call_ordinal()` and
  `call_ordinals()`, the count behind `call N from this line`, live here because the crash
  tail and the digest's flat list both print it.
- **Short names and call sites (`cslg_names.py`).** A trace spells every parameter type in
  full: `std::map<std::string, double>` takes about 300 characters, and a real program's
  lines averaged 308 characters in the end-to-end trial of 12 November 2026, so the digest's
  8000 characters showed two levels of the tree. The crash tail and the digest therefore
  print a short form, and `--full-names` (MCP: `full_names`) prints the trace's own text.
  `shorten_name()` takes a demangled name apart by its angle brackets and rewrites the
  standard templates it knows: `basic_string` and `basic_string_view` become `std::string`,
  `std::wstring`, `std::u8string`, ...; the stream classes become `std::ostream` and its
  relatives; containers, `unique_ptr` and the container adapters lose the trailing
  arguments that equal their defaults; the inline namespaces `__cxx11`, `__1` and `_V2` and
  ABI tags (`[abi:cxx11]`) go. **Every rewrite stands for exactly the same type:** an
  argument is left out only when it is, character for character, the default built from the
  arguments before it (`std::less<K>`, `std::allocator<std::pair<K const, V> >`), so a map
  with its own comparator keeps it, and a default in front of a custom argument stays as
  well, because template arguments are positional. The angle characters of operator names
  (`operator<`, `operator<<`, `operator->`) are masked first; a name whose brackets do not
  balance (the tracer cuts a line at 2048 bytes) is returned unchanged. The closing-bracket
  spelling of the input is kept (`> >` from the GNU demangler, `>>` from LLVM's). The rules
  are a table (`_RULES`: how each default is built, and the alias for the character types);
  `std::chrono` durations are deliberately not in it, because the right alias depends on the
  platform's integer types. `site_root()` gives the directory the call sites are shown
  relative to: the one every absolute call site shares, or, when they share none because
  some lie under `/usr/` (a comparator or a copy constructor called from a standard header),
  the one the others share; the system call sites are then printed whole. The digest's old
  rule gave up as soon as one call site lay outside. `Shortener` applies both to one
  selection of runs, rebuilds a trace line from its columns and the short body
  (`Line.body_at` is where the body starts), never touches an exception's message, and
  returns the lines both readers print under their first line about what was shortened
  (`lines()`): the directory the call sites are relative to on a line of its own, then one
  sentence. As one line, the first form, the note was 375 characters long in the yaml-cpp
  trial and 607 for the same project in a deeper folder. Its remark about the MCP
  parameter went: the parameter has the option's name. Measured on the
  `billing` sample: 247 to 128 characters per line on average, the crash tail's output
  13,932 to 5,377 characters, and the digest's 8000 characters hold the whole run instead
  of two levels of it. The tests' long names are real demangler output (GCC 16 with
  libstdc++ through `nm -C`, the same symbols through `llvm-cxxfilt`, and mangled names with
  libc++'s `std::__1` through both); a libc++ build itself was not available.
- **crash tail.** The thread with a `terminate` line first, else the one whose last line is
  the latest; pending frames innermost first (a chain longer than 25 shows the innermost 20
  and the outermost 4); the terminate line and the last throw/rethrow before it; the last 30
  lines (in short form; with `--full-names` they are the file's lines byte for byte); one
  line per other thread. Without a duration column it says so and shows what it can. It
  says "frames active when the process ended", never "crash". **Call counts**
  (`call_ordinals`): a frame that was not the first call from its call site ends in
  `, call N from this line)`: N counts the calls with the same name and the same call site
  among the children of the frame's parent, up to the frame itself. The count is exact; the
  step from it to "the Nth item of the input" is not (a loop that skips items, another
  order, two calls per pass, several threads), which the legend under the frames and the
  skill say. It replaced the idea of teaching agents to count on the digest's output, where
  `×N` folding and the budget get in the way. A call site without a line number
  (`function:???`) and a frame without a parent get no count. **Exit status**
  (`ENDED_WITHOUT_TERMINATE`): the trace has no line for a signal or an exit code, so when
  frames were active and no terminate line exists, the output says how to read the run's
  exit status (above 128 a signal, `kill -l <status>` names it; 139 SIGSEGV, 134 SIGABRT)
  and that a sanitizer or a signal handler replaces it (the same null read ends with 139 in
  a plain build and with 1 under AddressSanitizer). The sentence lives in the tool's output
  so that skill users and MCP users get it from one place. A missing terminate line does
  not rule out an exception: a build without `LOG_EXCEPTIONS` writes no exception lines,
  and its trace of an exception nothing caught has pending frames, no terminate line and
  exit status 134 (built and run on 30 November 2026). The first version said "no terminate
  line, so no uncaught exception"; it now says that none was recorded and that a build
  without the option records none. Where the trace settles the question, the sentence says
  so (`_records_exceptions`, `ENDED_WITHOUT_TERMINATE_RECORDED`): a run with an event line
  or a marked frame comes from a build that records exceptions, so no uncaught one ended
  it. **A normal end** was one sentence. When the run holds exception events, the output
  now adds how many of each kind, the last throw with the last event (a catch line does
  not say where the exception was thrown), and a pointer to the digest
  (`_exception_summary`): a program that catches its error and returns 0 read like a clean
  run. The report for a directory adds the number of events to the line of a trace that
  returned normally.
- **digest.** Identical adjacent siblings (name, call site, how the frame ended, children,
  recursively) fold into `×N`; a depth limit turns deeper subtrees into
  `… (+K calls, D levels deeper)`; `--focus` keeps the paths to matching calls and says how
  many calls match (calls, with folded repeats counted, not lines). Protected
  lines (pending, events, `!_`/`~_`) and their root paths are never hidden. Over the budget
  the text is shortened in the task's order: depth down one level at a time (not below two
  levels under the root until the next two rules ran), then runs of siblings keep their
  first and last 3, then unprotected subtrees farthest from the protected lines are cut
  (binary search for the fewest cuts); only then the depth may fall to the roots. Output
  exceeds the budget only when the protected lines alone do. **With `--focus` and matches,
  another order applies** (`_fit_around_the_focus`), because the general one hid the very
  calls the focus asked for (its depth rule cuts by level, its cuts by distance from the
  protected lines): first fewer levels are shown below the matching calls (binary search
  for the most that fit, down to one), then long sibling runs below them keep their first
  and last 3, then nothing is shown below them; only then matching lines go, one at a time,
  each with the path that led to nothing else. The order is `drop_rank`: farthest from the
  protected lines first and, of those equally far, from the middle of the run outwards, so
  the matches next to a crash and the first and last ones stay longest. Every node stores
  the rank after which nothing matching is left below it, so the renderer needs one
  comparison per node for any number of dropped lines. A summary line that stands for
  matching calls ends in `, N of them matching`, and the last line says how many of all
  matching calls are hidden (counted exactly: the renderer multiplies the folded repeats of
  a line's ancestors). `--focus` matches a call by the trace's spelling and by the short
  form. A rendering that is only tested against the budget stops as soon as it is too long
  (`render(room)`); the result itself is always rendered whole (`complete=True`). That
  keeps the hard case, 25,000 matches that do not fold in a 100,000-line trace, at 1.4 s
  (3.1 s before) and made the shortening without focus faster as well.
  **What the focus matched** (`_focus_header`): `--focus` matches a part of a name, and a
  word can match more functions than was meant. `--focus RegisterAnchor` on a yaml-cpp
  trace matched 58 calls, 55 of `NodeBuilder::RegisterAnchor` and 3 of
  `SingleDocParser::RegisterAnchor`, and the output did not say so; two of the four agents
  in the trial of 2 December 2026 lost a round to it. When more than one function matches,
  the header now says `N matching calls of K functions:` and lists up to
  `FUNCTIONS_LISTED` (8) of them with their counts, the one with the most calls first.
  **`--flat`** (`_flat`, only with a focus; the MCP tool's `flat`): the matching calls as
  a list and no tree, one line per call in the trace's order: its number, its duration,
  the call with its call site, the function it was made in, and behind a function which
  call from its line it was when it was not the first. Up to `FLAT_POSITIONS` (2) of the
  nearest callers with such a count are named (`in score, under process_request (call 3
  from null_deref.cpp:44)`), which is what tells the passes of a loop apart. Over the
  budget the first calls and the last `FLAT_LAST` (3) stay, and the last line says how
  many are listed. The list exists because the tree gives every match the whole path down
  to it, folds identical calls and cuts by the budget, so the plain order of the matching
  calls could not be read from it: three of the four agents of that trial wanted it, and
  two got it with `grep` on the trace file. **No path fits** (`_first_matches`): a broad
  focus could show none of its matches. `--focus '::Match<'` matched 26,546 calls of that
  trace, and the whole tree was the line `… (+136042 calls, 26546 of them matching)`. When
  no matching call keeps the path that leads to it, the first ones (up to `FLAT_FALLBACK`,
  5, as far as the budget has room, and always one) are listed under the tree without
  their paths, and the last line says so and names `--flat`. **No match** (`NO_MATCH`): a
  focus that matches no call prints one sentence under its header line in both forms: no
  function with this text in its name ran, check the spelling and that the code is traced.
  For the question "which branch was taken" that answer is the finding, and the tool said
  `0 matching calls` and nothing more. The flat list's first line explains its three
  places for a count (on the call, on the function it was made in, and `under F` for
  callers further out) and that callers which were a first call are not named: the
  explanation lives in the output, like the crash tail's legend, so that MCP users read it
  too. **Over the budget** (`_within_budget_or_said`): the protected lines are never
  hidden, so a run with many of them gives an output longer than the budget, and nothing
  said so (1,123 characters for a budget of 200 on the caught-exception sample; 17,895 at
  the default budget in the yaml-cpp trial, for a trace with 13 marked frames). The line in
  front of the last one now says that nothing more can be hidden and how many frames still
  pending, exception lines and frames left by an exception or a longjmp the run has. The
  last line stays the one on what is hidden, which the skill, the help and the tests rely
  on. The flat list has its own sentence: it keeps its first call and its last three
  whatever the budget. **`call N from this line` in the tree** (`visible_items`,
  `node_text`, `CALL_NOTE`): a line whose call was not the first one the caller made from
  that line says which it was, by the count the crash tail and the flat list use
  (`trace.call_ordinal`, one memory per digest for all renderings); a folded line names
  the calls it stands for (`calls 2 to 4 from this line`), and one line in front of the
  last one explains the note when a tree has one. The rule is the same in all three
  outputs on purpose: a line without the note is a first call. A first version printed
  the note only where earlier calls from the line were folded or hidden, so that a whole
  tree kept its text. It left the note out in the very case it was asked for: four
  subtrees of four list items in a yaml-cpp trace, all four shown, 8 lines apart at more
  than ten levels of indentation, which the reader had counted by eye. The uniform rule
  costs 3.4 % more characters on the `billing` sample, whose whole run still fits 8000,
  and under 1 % on whole trees of 26,000 and 135,000 lines. A line's note depends on that
  line alone, so hiding other lines never lengthens the text, which the binary searches
  of the shortening rely on; the first version did not have that property either.
  **`--count`** (`_calls_inside`,
  `_differing_counts`, `_counts_text`; only with `--flat`): each listed call gets a column
  `N inside`, the calls whose name contains the counted word that were made inside it at
  any depth, from one bottom-up pass over the run. In front of the list, the listed calls
  that one call of their caller made from one line (the key of `call_ordinal`: usually the
  passes of a loop) are compared, and a group whose counts differ is named with its counts
  in the order of the calls, `3, 3, 3, 0`; runs of four or more equal counts are written
  `0 ×9`, at most `GROUPS_LISTED` (6) groups and `COUNTS_LISTED` (24) parts each. A group
  comes with the numbers its calls have in the list (all of them up to `NUMBERS_LISTED`,
  12; for a longer loop the calls whose count is not the most frequent one), since the
  list may be cut in the middle and `--only` takes such a number. When no call of a caller
  made two of the listed calls from one line, one sentence says that there is no group to
  compare. The block is what answers the question the option exists for. The json case of the yaml-cpp trial
  asked what three accepted list items do that the rejected fourth does not; the agent
  found "three calls of `ScanValue` for each healthy item, none for the failing one" with
  four focus runs and sums made by hand. The per-item function there, `Scanner::empty()`
  called from one line of `HandleBlockSequence`, has 132 calls from 13 call sites, and at
  the default budget the flat list shows its first 30 and last 3 lines: three of the four
  lines that matter are not among them. With the block the answer is one line of the
  header.
  **`--only N`** (`digest`, `_structural_keys`, `build_tree`; with a focus, without
  `--flat`): the call that the flat list numbers N is the focus, and no other. The header
  shows that call's line of the list, and the tree the path to it and what it did inside;
  the other calls of the function are "other calls". The call gets a structural key of its
  own, which its callers inherit through their children's keys, so neither it nor its path
  folds into a `×N` line with identical neighbours. No list of first matches is put under
  the tree when the path does not fit, since the header names the call already.
  **`--called-from FILE:LINE`** (`_site_matcher`, `_focus_matcher`, `_focus_words`,
  `_no_match`): a focus by call site. The test of a focus takes a line of the trace, no
  longer a name, and passes it when the name matches (if `--focus` is given) and the call
  site matches (if `--called-from` is given). A text that ends in a line number takes the
  call sites that end with it, so `:4` is not line 44; a number alone is a line number; a
  text without one takes the call sites whose file contains it. The site in the trace and
  the short form the digest prints are both tried, without regard to case. Everything
  that needed `--focus` (`--flat`, `--count`, `--compare`, `--only`) takes either kind,
  and the header says which: `Focus on calls made from 'singledocparser.cpp:187'`. A
  focus of both kinds that matches nothing says how many calls match each half alone.
  The reason: `Scanner::empty()` in the yaml-cpp trace has 132 calls, of which the four
  that a loop made from one line were the ones asked about.
  **`--compare`** (`_compared`, `_differing_rows`, `_made_inside`, `_usual`; only with
  `--flat`): `--count` for every function at once. The groups are the ones of `--count`:
  the listed calls that one call of their caller made from one line. For each group,
  every function called inside its calls at any depth is counted per call, and so is
  every exception event, by its kind and type; what has the same count in all calls is
  dropped, and the rest is printed one row each, `YAML::Scanner::ScanValue(): 3, 3, 3, 0`.
  The order is the point, since in the yaml-cpp case 150 functions differ between the four
  calls: first what differs in the fewest calls, measured against the count most of the
  calls have (`_usual`); of that, first what did not happen at all in some of the calls,
  which is a branch taken or not taken, where `14, 14, 14, 11` is the same work on less
  input; then what stands closest to the calls; then the order of the trace. A first
  version without the second key put `ScanValue: 3, 3, 3, 0` ninth of twelve. At most
  `COMPARED_LISTED` (12) rows per group and `GROUPS_LISTED` groups; groups whose calls
  did the same inside are counted in one line. In a group of more than `NUMBERS_LISTED`
  calls, a row names the calls that differ by their numbers in the list when they are at
  most `ODD_CALLS_NAMED` (3). The fourth trial asked for this: its agent ran `--count`
  eight times with guessed names.
  **`--frequent N`** (`_frequent`): under the tree or the list, the N functions with the
  most calls and each one's share of the run's calls, with one line that sends the reader
  to the setup text's section "When the trace is too large" (`SETUP_SECTION_ON_SIZE`; a
  test keeps the heading, the digest's line and the skill's sentence the same). The list
  is counted in the trace at hand, since which functions fill a trace differs from
  project to project: in the yaml-cpp trace the ten most frequent of 352 functions make
  45.3 % of the calls.
  **Several texts in a focus** (`_texts`, `_either`, `_texts_without_a_match`): `--focus`
  and `--called-from` can each be given several times (`action="append"`; the MCP tool's
  `focus` and `called_from` take a text or a list of texts). A call passes when its name
  contains one of the names and its call site matches one of the sites, so texts of one
  kind are alternatives and the two kinds still narrow each other. Nothing else had to
  change, since a focus is a test of a line: the flat list, `--count`, `--compare`,
  `--only`, `--by-line` and the tree take the wider test as they took the narrower one.
  The header writes the texts as `'a', 'b' or 'c'`. Each text is also tried alone, and
  the ones of a kind that match no call are named in one line under the header (`Nothing
  matches 'LookupAnchr' alone: ...`): with one text "no call matches" is the whole answer, but with two the
  list of the other would hide a misspelled name, and its reader would conclude that the
  function never ran. The agent of the anchors case asked for this: it wanted the
  registrations and the look-ups of the anchors in one list, a second `--focus` was
  dropped without a word then (and refused after the comparison), `--focus 'A|B'`
  matched nothing, and the shared word `Anchor` matched 173 calls of 19 functions. With
  the three names the list has 11 lines.
  **`--by-line`** (`_by_line`, `_by_line_block`, `_own_calls`, `_fold_repeats`,
  `_fold_stretches`, `_order_text`, `_by_line_notes`; with a focus, without `--flat`): a
  table in place of the tree. For one call (`--only N`, or a function the focus matches
  once) it has a row per place and called function with the number of calls, sorted by
  file and line with the function's own file first, and under it the order of the calls
  by line number: `34, (69, 77, 40 ×3) ×5, 85`. The order is folded in two steps. The same
  place several times in a row becomes `40 ×3`. Then a stretch of up to `ORDER_PERIOD`
  (12) parts that repeats becomes `(...) ×N`, the stretch folded in itself first and the
  whole again until nothing changes, so a loop in a loop reads `(x, (a, b) ×3) ×4`; at
  each position the repeat that covers the most parts is taken. An order longer than its
  room (what the budget leaves, and `ORDER_ROOM` = 600 characters at least) keeps its
  start and its end and counts the calls between. For several calls of a function a row
  has one count per call in the order of the list, written as `--count` writes them, and
  there is no order. When the focus matches several functions, the first
  `BY_LINE_FUNCTIONS` (4) get a table and the next ones while the budget has room; the
  rest are named in one line, up to `BY_LINE_NAMED` (6). Among more
  than `NUMBERS_LISTED` (12) calls, a row whose count differs from the usual one in at
  most `BY_LINE_ODD_NAMED` (6) calls names them by their numbers in the list, as in
  `LookupAnchor(...): 0 ×19, 1, 0 ×4, 1, 0 ×19, 1, 0 ×13, 1  (calls 20, 25, 45, 59 of the
  list)` for the 59 calls of `HandleNode` in the anchors trace: those are the numbers
  `--only` takes, and the row alone would leave the reader counting. Counted are
  the lines directly below a call, exception events included, never what lies below
  those. Two marks can stand in place of a line: `?` for a call site without a line
  number, and `*` for a call that carries the call site of the listed call itself. The
  second is what the hook of an inlined function reports (its host's return address):
  in an optimized build, and for an always-inline function in every build (in a Debug
  trace of spdlog the constructors of `fmt::basic_format_string` are such rows). A
  function whose code lies on the line it was called from looks the same (yaml-cpp's
  `CharSetMask<...>::Value()`, a template that calls its next instantiation on one line),
  so the note in the output names both readings. 7 to 14 % of the calls in the Debug
  traces of yaml-cpp carry their caller's call site, and 39 % in the optimized one. A
  call that had not returned, or that an exception or a longjmp left, says so under its
  order. The reason for the option: in the real bug of the comparison the agent wrote the
  132,781 characters of one call's tree to a file to read the order of its calls, and ran
  four more commands for five counts. The table has those counts in one row each
  (`src/scanscalar.cpp:77  YAML::Stream::get(): 6, 5, 18, 4, 47, 7, 15` for the seven
  calls of `ScanScalar`), and the order of the fifth call shows its loop pass by pass. It
  was tried on a second project of another kind as well, a Debug trace of spdlog's
  example program (181,083 calls, three threads): the loop of the pattern compiler reads
  `(1422, 1424, 1400, 1404, 1410) ×4, 1422, 1424 ×3, (1400, 1404, 1410) ×3, ...`.
  **`--brief`** (`brief` in `digest()` and in the functions that write a form's notes;
  `Selection.describe(advice=False)`): leaves out the sentences that explain the form of
  the output and are the same for every trace. Those are the line on durations and `×N`,
  the lines on short names and on the directory of the call sites, `CALL_NOTE`, the
  paragraphs in front of a list, of a comparison and of a table (a short title stays, as
  in `Compared, group by group:`), the advice after a cut list and under the list of the
  frequent functions, and the advice on a large trace. Everything that says something
  about the trace at hand stays, and a test holds that the brief form of a tree is its
  full form without the lines that begin as the notes do. Where a tree fills its budget,
  the room goes to the calls. Six typical calls on the yaml-cpp trace took 27,682
  characters with the option and 31,666 without. All three agents of the comparison
  asked for it. The notes are in the output on purpose, because readers misread a form
  without them, so they stay the default, and the skill says to read each form once
  before adding the option.
- **Large traces** (`cslg_trace.py`: `LARGE_TRACE_BYTES`, `bytes_to_read`,
  `large_trace_warning`, `_available_memory`; `READ_COST` in each tool). Every tool loads
  the whole trace. Measured with Python 3.14 on traces of 49, 395 and 1563 MB: the two
  readers need 4.4 times the file's size in memory and the exporter 7.5 times; the crash
  tail takes 22 seconds for 1000 MB, the digest 26 to 42, the exporter 49. Above 200 MB
  each `main()` prints one line on standard error before the read: the size, the time and
  the memory to expect from the tool's own two numbers, and, when the memory is more than
  `MemAvailable` in `/proc/meminfo`, that the system may stop the tool. Before the read,
  because a tool the system stops prints nothing else. `Selection.describe()` puts the
  size into the first lines of the crash tail and the digest as well, for a reader that
  does not see standard error (the MCP server). Both lines say how to get a smaller
  trace. For a directory the time is counted from all its traces and the memory from the
  largest, since they are read one after the other. No tool refuses a trace: the numbers
  are estimates, and a refusal would need a way around it. A crash tail that reads the
  file in one pass and keeps only the open frames is the real remedy and is not built.
- **Perfetto export.** Integer nanoseconds inside; `ts` and `dur` in microseconds with 3
  decimals (Perfetto rounds to integer ns). The lines are walked in the trace's order and
  **every start, end and event of a thread gets a time strictly later than the one before
  it** (`STEP_NS`, one nanosecond): a line starts at its millisecond or 1 ns after the
  previous boundary when that is later; a known duration is kept, or extended to 1 ns past
  the last child's end when the rounded start times conflict with the nesting
  (`args.duration_in_trace`, `args.ts_in_trace` keep the trace's values); a frame without a
  duration (unwound, saturated, no `LOG_ELAPSED`, or pending with later lines after it) is a
  B/E pair ending at the first later line outside its subtree or at the thread's last
  timestamp, 1 ns after everything inside it at the earliest. **The frames still pending
  when a thread's trace ends get a B and no E** (`_open_at_end`: the callers of the run's
  last line, from the outermost one down, for as long as each is `[  pending ]`; the walk
  stops at the first caller that is not pending, because an open slice inside a slice that
  ended would be drawn running out of it). Perfetto keeps a B without E as a slice with
  duration -1 (`FlushPendingSlices` in `slice_tracker.cc` leaves it open on purpose) and its
  UI draws it fading out to the right, labelled "[Incomplete]", up to the edge of the
  canvas: exactly what a pending frame is. Tomasz chose this form on 29 November 2026
  after opening both in ui.perfetto.dev v59.1: with an E at the thread's last timestamp
  (the original task's wording) the pending frames looked like calls that returned and
  the innermost one was a single pixel wide. It leaves the Trace Event Format's sentence
  "the B event must come before the corresponding E event" for those frames, knowingly.
  The strict order is load-bearing, not cosmetic: viewers do not keep file order for equal
  timestamps.
  Perfetto's sorter (`trace_sorter.h`, `SlowOperatorLess`, used as soon as a JSON trace
  holds an X event) orders equal timestamps as E first, then X by descending duration, then
  B and instants in file order. The first version of the exporter let a pending parent (B)
  and its completed first child (X) start in the same nanosecond; ui.perfetto.dev v59.1
  then opened the child first, drew `main` and `run_batch` as short slices inside
  `find_record` and reported "Data losses: misplaced_end_event 2" (found by Tomasz in the
  browser on 12 November 2026). A zero-length B/E pair would be read as E before its own B,
  and an instant at the same time as the next sibling's X would be drawn inside that
  sibling; with every boundary at a time of its own none of these ties exists. `!!` lines
  are `ph: "i"` instants (thread scope) with `args.type/message/site`; Perfetto turns them
  into zero-duration slices on the thread track, drawn as chevrons. A new output file is
  created with mode 0600, as the library creates the trace itself (the export holds the
  same names, paths and exception messages; the first version wrote it world-readable);
  an existing file keeps its mode.
- **MCP server.** `MCPServer` of the pinned SDK (`mcp==2.3.0`, `requires-python >= 3.10`
  as that version declares), stdio only; tool docstrings are the descriptions; a `TraceError`
  becomes a `ToolError` (an error result with the message, e.g. "no such file" or "not a
  call-stack-logger trace"). Each tool declares its effects (`ToolAnnotations`: `ONLY_READS`,
  and `WRITES_A_FILE` for the exporter, destructive because it replaces an existing file;
  none uses the network); by the protocol's defaults an undeclared tool may delete things and
  use the network. `tracing_setup` returns `runtime_eyes/setup.md`, the one source the skill
  points to as well. `trace_crash_tail` and `trace_digest` take `full_names`,
  and `trace_digest` takes `called_from`, `flat`, `count`, `compare`, `only`, `by_line`,
  `frequent` and `brief`; its `focus` and `called_from` are a text or a list of texts.
- **Skill and setup text.** `setup.md` opens with the whole job as numbered steps
  (reproduce the problem with the user's build, ask, decide how the project gets traced,
  configure, run and note the exit status, read, change code only if a fix was asked for,
  remove), has a section on a missing or empty trace (each cause checked on a
  real build: a missing output directory, a program that is not the traced one, a stripped
  binary, an older run, untraced targets), and names both FetchContent variables for copies
  on disk. Its section **"When the trace is too large"** says what reading a trace costs,
  sends the reader to the digest's `--frequent` list, and gives GCC's two options that
  leave code out of the tracing without an edit, passed through `CMAKE_CXX_FLAGS`:
  `-finstrument-functions-exclude-function-list=<parts of names>` and
  `-finstrument-functions-exclude-file-list=<parts of paths>`. Checked on yaml-cpp with
  GCC 16.2.1 on 9 December 2026: the four parts `Stream::ReadAheadTo`,
  `StreamCharSource`, `Stream::CharAt` and `CharBitSet` cut the trace of the json case
  from 26,067 lines to 11,765 and the traced run from 0.21 to 0.11 seconds; a part matches
  a function's name with its class and template arguments and not its parameter list
  (`int YAML::Byte<13>::Match<YAML::StreamCharSource>(...)` went,
  `YAML::Empty::Match(YAML::StreamCharSource const&)` stayed); the file form takes a
  header (`stream.h`: 21,187 lines left, the inline `Stream::ReadAheadTo` gone) and works
  next to a second flag in one quoted value; both add to the library's own exclusions; the
  calls of a function that is left out stand under its caller with a call site inside the
  missing function; Clang stops at either option with `unknown argument`. Nothing about
  which functions are noise is written into the texts: the list is counted in the trace at
  hand. **Two ways to trace a project.** The first changes no file of the project: a
  file outside it, `trace-inject.cmake`, holds the FetchContent lines and
  `link_libraries($<BUILD_INTERFACE:callstacklogger::instrumented>)`, and the configure
  line names it in `CMAKE_PROJECT_<name>_INCLUDE`. CMake reads the file as the last step of
  the top `project()` call, so `link_libraries` applies to every target the project
  creates after it, while the library's own targets, created inside the file before that
  line, stay as they are. It is the first way because the block of the earlier text failed
  on the first real project it met (yaml-cpp, 2 December 2026): the program's code lay in
  a library target, so the trace had two call lines, and linking that target stopped the
  configure step with `install(EXPORT ...) includes target ... which requires target
  "callstacklogger_instrumented" that is not in any export set`. Run as written on yaml-cpp
  and on ninja. The second way is the block in the project's top `CMakeLists.txt`, for a
  project too large to trace whole. Three things in it are load-bearing:
  `$<BUILD_INTERFACE:...>` around the target (the export error above);
  `cmake_policy(SET CMP0079 NEW)`, without which a project whose CMake minimum is below
  3.13 stops with `Attempt to add link library ... which is not built in this directory`
  as soon as the block links a target created in a subdirectory; and its place after the
  last `add_subdirectory()`, where every target exists. A target's name is what
  `add_executable()` got, which need not be the file's name (yaml-cpp's target
  `yaml-cpp-parse` builds `parse`). A project in C alone fails at the link step either way
  with undefined C++ names, since nothing links the C++ runtime;
  `-DCMAKE_C_STANDARD_LIBRARIES=-lstdc++` on the configure line is the remedy the text
  gives. **Asserts.** A traced `Debug` build has the asserts on that the user's release
  build has off, and the traced run of the yaml-cpp trial stopped at one the user's run
  never reached. The text says that such an assert is often the first place where the
  program notices the problem, and how to follow the user's flow past it: a
  `RelWithDebInfo` build (CMake's flags for it define `NDEBUG`), or `Debug` with
  `-DCMAKE_CXX_FLAGS=-DNDEBUG`. **Size.** The cost figures in the text are the README's (2
  to 8 microseconds and about 100 to 350 bytes per traced call), with the growth the trial
  measured: 643 bytes of input gave a trace of 49 MB, 18 KB gave 1.5 GB and 30 seconds
  where the untraced run took 3 milliseconds. The numbered steps end with one list of what
  the answer to the user must hold; the two texts ask for these points in ten different
  sentences, which the agent of the third trial had to collect. The skill explains the
  marks inside the duration brackets (`[!199.642ms]`, `[! unwound ]`, `[~ unwound ]`),
  each kind of the
  digest's `… (+N ...)` lines and its last line, and has a section with three ways to find
  the place in a trace (one item of many fails; which branch was taken; a value is wrong,
  which a trace cannot show). A check with `nm -D` for the hook symbol was considered and dropped: a program
  that links only `callstacklogger::callstacklogger` exports the hooks and traces nothing,
  and an executable whose traced code lies in the project's own shared library traces
  without exporting them. The skill's header pre-approves the two readers
  (`allowed-tools`), and only those: they open one file for reading and print text, the
  exporter writes a file wherever `-o` points. Tried in Claude Code 2.1.332 without any
  permission flag on 30 November 2026: a reader ran; the exporter, a reader chained with
  `&&` to another command, a reader with `$(...)` in its arguments and a reader with its
  output redirected into a file were each refused. **Without the plugin form the
  permission does not apply** (tried on 8 December 2026 with Claude Code 2.1.335, in
  sessions started with `--permission-mode manual --permission-prompts none`, where a
  command that needs a question is refused and listed under `permission_denials`). In a
  skill that Claude Code finds in a `.claude/skills/<name>/` folder, the plugin's folder
  variable is replaced neither in the text nor in `allowed-tools`, so the rule matches no
  command, and a reader is asked for like every other command; the skill says so. The
  variable for the skill's own folder, `${CLAUDE_SKILL_DIR}`, is replaced in both kinds of
  skill, and a rule written with it and two `..` steps let a command with the same
  spelling run. The same file named without the `..` steps was refused: a rule matches by
  text. The skill keeps the plugin's variable all the same. Its commands stay short, and
  a model that tidies such a path would lose the permission without a sign of why. The
  README had advised copying `tools/` to `~/.claude/skills/runtime-eyes/` for use without
  a marketplace. Copied that way into a project's `.claude/skills/`, the folder is not
  found as a skill, since `SKILL.md` lies two folders too deep in it. The README now names
  `claude --plugin-dir <checkout>/tools`, which loads the plugin for one session with
  the permission at work. The folder `~/.claude/skills/` itself was not tried, so as not
  to change the user's configuration for a test. Run as plain scripts, the three scripts
  set `sys.dont_write_bytecode` before they import their sibling modules, so that "the
  readers write nothing" holds for Python's `__pycache__` folder too (an agent told to
  leave a checkout untouched had prefixed `PYTHONDONTWRITEBYTECODE=1`, and a command with
  such a prefix no longer matches the pre-approved one). `test_skill.py` keeps the text and the
  tools together: the pre-approved commands appear verbatim in the body, the readers and
  what they import contain no call that writes or starts anything, the options in the
  skill's synopsis are the options of each script's `--help`, and the sections the texts
  name exist.
- **The trials of the whole job.** Twice a subagent that had only `SKILL.md` and `setup.md`
  traced a small CMake project it had never seen, without a debugger, and removed everything
  again: on 12 November 2026 (`billing`, an uncaught `std::out_of_range`; its findings led
  to the `Debug` recommendation, the 0600 export and the removal instructions) and on
  30 November 2026 (`restock`, a null pointer for the sixth of eight shipments, two earlier
  ones skipped by the loop). In the second one no step failed, and the count line did what
  it was made for: the crash tail said `call 4 from this line`, the skill's sentence made
  the agent read the loop, and it named the sixth shipment where the bare number would have
  pointed at the fourth, which the loop skips. Its findings changed the texts once more:
  reproduce the problem with the user's own build first; a yes already in the request
  counts; the privacy notice goes with the question; one CMake block instead of three, with
  its placeholders named; where the scripts' folder is; that a frame without a count was a
  first call; that return values are not recorded; where a run ended when the lines under
  the innermost active frame are finished calls; what `×N` folds; that constructors and
  destructors of the program's own types appear. It also found the wrong sentence about
  the missing terminate line (above) and the byte-code cache. Not taken over, as they are
  new features: folding repeated lines in the crash tail's last-lines block, and tracing
  through a wrapper project that calls `add_subdirectory()` on the user's project, which
  the agent tried on its own and which worked without editing a file of the project.
  A third trial followed the rewritten texts on 8 December 2026 (`ledger`: a handler table
  that maps "refund" to the fee handler, so the program prints a wrong balance and exits
  with 0; its code in a library target, a program whose file is named differently from its
  target, an export set, a user build of type `Release`). The way without an edit worked
  at the first try, four commands from the text: write the file, configure, build, run.
  The traced `Debug` build stopped at an assert the user's build does not have, and the
  crash tail's chain with `call 4 from this line` already named the cause. In a
  `RelWithDebInfo` build the agent then followed the user's own flow: `--focus
  Ledger::subtract --flat` listed four calls for an input with three subtractions, the
  surplus one `in apply_fee, under apply_entry (call 4 from core/entries.cpp:89)`, and
  `--focus apply_refund` matched nothing. No sentence of the texts proved false. What the
  texts did not say went in: what `0 matching calls` means and the flat list's three
  places for a count (both in the tool's output), a step for a wrong value and the reading
  of a `×N` fold over two different input items in the skill's three ways, `git status`
  before anything is added, which entries of the user's `CMakeCache.txt` to take over (not
  the build type), the run line for a build directory outside the project, CMake's warning
  for a misspelled project name (`Manually-specified variables were not used by the
  project`, with exit status 0), the target's name for `--target`, a trace file of its own
  for a second run, the reason for not running the program through a pipe, one list of
  what the answer must hold, and that `--depth N` counts the levels below the root line.
  Not taken over: the line `CPP_STD_INCLUDES is [...]` as the sign of a good configure (a
  configure with Clang does not print it), and a sentence about the skill's permission
  when the plugin's folder was not filled in, which nobody had tested then (it was
  tested the same evening, see the entry on the skill above).
  A fourth, shorter trial tried the digest's call notes, `--count` and `--only` the
  same evening: a fresh agent with the skill's text alone and the finished trace of the
  yaml-cpp case in which a list's fourth item is rejected. It answered the question with
  the new options (`3, 3, 3, 0` for `Scanner::ScanValue` under the loop's own call, then
  `--only 4` and `--only 3` side by side), in about eight reader runs on the direct path
  and 61 with its probes. Its 24 findings changed the following. The comparison in front
  of a counted list names the calls' numbers in the list (the outlier's line had been in
  the part a default budget cuts), and says so when nothing can be compared (its first
  try counted under a function of which each caller made one call). The crash tail shows
  the last throw next to the last event of a run that returned. A line for hidden
  siblings reads `(+32 siblings, 565 calls)` where `(+565 sibling calls)` read like 565
  siblings, and the last line `below depth 5 (up to 30 levels deeper)`. The flat list's
  first line says that a line has at most two notes on callers. The skill sends a reader
  with a finished trace past the question whether the project is traced, tells it to
  leave a trace the user made, and says what to do when the directory of the call sites
  is not on the machine, that the budget wins over `--depth`, and that a destructor run
  by an exception carries the line where its scope ends. Ideas it left, not built: a
  focus by call site, a comparison of two calls, one table of all functions whose counts
  differ between the passes of a loop, a part of a flat list, the first call named in a
  flat list when later ones are, and the last calls of a frame that threw in the crash
  tail.
  **A comparison with a debugger, 9 December 2026**, which was the fifth trial at once,
  after the digest got `--called-from`, `--compare` and `--frequent`. Three bugs in
  yaml-cpp: the two planted ones of 2 December, and a real one, the code one commit before
  the fix "Preserve trailing newlines in quoted scalars" (#1512), taken because it was the
  most recent fix to the parsing code and not for what a trace can show of it. Each went
  to an agent with gdb and no tracing, to an agent with the two texts and no debugger,
  and to a Claude Code session with the plugin and a finished trace. All nine named the
  cause. From its own start to the moment it was sure of it, the agent with gdb needed
  246, 262 and 171 seconds (anchors, json, the real bug) and the agent with the texts 220,
  310 and 281; the three sessions took 84, 172 and 225 seconds from start to answer. The
  whole runs, reports included, took 464, 542 and 416 seconds with gdb and 770, 919 and 897
  with the texts, which include a list of findings; on 2 December they had taken 668 and
  648 against 1370 and 1348. None of the three hit a failed configure or build, where
  both did on 2 December, and the first traced run came 86 seconds after the start.
  `--compare` gave the json case its lead (`ScanValue(): 3, 3, 3, 0` with `DoubleQuoteEnd`
  and `SingleQuoteEnd` beside it), and `--called-from` was the most used option of the
  real bug's run, as a count of how often a source line ran. The real bug is the trace's
  weak spot: an assignment and a string operation, neither of which makes a traced call;
  the trace led to the function and cleared the printing side, the source held the
  defect. So on a small project with a bug that shows on the spot, tracing is now about
  as quick as a debugger where the bug shows in the flow of calls, and slower where it is
  one wrong value. Limits: one run per arm, all nine at the same time on one machine, a
  project the model knows, texts shaped on two of the three cases, and agents that carry
  this guide. The findings changed the following. `--count` names the functions its word
  matches when there are several (two agents got counts of two functions added up).
  The header of `--only` says how deep the call lies and which `--depth` shows what it
  did inside. `0 ×5` is explained where it is printed, and a name of more than 140
  characters is cut in the middle in a comparison's row. `--count` refuses to be given
  twice, where argparse dropped the first without a word; so did `--focus` and
  `--called-from`, until they took several texts.
  The crash tail says in words that a run that returned holds no exception event. In the
  skill the digest's options are a list, one item each, where all three agents had found
  one paragraph of about 45 lines hard to consult, and section 5 says how a count of calls from
  one line measures a value and that code calling only the standard library leaves no
  line. The setup text writes `git --no-optional-locks status`, since a plain `git status`
  rewrote `.git/index` in all three projects, and `--parallel $(nproc)`, since without a
  number `make` gets `-j` and no limit (both checked); it says that the cache holds
  defaults too, where a smaller input goes and when none is needed, that the inject file
  stays as it is with a checkout on disk, that the library needs a C compiler, what a
  `ccache` wrapper means for the user's compiler cache, and when the run that stops at an
  assert is enough. Three more things the agents asked for were built right after,
  once each had been tried on a second project: a switch that leaves the
  explanations out (all three agents; two of them counted about 10,000 and over 15,000
  characters of repeated text in their runs), several names in one list, and the calls
  of one call counted by source line. They are `--brief`, the focus with several texts
  and `--by-line` above. Asked for and not built: a comparison of two calls, a tree that
  starts at the chosen call, and a shorter flat list.
  **A trial of the three on a second project, 9 December 2026**: two Claude Code sessions
  with the plugin and a finished trace, started as in the comparison. The first repeated
  the real yaml-cpp bug with the morning's prompt and trace: 160 seconds and 23 turns,
  where the morning's session had taken 225 and 30. It asked for two `--by-line` tables
  and one list of four names and put `--brief` on three calls; the prompt names none of
  them. One run each, so that is a sign and no measurement. The second was a project the
  tools had never been shaped on: a small service on spdlog at the commit before the fix
  of its issue 2261, where a rotating log goes on rotating while the disk is full, until
  every older file is an empty one. The full disk is real, a memory file system of 64 KiB
  in a user namespace, which needs no root. The session named the cause after 309
  seconds: the rotation is driven by a counter in memory, and nothing asks what reached
  the disk. It did that without the source, which a symbolic link in the set-up kept it
  from reading (a flaw of the trial): the line numbers in the tables of `--by-line` let
  it match the calls to the spdlog code it remembered. It made 18 digest calls, 7 of
  them with `--by-line`, 15 with `--brief` and 4 with several names, up to six, and used
  the line on names without a match to show that no error path had run. Its eight
  findings changed the following. A table's first four functions are no longer the only
  ones: more get a table while the budget has room, and the ones without are named.
  `--compare` without a group points to `--by-line`. The crash tail says when the trace
  itself shows that the build records exceptions (a frame with a mark), so that "no
  exception event" is not left open. The skill says to put a name with `<`, `(` or a
  space in quotes (two unquoted commands were refused), that the bracket after a name
  ends it (`"take("` leaves `take_all` out), and that the result of a system call takes
  `strace`. Before the trial already: the names without a match share one line, and a
  row of a table with many calls names the few calls that differ. Asked for and not
  built: a list of every function a word matches (the header stops at eight), and a
  line in the trace on how it was built, which is a change to the library. One finding
  is about the library itself and was reported apart from this branch: 200 frames of an
  always-inline constructor of fmt carried the longjmp mark `~_` in a run without a
  jump.
- **Tests** (`tests/tools/`, `python3 -m unittest discover -s tests/tools`, no install
  needed: `support.py` puts `tools/` on `sys.path`): the README's examples as hand-written
  inputs, the committed sample traces, budget and protected-line checks for every sample at
  several budgets, the exporter's output nested by `perfetto_model.py` and compared with the
  trace (a model of Perfetto's event order and slice stack written from its source; one test
  pins it to what the real viewer showed for the first exporter, and the tree must come out
  the same under Perfetto's order, file order and reversed file order, also for 150 seeded
  random traces), the server's tool
  list and texts in-process and over a real stdio subprocess (skipped without `mcp`), the
  plain scripts and the `runtime-eyes` command as subprocesses, and 100,000-line synthetic
  traces within `support.SPEED_LIMIT_SECONDS`, 8 s of the test process's CPU time; the
  short names against real demangler output, the call counts against
  a count made from the samples' lines, and the focus order by walking the budget down in
  small steps (the stages must come in order, a path never stays without its match, shown
  and hidden matches add up); the focus header's function list against counts made from
  the samples' lines, the flat list's order, counts and cut under a small budget, the
  matches listed without paths when none fits, and the crash tail's answer for a normal
  end with exception events and for a run with a handful of calls; the line for an output
  over the budget on every sample (present exactly when the output is longer, the output
  otherwise unchanged), the tree's call notes against a count made from the trace's lines
  and against the crash tail's notes for the same frames, the count column and the block
  of differing counts on a trace of five items of which one stores nothing, and `--only`
  for every number of a list, for a call inside a fold and for numbers out of range; the
  focus by call site in its forms (a line, a number alone, a file, the trace's own path,
  together with a name) and with `--flat`, `--count` and `--only`; the comparison's rows
  and their order on a loop of four passes whose last takes another branch and throws,
  its numbers for a long group and its cap of twelve rows; the list of the most frequent
  functions against counts made by hand; and the large-trace lines with the file sizes
  and the free memory replaced (`LargeTraceTest`), including what each tool's `main()`
  prints on standard error; the functions a counting word matches, the depth in the
  header of `--only`, the note on `0 ×5`, the cut of a long name and `--count` given
  twice; a focus of several names and of several call sites, with the texts that match
  nothing named; the tables of `--by-line` for one call and for several, their marks,
  an order that is cut, and the folding of an order, which has to unfold to the calls
  that were made for 200 made-up orders (`unfold_order`), the calls a row names among
  many, and the tables that a budget leaves out; and `--brief` on every sample (the full
  output without its notes, line for line) and on each form; the crash tail's sentence
  for a run without an exception event whose trace has a marked frame; lines deeper than
  the 256 levels the library draws (the `deep_recursion` sample, hand-written chains of 300
  and 3,000 levels) in the reader, the digest's lines and summary lines, the crash tail
  and the exporter. The
  speed bound is loose on purpose. The calls take 0.4 to
  1.1 s on the reference host and up to 1.6 s on Python 3.10, the CI job's version; a busy
  machine doubles their CPU time, and a slow CI machine must pass. A reader with a quadratic
  step (a scan of all earlier lines for every line it parses) takes 22 s and more and still
  fails. The bound was 2 s of wall time at first: a busy machine failed it, and Python 3.10
  left it little room. Thread ids and timestamps are read from the sample files, and no test
  depends on a duration of a sample any more (one expected `caught_exception`'s `22.488us`),
  so `tests/tools/samples/make_traces.sh` can regenerate the traces. The samples are compiled
  with `-ffile-prefix-map=<checkout>=/call-stack-logger`, so their call sites read the same
  on every machine. The `billing` sample (signatures full of standard-library types, an
  uncaught `std::out_of_range` thrown inside libstdc++, call sites in standard headers) was
  added later and its trace generated alone, so the other traces kept their bytes; so was
  `deep_recursion` (300 levels, an exception thrown at the bottom and caught in `main`, lines
  257 to 301 with their depth as a number; stored compressed like the hot loop's). CI job
  `trace-tools` installs the package on Python 3.10 and runs the suite.
- **Packaging.** `claude plugin validate --strict ./tools` and `claude plugin validate .`
  pass; `.claude-plugin/icon.png` satisfies the directory profile. The wheel
  (`python -m build` in `tools/`) holds the package and `setup.md` only; `uvx --from
  dist/<wheel> runtime-eyes mcp` starts the server. The registry's GitHub authentication
  grants `io.github.<login>/*` with the login's exact casing, matched as a case-sensitive
  prefix, hence `io.github.TomaszAugustyn/runtime-eyes`; the `mcp-name:` line in
  `tools/README.md` must match it.

## Use Cases (from the article)

The tool is designed for scenarios where traditional debugging is impractical:
- Problem reproducible only on customer/remote infrastructure
- Lacking necessary test setup to reproduce locally
- Bug lies in third-party library code without source access
- Need to understand flow of execution in large, unfamiliar codebases
- Step-through debugging too slow or not available

## Git History Summary

The project evolved through these milestones (earliest first):
1. Initial commit with basic class/function name printing
2. Added standard library exclusion from instrumentation
3. Added filename and line number resolution via BFD
4. Added unwinder for correct caller location resolution
5. Added NO_INSTRUMENT macro, formatting, timestamps
6. Added optional LOG_ADDR and LOG_NOT_DEMANGLED flags
7. Migrated to CMake build system (legacy Makefiles kept for a while, since removed —
   they predated split compilation, LOG_ELAPSED, and the zstd link probe)
8. Added documentation, article link, licensing, contribution guidelines
9. Replaced the unwinder with the hook's return address (`caller - 1`) for caller
   location — same output, one stack walk less per traced call
10. Internal-linkage callees (static, anonymous-namespace, lambdas) are named via BFD by
    default; the `LOG_NOT_DEMANGLED` option (which only gated that) was retired
11. Hardening from the 2026 audit: the hooks and the thread-exit teardown run with
    cancellation blocked (the compiler emits the hook call as non-throwing, so any unwind
    leaving a hook terminates); `dladdr()` moved outside `s_bfd_mutex` (lock order against
    `dlopen()` running an instrumented plugin's initializer); the per-thread frame stack
    grows on demand; object files are located through `/proc/self/maps`; a relative
    `CSLG_OUTPUT_FILE` is anchored to the startup directory; the Clang std filter handles
    ref-qualified members; the warm hook path is allocation-free; test targets carry a
    `cslg_` prefix and the `LOG_*` macros are private to the library
12. Exceptions in the trace tree (`LOG_EXCEPTIONS`: throw/rethrow/catch/terminate lines,
    in-place marks on the frames they left) and the level-keyed frame reconciliation,
    which started inside the option and then moved to every build once its cost was
    measured, retiring the Clang-exception and longjmp drifts as documented limitations
13. v1.0: symbol resolution moved from libbfd (GPL) to libbacktrace (BSD), vendored at a
    pinned commit and registered per object through `src/backtraceExtension.c`; no binutils
    dependency; programs export only the hooks and the interposers instead of `-rdynamic`;
    `callstacklogger::instrumented` is inert under `DISABLE_INSTRUMENTATION`; Clang's
    `-gdwarf-4` request gone; `THIRD_PARTY.md`, `CHANGELOG.md`, the `bench/` benchmark and
    the fixtures for separate, compressed, deleted and truncated debug information
14. Fixes found by tracing yaml-cpp at RelWithDebInfo (December 2026). The inline chain
    at an enter hook's call is searched for the entering function at two addresses, under
    the name the debug information has for it, instead of being trusted to start there:
    GCC attributes the call to the host in some layouts, which reclaimed live records.
    `dwarf.c` is compiled from a copy that leaves a complete path in a DWARF 5 line table
    alone: Clang call sites read `<build directory>//<path>` when source and build
    directories shared only the root.
    Records of frames that are not logged keep a name, and all record names come from the
    debug information: under Clang an inlined std function is an inline host, and the
    search for it stopped at a user function of the same name further down.
    An exit hook without a record pops nothing, after looking for its frame by the callee
    alone, since GCC splits functions so that the two hooks pass different callers.
    `elf.c` is compiled from a copy whose zlib inflater reads the last bytes of a stream
    one at a time: a valid stream that ended three bytes past a four-byte boundary could
    be rejected, which made a test depend on the name of the build directory.
    A record with the entering function's base name and another callee is kept when the
    function was found in a chain by that name alone and the record may be the inlined
    copy the chain entry was: with GCC's bare names a running host of the same name was
    taken for the entering function.
15. Fixes found by tracing spdlog and yaml-cpp in Debug builds (December 2026).
    `dwarf.c` is compiled from a copy that prepares the list of all units' address
    ranges with a function of the project's own: where source files share a template or
    an inline function the ranges lie inside each other, and libbacktrace found no unit
    for an address in three such layouts, so 8 to 11 % of a Debug trace's call sites
    read `function:???`.
    A frame's parent is taken from a call site's function only when the debug
    information names it: the symbol table's name is the physical function's, and
    acting on it reclaimed the record of an inlined function that was making a call.
    A frame that enters through the hook call a record of its level came through
    proves that record dead, and what lies above it, where the hook call is known to be
    the entering function's own: the tries of a retry loop are siblings also where a
    function inlined into the retried one left with it (with Clang: a loop that catches
    what its body throws), for a function that is not inlined in a program without
    debug information, and through an overload that calls another.
    An independent review of the three changes found two cases in which their first
    versions were worse than the code before (ranges that discarded sections leave in
    the debug information of a position-independent file, hooks called by hand from one
    place); both were corrected before the changes went in, and each has a test.
16. Weaknesses that the same review, and a second one of the fixes for them, met in old
    and new code alike, each with a fix of its own (December 2026). The tree is drawn for 256 levels and a deeper line
    carries its depth as a number: a line deeper than about 660 levels had ended
    inside its indentation, and
    with `LOG_EXCEPTIONS` the mark of such a frame was patched into another line or
    behind the end of the file. A mark is patched only where the line has its glyph.
    `dwarf.c`'s readers drop the address ranges and the line rows that sections the
    linker discarded left behind: in a position-independent executable linked with
    `--gc-sections`, a long discarded function's rows lay between those of a function
    of the same unit that runs, whose calls then named lines of the discarded one.
    They also drop a range that covers no address: GCC describes an inlined function
    that it optimized away with an empty range, and such an entry hid the inlined
    function around it, so that a call made there was drawn beside its caller.
    And they follow a second reference to a function's name: with GCC's `-flto` the
    constructor of a type with internal linkage had none, and the tracer knew no
    parent for the calls it makes.
    The function that caught an exception is taken from the debug information only,
    like a frame's parent: in a program built with `-gsplit-dwarf` the symbol table's
    function was taken for it, and a catcher inlined into its caller was reclaimed at
    its own catch.
    The frame rules compare functions, not base names: a function inlined into
    another one of its base name (`parse()` forwarding to `detail::parse()`) and left
    by an exception or a jump had its dead record taken for the outer function's.
    Two functions whose signatures differ are two functions now, and so are a function
    with a signature and one without. A second independent review found three places
    where the comparison by base name had kept a running frame alive by accident, and
    a third review a fourth; the corrections for empty ranges, for the names of
    `-flto` builds and for the catch, named above, are three of them.
17. A program built with GCC's link-time optimization is traced with every linker
    (December 2026): `callstacklogger::instrumented` asks the linker for the two hooks
    by name. An object compiled with `-flto` does not list them, and GNU ld 2.42 and
    gold bound the calls to glibc's own empty hooks, so the program ran untraced
    without a message.
18. A finding of an attempt to tell two functions of one bare name apart, which was
    given up (December 2026): a function's name is demangled only when it is a mangled
    name. A C function named `f` had been printed "float".
19. The hooks read their frame address in a function of their own that has no locals
    and is never inlined (December 2026). GCC 15, building for x86-64-v3 as it does by
    default on GitHub's Ubuntu 26.04 runners, realigned the stack of the LOG_ELAPSED
    enter hook through a register once `format_into()` was inlined into it, and the
    hook's frame address then moved by 16 bytes with the stack's alignment: the levels
    of the reconciliation came out wrong, and CI's RelWithDebInfo job failed. v1.0 had
    the same defect when GCC 15 built it at -O3 for processors with AVX2.
20. The cached frame level is looked up inside the hooks (December 2026):
    `frame_level()` answers from its front cache inline, and `frame_level_slow()` does
    the rest out of line. Per traced call 33 to 70 fewer instructions with the library
    at RelWithDebInfo and 9 to 16 fewer at -O0, more than the split of item 19 had
    added at RelWithDebInfo.

21. v1.1: the trace tools (`tools/`, MIT): three Python readers, the Claude Code skill and
    plugin marketplace, the MCP server and PyPI package `runtime-eyes`, sample programs with
    traces and a test suite with its CI job; the README's new first screen and trace growth
    figure; before the first publication the readers got the short form of names and call
    sites, the call count in the crash tail and a focus that hides its matches last; after
    the trial on a real project (yaml-cpp, December 2026) the setup text traces a project
    without editing it, the digest names what a focus matched and lists the matches with
    `--flat`, and the crash tail reports the exception events of a run that returned; then
    the digest's tree got the call count on its lines, a line for an output over the budget,
    a count of one function's calls inside each listed call (`--count`) and a way to open
    one matching call alone (`--only`), and a test showed that the skill's permission holds
    only in the plugin form; then a focus by call site (`--called-from`), a comparison of
    every function inside the calls a loop made (`--compare`), the list of a run's most
    frequent functions (`--frequent`) with a setup section on leaving such functions out
    of the tracing, and a line on what reading a large trace costs; then a focus that
    takes several names, a table of what a call called itself by source line with the
    order of its calls (`--by-line`), and a switch that leaves the explanations out of
    the output (`--brief`); then the readers took the depth of a line deeper than 256
    levels from the number the library writes in front of its glyph