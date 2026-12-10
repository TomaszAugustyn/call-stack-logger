# Third-party components

This file lists every component outside Call Stack Logger's own code that ends
up in a program built with `callstacklogger::instrumented`, with its license,
how it is linked and what the license asks of someone who distributes the
program. It is the file the commercial license's third-party clause refers to.
The classification follows the licenses' own texts and the usual industry
reading of them; it is not legal advice, and a lawyer should confirm it before
the first commercial sale.

## Components

Since v1.0, addresses are resolved with libbacktrace, which is licensed under
a 3-clause BSD license. It is compiled from source into the library, and the
only other components a program needs are the C and C++ runtime libraries of
the system, which carry permissive terms, weak-copyleft terms that dynamic
linking satisfies, or the GCC Runtime Library Exception. A closed-source
product can therefore ship an instrumented diagnostic build under the
commercial license, with the notices listed below and nothing else. Building
the library needs no binutils, zlib or zstd development package.

| Component | Used for | License | How it is linked | Notice obligation |
| --- | --- | --- | --- | --- |
| Call Stack Logger | the tracer itself | AGPL-3.0 or a commercial license | static library `libcallstacklogger.a` | AGPL: source of the whole program; commercial: per the agreement |
| libbacktrace (written by Ian Lance Taylor, copyright Free Software Foundation, Inc.; commit `0b9b49cf4a2c9229fc052d6716e1528b2f23e91a` of 3 September 2026) | reading the symbol tables and the DWARF debug information of the loaded object files: function names, file and line, inline chains, separate debug files, zlib/zstd-compressed debug sections | BSD-3-Clause (**permissive**) | compiled from source into `libcallstacklogger.a`, symbols hidden and renamed (`cslg_vendored_backtrace_*`); only the C sources, the headers and `LICENSE` of the repository are used — its GPL-licensed autotools helper files (`configure`, `config.guess`, `ltmain.sh`, ...) are not | keep the copyright notice, the license conditions and the disclaimer in the documentation or other materials that come with a binary distribution (the text is at the end of this file and in `third_party/libbacktrace/LICENSE`); do not use the author's name to endorse a product |
| glibc: `libc.so.6`, `libm.so.6`, the dynamic loader (`libdl` and `libpthread` are part of `libc` since glibc 2.34) | C library, `dladdr1`, threads | LGPL-2.1-or-later with smaller parts under BSD and other permissive terms (**weak copyleft**, and a system library) | dynamic (`NEEDED`) | none in practice: the LGPL's requirement that the user can relink against a modified library is met by dynamic linking; nothing of glibc is copied into the program |
| libstdc++ (`libstdc++.so.6`) | C++ standard library, `__cxa_demangle`, the exception runtime | GPL-3.0-or-later **with the GCC Runtime Library Exception, version 3.1** | dynamic (`NEEDED`) | none: the exception grants permission to distribute programs compiled with GCC or Clang that use the runtime library without GPL obligations on the program. A reader who sees "GPL" next to libstdc++ need not worry — this is the same situation as for every C++ program on Linux |
| libgcc (`libgcc_s.so.1`) | the compiler's runtime support, stack unwinding | GPL-3.0-or-later **with the GCC Runtime Library Exception, version 3.1** | dynamic (`NEEDED`) | none, as for libstdc++ |
| Google Test 1.14.0 | the test suite (`BUILD_TESTS=ON`, top-level builds only) | BSD-3-Clause (**permissive**) | downloaded at configure time, linked into the test executables only; not part of the library or of any user program | none for shipped programs; the notice applies only to a distribution of the test executables |

Headers included by the library's own translation units from outside the C++
standard library and glibc: `backtrace.h` of libbacktrace (private; the public
header `include/callStack.h` includes no third-party header).

libbacktrace's files are compiled as the pinned commit has them, with two
exceptions. Each is compiled from a corrected copy that configure writes into
the build tree:

- `dwarf.c`: `read_lnct()`, the reader of DWARF 5 line tables, put a file's
  directory in front of its path even when the path was already complete, which
  turned the call sites of sources compiled by Clang into
  `<build directory>//<complete source path>` whenever the build directory and
  the source shared no directory but the root. The copy leaves a complete path
  alone, as the same file's reader for DWARF 2 to 4 does.
- `dwarf.c` again: `resolve_unit_addrs_overlap()` prepares the list of all
  compilation units' address ranges for the search that finds an address's
  unit. Ranges of different units lie inside each other wherever source files
  share a template or an inline function, and the function missed three such
  layouts (the stretch behind a range that has ranges inside it in turn, a list
  that ends inside such a range, a range that starts where the longer one
  starts). An address there was not found: its call site read `function:???`
  although the debug information had the file and the line, mostly in builds
  without optimization. The copy calls a function of the project's own in its
  place, `cslg_resolve_unit_addrs_overlap()` in
  `third_party/libbacktrace/cslg_unit_addrs_overlap.h`, which goes through the
  list once and is complete for any shape of overlap of ranges of code. Two
  kinds of entry are no ranges of code: one that ends before it starts, which
  is taken out, and one that a section the linker discarded left behind (it
  starts at address 0, 1, -1 or -2 plus the load address), which is never used
  to fill a gap. libbacktrace's two functions stay in the copy, unused.
- `dwarf.c` once more: what a section that the linker discarded leaves in the
  debug information (`--gc-sections`, or the copy of an inline function that
  was not kept). The function's address range and its rows of the line table
  stay in the file, with a fixed value where the section's address was: 0
  (GNU ld, gold, lld), 1 at both ends of an entry of `.debug_ranges` (GNU ld,
  lld), -1 or -2 (lld when it is told to, or in certain versions). libbacktrace
  read them like the description of live code and added the load address. In a
  position-independent file they then lie over the first bytes of the file's
  image, and a long discarded function reached the program's code: a call site
  in a function of the same unit that runs got a line of the discarded
  function, although the debug information was complete. The copy drops such
  ranges and rows where they are read. `add_ranges()`, through which the
  ranges of every unit and every function pass, is renamed, and
  `third_party/libbacktrace/cslg_discarded_sections.h` defines it anew with a
  filter in front of the caller's function. `read_line_program()` notes at each
  `DW_LNE_set_address` whether the sequence starts at one of the four values,
  and adds no row until the sequence ends. Both rest on one fact: no code of a
  linked program or shared library starts at address 0 or 1 of its file.
  The same filter drops a range that covers no address. GCC describes a
  function that it inlined and then optimized away as an inlined function with
  an empty range, and in the sorted list of a function's inlined children such
  an entry hid the inlined function around it from libbacktrace's search: an
  address behind it was reported as lying in the function around both.
- `dwarf.c`, `read_referenced_name()`: a function's name behind two
  references. An entry without a name of its own refers to the entry that has
  it (`DW_AT_abstract_origin`); the function read the name there and did not
  go on when that entry refers further in the same way. GCC writes such chains
  when it optimizes at link time (`-flto`), and the constructor or destructor
  of a type with internal linkage, which has no linkage name on the way, then
  had a file and a line and no function. The copy follows the second
  reference like the first.
- `elf.c`: `elf_fetch_bits()`, which refills the bit buffer of the zlib
  inflater four bytes at a time, gave up when fewer than four bytes of input
  were left. A valid stream can still need them: when it ends three bytes past
  a four-byte boundary of its address and its last codes are short. The debug
  section then stayed empty, and call sites inside a file built with `-gz=zlib`
  lost their file and line, depending on the content of the section and so on
  the name of the build directory. The copy reads the last one to three bytes
  one at a time. A second change in the same reader goes with it: after a
  stored block, `elf_zlib_inflate()` walked on to the next four-byte boundary
  without looking at the end of the input and read up to three bytes past a
  stream that was cut off there. The copy stops that walk at the end of the
  input.

The lines are replaced in `third_party/libbacktrace/CMakeLists.txt`, which
stops with an error if they are not found exactly once. The downloaded files
are not touched, and each copy starts with a note that says it is a changed
copy. The BSD license permits the modification, and its notice obligation is
the one in the table. On 9 December 2026 libbacktrace's own repository had
none of the corrections.

## Licensing history: releases before v1.0 used libbfd

Releases before v1.0 resolved addresses with libbfd, the "Binary File
Descriptor" library of GNU binutils, which is licensed under the GNU GPL,
version 3 or later. On Ubuntu it is a shared library (`libbfd-2.42-system.so`
on 24.04) that every instrumented program listed as `NEEDED`; on Fedora it is a
static archive, and 57 of its object files, 25 of libiberty's and one of
libsframe's were copied into every instrumented program. Either way a shipped
program contained GPL code, so the whole program had to be offered under the
GPL, and a commercial license for Call Stack Logger — which can only cover Call
Stack Logger's own code — could not change that. Using those releases in-house,
in debug builds that are never distributed, never created an obligation;
distribution did.

What a program built with the last of those releases contained, measured with a
sample program built with `callstacklogger::instrumented`, `LOG_ELAPSED=ON` and
`LOG_EXCEPTIONS=ON`, in Release and Debug (the link sets were the same in both),
on 24 October 2026:

- Fedora 44 (GCC 16.2.1, binutils-devel 2.46.1, glibc 2.43):
  `readelf -d` listed `libz.so.1`, `libzstd.so.1`, `libstdc++.so.6`,
  `libm.so.6`, `libgcc_s.so.1`, `libc.so.6`; the link map showed 57 members of
  `libbfd.a`, 25 members of `libiberty.a` and 1 member of `libsframe.a` copied
  into the executable (9.0 MB in total).
- Ubuntu 24.04 (GCC 13.3, binutils-dev 2.42, glibc 2.39): `readelf -d` listed
  `libbfd-2.42-system.so`, `libstdc++.so.6`, `libgcc_s.so.1`, `libc.so.6`;
  `ldd` added, through libbfd, `libz.so.1`, `libzstd.so.1` and
  `libsframe.so.1`.

| Component | Used for | License | How it was linked | Consequence |
| --- | --- | --- | --- | --- |
| libbfd (GNU binutils) | symbol and line resolution | GPL-3.0-or-later (**strong copyleft**) | Ubuntu: dynamic, `libbfd-<version>-system.so` from package `libbinutils`; Fedora: static, `libbfd.a` copied into the program | the distributed program had to be offered under the GPL; blocked closed-source distribution |
| libiberty (part of binutils, inside libbfd) | demangling, hash tables, memory helpers used by libbfd | a mix: of the 25 object files Fedora linked, 7 are GPL-2.0-or-later (`cp-demangle.c`, `filename_cmp.c`, `lrealpath.c`, `make-relative-prefix.c`, `objalloc.c`, `splay-tree.c`, `unlink-if-ordinary.c`), 15 are LGPL-2.0/2.1-or-later and 3 are public domain (`xmemdup.c`, `xstrdup.c`, `xstrerror.c`); the README of libiberty applies the LGPL to files without a notice (`getpwd.c`) | Ubuntu: compiled into `libbfd-<version>-system.so`; Fedora: static, `libiberty.a` | GPL files inside the program, same consequence as libbfd |
| libsframe (binutils) | SFrame stack-trace format, pulled in by libbfd | GPL-3.0-or-later (**strong copyleft**) | Ubuntu: dynamic `libsframe.so.1` via libbfd; Fedora: static `libsframe.a` | same consequence as libbfd |
| zlib (Ubuntu `zlib1g`; Fedora `zlib-ng-compat`) | zlib-compressed debug sections, for libbfd | Zlib license (**permissive**) | Ubuntu: dynamic via libbfd; Fedora: dynamic, `libz.so.1` listed by the program itself | notice only |
| zstd (`libzstd1` / `libzstd`) | zstd-compressed debug sections, for libbfd | BSD-3-Clause or GPL-2.0-only, at the distributor's choice (**permissive** under the BSD option) | Ubuntu: dynamic via libbfd; Fedora: dynamic, `libzstd.so.1` listed by the program itself (and `libzstd-devel` needed to link) | notice only (BSD option) |
| binutils headers `bfd.h`, `ansidecl.h`, `symcat.h`, `diagnostics.h` | included by the library's translation units and, through the public header `callStack.h`, by every consumer translation unit that included it | GPL-3.0-or-later | compile time | the public header required `binutils-dev` on every consumer's machine |
| glibc, libstdc++, libgcc, Google Test | as above | as above | as above | as above |

libbfd was the only strong-copyleft dependency of those releases; libiberty,
libsframe and the two compression libraries came with it.

## Sources of the license statements

- Fedora: `rpm -q --qf '%{LICENSE}' binutils-devel zlib-ng-compat libzstd glibc libstdc++ libgcc` and the files under `/usr/share/licenses/` (`binutils/COPYING3`, `libgcc/COPYING.RUNTIME`, `libzstd/LICENSE`, `glibc/COPYING.LIB`).
- Ubuntu 24.04: `/usr/share/doc/binutils-common/copyright` ("GNU General Public License ... either version 3"), `/usr/share/doc/gcc-14-base/copyright` (section on the GCC Runtime Library Exception), `/usr/share/doc/libc6/copyright`, `/usr/share/doc/zlib1g/copyright`, `/usr/share/doc/libzstd1/copyright`.
- libiberty: the license header of each source file in the binutils-gdb repository (`libiberty/*.c`, checked on 24 October 2026).
- libbacktrace: the `LICENSE` file of the repository at the pinned commit, reproduced below.

## libbacktrace license text

```
Copyright (C) 2012-2016 Free Software Foundation, Inc.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are
met:

    (1) Redistributions of source code must retain the above copyright
    notice, this list of conditions and the following disclaimer.

    (2) Redistributions in binary form must reproduce the above copyright
    notice, this list of conditions and the following disclaimer in
    the documentation and/or other materials provided with the
    distribution.

    (3) The name of the author may not be used to
    endorse or promote products derived from this software without
    specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE AUTHOR ``AS IS'' AND ANY EXPRESS OR
IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED
WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
DISCLAIMED. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY DIRECT,
INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES
(INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR
SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION)
HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT,
STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING
IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
POSSIBILITY OF SUCH DAMAGE.
```
