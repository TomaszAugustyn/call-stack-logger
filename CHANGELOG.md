# Changelog

## Unreleased

### AI coding agents

- Each tool of the MCP server declares what it does to the machine:
  `trace_crash_tail`, `trace_digest` and `tracing_setup` only read,
  `trace_to_perfetto` writes a file and replaces one that exists, and none of
  them uses the network. The server declared nothing before. The protocol's
  default for such a tool is that it may delete things and use the network, and
  a directory of MCP servers had guessed that `tracing_setup` is the tool that
  writes.

## v1.1

Tools that read the trace, a Claude Code skill and an MCP server; a new
first screen of the README. In the library itself there are fixes and one
speed change. The fixes are for call trees that were drawn wrong (in
optimized builds, after a `longjmp` or an exception, in very deep trees, and
when GCC 15 builds the library for processors with AVX2), for call sites
with a wrong path or line or without a file and line, for programs built
with `-flto` that some linkers left untraced, and for C functions printed as
types. A traced call takes a few instructions less.

### Reading a trace

- `tools/` holds three Python scripts (standard library only, Python 3.10 or
  newer) that turn a trace into short answers. `cslg_crash_tail.py` shows what
  was running when the program ended and what ended it: the frames still
  `[  pending ]`, innermost first, with their call sites, the `!! terminate`
  line and the throw before it, the last 30 lines of that thread, one line per
  other thread. `cslg_digest.py` prints a call tree shortened by fixed rules
  to fit a size limit, with identical adjacent calls folded into `×N` lines;
  pending frames, exception events and the frames an exception or a `longjmp`
  left are never hidden. `cslg_to_perfetto.py` converts a run into Chrome
  Trace Event JSON, which https://ui.perfetto.dev opens as a timeline. All
  three read the most recent run of a file, with the worker files of that
  run, and say which files they used.
- The crash tail and the digest print names and call sites in a short form:
  `std::string` for the `basic_string` spelling a trace holds, containers,
  streams and smart pointers without the template arguments that equal their
  defaults, and call sites relative to the project's directory, also when
  some call sites lie in standard headers. A map with its own comparator
  keeps it. On the `billing` sample, whose functions take
  `std::map<std::string, double>`, a trace line is 128 characters on average
  instead of 247, the crash tail prints 5,377 characters instead of 13,932,
  and the digest's 8000 characters hold the whole run instead of two levels
  of it. `--full-names` prints the trace's own text. The directory the call
  sites are relative to stands on a line of its own under the output's first
  line.
- An active frame of the crash tail says which call from its line it was:
  `call 4 from this line` after three earlier calls of a loop. A line of the
  digest's tree and of its flat list says the same, so that the passes of a
  loop can be told apart in all three outputs. When frames were active and no
  exception ended the run, the crash tail says how to read the run's exit
  status (139 for SIGSEGV, 134 for SIGABRT), which the trace does not record.
  A run with a header and no call line, which a stripped binary leaves
  behind, is reported as that.
- For a run that returned normally, the crash tail says how many exception
  events the run holds and shows the last throw, which has the place, and
  the last event; a run without any says that in words. For a run with fewer than five calls, both readers ask
  whether every target that holds the program's code is linked with the
  instrumented target: a program whose code lies in a library target that was
  not linked leaves a trace of `main` and a call or two.
- With `--focus`, the digest hides a matching call last when the output has
  to shrink: first what the matching calls did inside, then the matching
  calls themselves, the ones in the middle of the run first. A summary line
  that stands for matching calls says how many, and so does the last line.
  The header lists the functions the word matched, with the number of calls
  of each, so a word that matches more than was meant shows at once. When no
  matching call fits with the path that leads to it, the first ones are
  listed without their paths. A focus that matches no call says what that
  means: no function with that text in its name ran.
- `--focus FUNCTION --flat` prints the matching calls as a list and no tree:
  one line per call in the order they were made, with its duration, its call
  site, the function it was made in and, where that was not the first call
  from its line, which call it was. It tells which pass of a loop a call
  belongs to. The folded tree does not show that.
- `--count OTHER`, with `--flat`, adds to each listed call how many calls of
  the function OTHER were made inside it. In front of the list, the calls
  that one call of their caller made from one line are compared. A group
  whose counts differ is named with them, as in `3, 3, 3, 0`, and with the
  numbers its calls have in the list. That shows the one item of a loop that
  did something the others did not. When OTHER matches several functions,
  the output names them.
- `--focus FUNCTION --only N` opens the one call that the list numbers N: the
  tree shows the path to it and what it did inside, and every other call of
  the function is hidden. The header says how deep that call lies, since
  `--depth` counts from the root line.
- `--compare`, with `--flat`, needs no function name. For the listed calls
  that one call of their caller made from one line, it names every function
  that ran a different number of times inside them, with one count per call,
  and exception events the same way. What differs in the fewest calls comes
  first, and of that what did not run at all in some of them.
- `--called-from FILE:LINE` is a focus by call site: the calls made from that
  line, alone or narrowed further by `--focus`. It takes the four calls a
  loop made from one line out of a function's 132 calls.
- `--focus` and `--called-from` can be given several times. `--focus A
  --focus B --flat` lists the calls of both functions in the order they were
  made, which shows how the calls of one lie between those of the other. A
  text that matches nothing by itself is named, so a misspelled name does
  not read as a function that never ran.
- `--by-line`, with a focus, prints a table in place of the tree: what the
  matching calls called themselves, counted by the source line each call was
  made from, with one count per matching call. With `--only N` it is the
  table of that one call and the order of its calls, in which the passes of
  a loop that did the same are folded: `34, (69, 77, 40 ×3) ×5, 85`. That is
  the way one call went through its function, in a few lines.
- `--brief` leaves out the sentences that explain the form of the output and
  are the same for every trace. What the output says about the trace stays.
- `--frequent N` lists the N functions with the most calls and each one's
  share of the run. The setup text's new section "When the trace is too
  large" says how to leave such functions out of the tracing with GCC, by a
  part of their name or of their file's path, without an edit.
- Above 200 MB, each reader says on standard error before it reads how long
  the read takes and how much memory it needs, and whether that is more than
  the machine has free. The first lines of the crash tail and of the digest
  carry the size too.
- A digest that is longer than its budget says so, and why: the frames still
  pending, the exception lines and the frames an exception or a `longjmp`
  left are never hidden, and the line names how many of each the run has.
- The scripts are published on PyPI as the package `runtime-eyes` (MIT
  license), with one command, `runtime-eyes`, whose subcommands are
  `crash-tail`, `digest`, `perfetto` and `mcp`.
- The readers know the form the library gives a line deeper than the 256
  levels it draws: `|  ` 255 times, then `(depth N)`, then the glyph. They
  take the line's depth from the number, and the digest draws such lines the
  same way.

### AI coding agents

- `runtime-eyes mcp` starts an MCP server (the official MCP Python SDK,
  stdio transport) with four tools: the three readers and `tracing_setup`,
  which returns the setup instructions. The README shows how to add it to
  Claude Code, VS Code, Cursor and Claude Desktop. The server is listed in the
  MCP Registry as `io.github.TomaszAugustyn/runtime-eyes`.
- The repository is a Claude Code plugin marketplace (`call-stack-logger`)
  with one plugin, `runtime-eyes`: a skill that tells Claude Code when to run
  the scripts, how to read their output, and how to trace a CMake project
  with call-stack-logger, asking the user first. The skill lets Claude Code
  run the two readers without asking, since they only read a trace and print
  text; the exporter, which writes a file, asks as every other command does.
  The permission needs the plugin form. Without a marketplace,
  `claude --plugin-dir <checkout>/tools` loads the plugin from a checkout for
  one session.
- The setup text lists the whole job as numbered steps, from the question to
  the user to the clean-up, says what a missing or empty trace means, and
  names the CMake variable that takes a checkout on disk instead of the
  download. Its first way traces a project without editing any of its files:
  the FetchContent lines and one `link_libraries` call in a file outside the
  project, named on the configure line through
  `CMAKE_PROJECT_<name>_INCLUDE`. Every target of the project is traced that
  way, its library targets included. The second way is a block for the
  project's own CMake file, for a project where only some targets should be
  traced. It links through `$<BUILD_INTERFACE:...>` and sets policy CMP0079,
  so it also works in a project that exports its targets and in one that
  creates them in subdirectories.
- The setup text also says what to do when the traced `Debug` build stops at
  an assert that the user's release build does not have, how fast a trace
  grows, and what a C-only project needs at the link step. Its steps end
  with a list of what the answer to the user must hold. The skill explains
  the marks inside the duration brackets and the digest's summary lines, and
  has three ways to find the place in a trace: one item of many fails, which
  branch was taken, a value is wrong.
- Sample programs with their traces under `tests/tools/samples/` (a null
  pointer dereference deep in a call chain, an uncaught exception, a caught
  one, two worker threads, a loop of 10,000 calls, `exit(1)` from a nested
  function, a file holding two runs, a billing run with standard-library
  types in every signature, a recursion 300 levels deep that an exception
  leaves) and a test suite run by
  `python3 -m unittest`, with a CI job of its own.

### README

- The first screen now says what the library does, what the reader gets,
  the whole setup in one CMake block, a real trace, and links to the sections
  and articles; a new section, "Using traces with AI coding agents".
- The cost section gives the growth of a trace file: measured bytes per line
  with and without `LOG_ELAPSED` and `LOG_ADDR`, and megabytes per million
  traced calls.
- The FetchContent snippet pins `GIT_TAG v1.1`; the CMake project version is
  1.1.
- A third integration method: tracing a project without editing it, through
  a file named in `CMAKE_PROJECT_<name>_INCLUDE`.

### Fixes

- **A wrong call tree in optimized builds with GCC.** A function inlined into
  another shares its physical frame, and the tracer reads the debug
  information's inline chain at the function's enter hook to find the function
  it was inlined into. GCC does not always count the hook's call as part of the
  function it belongs to: when the optimizer moves an instruction of the host
  between the function's entry and that call (a constructor that sets a few
  members and then constructs one), the chain there starts at the host. The
  tracer took the host's own host for the host and removed the record of a
  frame that was still running. With `LOG_EXCEPTIONS` that frame's line was
  marked `~_` although nothing had jumped; in every build, each such call left
  all later lines of the thread one level too shallow, and with `LOG_ELAPSED`
  durations landed on the wrong lines. The chain is now read at the call and
  at the first instruction after it, both are searched for the entering
  function under the name the debug information has for it, and a record is
  reclaimed only on what they agree on. Found with yaml-cpp at
  `RelWithDebInfo`: in a trace of 38,404 calls, 168 were drawn under the wrong
  parent.
- **A wrong call tree in optimized builds with Clang.** The functions of the
  standard library that Clang inlines into a program run the hooks. The name
  filter drops their lines, but each has a record on the tracer's frame stack
  and is the inline host of whatever is inlined into it. The tracer finds a
  host's record by its name, and the record of a frame that is not logged had
  none. The search for such a host went past it and stopped at the next record
  of that name below: a function of the program named like the std function it
  calls (`Scanner::empty()` calling `std::queue::empty()`, which calls
  `std::deque::empty()`). The std function's record was removed while the
  function ran, its exit hook popped its caller's record instead, and from
  there on every exit popped the record of the frame below, so the lines that
  followed sat too shallow. Every record now carries its function's name, taken
  from the debug information like the names it is compared with. Found with
  yaml-cpp at `RelWithDebInfo`: in a trace of 58,357 calls, 818 were drawn under
  the wrong parent and 764 lines had lost their indentation altogether.
- **An exit hook that finds no record of its frame pops nothing.** It used to
  pop the record on top, which belongs to another frame; that frame's exit then
  found none either, so one record reclaimed by mistake shifted the rest of the
  thread's tree. Now the damage stays with the one frame. The frame's record is
  looked for by its callee and caller and, when no record carries both, by the
  callee alone: GCC splits some functions at `-O2` in a way that makes the two
  hooks of one frame pass different callers.
- **Call sites of sources compiled by Clang no longer read
  `<build directory>//<complete source path>`.** That happened whenever the
  build directory and the source file shared no directory but the root (sources
  under `/home` built in a directory under `/tmp`, say): Clang then lists the
  source by its complete path in the DWARF 5 line table, and libbacktrace's
  reader put the compilation directory in front of it all the same. `dwarf.c`
  is compiled from a corrected copy; see `THIRD_PARTY.md`.
- **Call sites inside a file built with `-gz=zlib` no longer lose their file
  and line depending on the name of the build directory.** libbacktrace's zlib
  inflater refills its bit buffer four bytes at a time and gave up when fewer
  than four bytes of input were left. A valid stream can still need them: when
  it ends three bytes past a four-byte boundary of its address and its last
  codes are short. The debug section then stayed empty, and without its
  `.debug_line_str` or `.debug_str` section none of a file's DWARF data can be
  read. Whether a section meets the condition depends on its content, which
  includes the path of the build directory: the suite's own zlib test failed in
  build directories named `build-asan` and `build-tsan` and passed in the
  others. Of 20,000 random valid streams, the inflater rejected 2,210 at that
  one position and none at the other three. `elf.c` is compiled from a
  corrected copy that reads the last bytes one at a time. The copy also keeps
  the inflater from reading up to three bytes past a stream that is cut off
  after a stored block, which a damaged file could cause. See
  `THIRD_PARTY.md`.
- **A running frame is no longer reclaimed because a function of the same name
  is entered inside it.** GCC's debug information knows a function with
  internal linkage by its bare name only. When such a function is inlined into
  another one of the same name, and the inline chains read at its enter hook
  both start at the outer one (an inner constructor with nothing to do, behind
  an outer one that sets a few members), the outer function was taken for the
  one that is entering and its record was reclaimed while it ran: with
  `LOG_EXCEPTIONS` its line was marked `~_`, with `LOG_ELAPSED` it lost its
  duration, and the calls it made afterwards sat one level too shallow. The
  tracer now looks at which inlined copy a record is, by the file and line the
  debug information says the copy was called from. A record that has the
  entering function's name, belongs to another function and is the copy the
  chain entry was is kept; a dead frame of that name, called from another
  place, is reclaimed as before, and so is a retry loop. The price: two such
  functions called on the same source line of the function they are inlined
  into, the first left by `longjmp` and the second entered right after it.
  The second is then drawn under the first until that function's next traced
  call.
- **Call sites in builds without optimization no longer lose their file and
  line.** A call site read `function:???` although the program had complete
  debug information: 5,201 of the 61,657 lines in a `Debug` trace of a small
  service on spdlog, and 15,231 of 136,106 in one of yaml-cpp's `parse` tool.
  libbacktrace keeps the address ranges of all compilation units in one sorted
  list and looks an address's unit up there. A function that several source
  files use (a template, an inline function of a header) is compiled into each
  of them, the linker keeps one copy, and every one of those units lists the
  range of that copy. The ranges of different units then lie inside each other,
  and the step that prepares such a list for the search missed three layouts:
  the stretch behind a range that has ranges inside it in turn, a list that
  ends inside such a range, and a range that starts where the longer one
  starts. An address in such a place was not found, and the lookup reported no
  file, no line and no function. GCC at `-O0` lays functions out back to back,
  so a unit's neighbouring ranges grow together and nest; optimized builds, and
  Clang, which aligns functions, were hardly affected. A second symptom came
  with it. A function that is inlined in a debug build too (`always_inline`,
  as in the fmt library) and makes a call at such a call site had its line
  marked `~_` with `LOG_EXCEPTIONS`, as if a `longjmp` had left it, and the
  function it called was drawn beside it: 200 times in the spdlog trace.
  `dwarf.c` is compiled from a corrected copy that prepares the list in one
  pass; see `THIRD_PARTY.md`.
- **A program without debug information is drawn right where its inlined
  functions make calls.** For a call site whose function the debug
  information does not name (a program or plugin built without `-g`, a binary
  stripped down to its symbol table or to MiniDebugInfo, a program built with
  `-gsplit-dwarf`, whose `.dwo` files the resolver does not read), the
  resolver takes the name of the function around it from the symbol table.
  The symbol table knows the physical function only, whatever the optimizer
  inlined into it at that place. The tracer took that name for the calling
  frame's direct parent all the same, as it does with a name from the debug
  information, and reclaimed
  every record above the parent's: the record of the inlined function that was
  making the call. With `LOG_EXCEPTIONS` that function's line was marked `~_`
  although nothing had jumped, with `LOG_ELAPSED` it lost its duration, and in
  every build the function it called was drawn beside it. The suite's `-O2`
  driver for inlined functions, run without its debug information, had 14 of
  its 45 lines wrong that way: seven inlined functions marked while they ran,
  and the seven calls they made. A frame's parent is now taken from the debug
  information only. The price is paid in such a program when a `longjmp`, or
  with Clang an exception, leaves an inlined function: its record stays until
  the function it was inlined into returns, and the lines in between sit one
  level too deep. Before, they were right as soon as that function made a call
  of its own, at the cost above. Nothing changes for a call site whose
  function the debug information names.
- **The tries of a retry loop are drawn as siblings wherever the loop's
  function is entered again through the same hook call.** A frame that leaves
  by `longjmp`, or with Clang by an exception, and is entered again from the
  same place leaves a record behind that looks like a running inline host:
  same level, same caller. Telling the two apart took the debug
  information's inline chains and a rule that looked at the record on top.
  Each try was drawn under the one before, until the function with the loop
  returned, in three cases: when a function inlined into the one that is
  called again had left with it (its record lay on top); in a program without
  debug information; and where one overload only calls another of its name,
  which GCC's debug information reads as a function inlined into itself. The
  first is the common one, and it happened with complete debug information.
  With Clang, a loop that catches what its body throws,

  ```cpp
  for (const auto& item : items) {
      try { parse(item); } catch (const std::exception&) {}
  }
  ```

  drifted two levels deeper for every exception that an inlined function of
  `parse()` threw. The tracer now looks at the hook call a frame enters
  through. A record that came through the same hook call at the same level is
  the same code, run before in the same physical frame, and it never reached
  its exit hook: it is dead, and so is everything entered since. The tracer
  acts on that where the hook call is known to be the entering function's own:
  an inline chain names the function there, or the symbol table puts the call
  inside the function. The second works without debug information, for a
  function that is not inlined. A program that calls the hooks by hand from
  one place, for frames of its own making, is left alone. The rule costs every
  record one more word and every traced call a few instructions: 0.4 to 0.6 %
  more instructions for a traced run of yaml-cpp's parser built by GCC, 0.8 to
  0.9 % built by Clang, and 20 to 45 ns more per traced call (1 to 2 %) in a
  tight loop.
- **A deep call tree keeps its lines whole, and with `LOG_EXCEPTIONS` its marks
  no longer land in other lines.** The tree in front of a name takes three
  bytes per level and a line holds 2,047, so a line deeper than about 660
  levels ended inside its indentation, with no name and no call site: 2,338 of
  the 3,002 lines in the trace of a recursion 3,000 deep. With `LOG_EXCEPTIONS`
  it was worse. The mark of a frame that an exception or a `longjmp` left is
  one byte patched into the file where the frame's line has its tree glyph,
  and for a line that had been cut before its glyph that place lay in a later
  line, or behind the end of the file. A recursion 800 deep that an exception
  left damaged nine timestamps of the trace; one 3,000 deep left 36 damaged
  timestamps and 4,929 NUL bytes. The tree is now drawn for 256 levels. A
  deeper line keeps the indentation of level 256 and says its depth as a
  number in front of its glyph, `(depth 300) |_ name  (called from:
  file:line)`, so every line has room for its name and its call site, and the
  trace of that recursion is half as large (2.7 MB against 5.6 MB). A mark is
  patched only where the tracer found the glyph in the line it wrote. Lines up
  to level 256 are what they were, byte for byte.
- **A function no longer gets line numbers of a function the linker
  discarded.** When the linker drops a section (`-ffunction-sections` with
  `-Wl,--gc-sections`, or the copy of an inline function it did not keep), the
  debug information that describes the section stays in the file, with a fixed
  value where the section's address was: 0, 1, -1 or -2, depending on the
  linker. libbacktrace read it like the description of live code. In a
  position-independent executable that puts a discarded function at the start
  of the file's image, and when the function is long, its rows of the line
  table lie between the rows of a function of the same source file that runs.
  A call made by the running function then named a line of the discarded one,
  in a program with complete debug information. A probe with six calls, built
  twelve ways (GCC and Clang, with and without optimization, linked by GNU ld,
  gold and lld), had 28 of its 72 call sites wrong, in ten of the twelve
  builds; now none. It takes a discarded function that is longer than the
  distance from the start of the file to the code that runs, a few kilobytes
  in a small program, and a position-independent executable, which Debian's
  and Ubuntu's compilers build by default and Fedora's do not. Address ranges
  and line rows that start at one of those four values are now dropped where
  they are read: `dwarf.c` is compiled from a corrected copy; see
  `THIRD_PARTY.md`.
- **With `LOG_EXCEPTIONS`, a catch line has its file and line also where the
  handler is the first code of its source file** (GCC 13, optimized builds).
  GCC 13 gives the entry of a catch-all handler no line of its own, and GCC
  puts handlers with a function's unlikely code, which the linker places in
  front of the other code. Where nothing of the source file lies before the
  handler, the debug information has no line for the site of the catch at all,
  and the line read `caught at: function:???`. The rows of discarded sections,
  which the change above drops, had hidden this in most programs: they lay
  before every address of their source file, and the tracer's check for a row
  that belongs to the code before a handler then found the right line. The
  site of a catch without a row now takes the handler's first statement, which
  is where the call at the site returns to.
- **A call made by an inlined function is drawn under it also where GCC left an
  empty entry beside it.** When GCC inlines a function and then optimizes it
  away entirely (a constructor that only stores a number), the debug
  information still lists it, as an inlined function whose address range is
  empty. libbacktrace looks for the inlined function at an address in a sorted
  list, at the last entry that starts at or before the address, and gave up
  when that entry did not cover it. Where the empty entry lay inside the range
  of another inlined function, the search stopped at it for every address
  behind it, and a call site there was reported as lying in the function
  around both, with the right file and line. The tracer took that function for
  the calling frame's parent and reclaimed the record of the inlined function
  while it ran: its callee was drawn beside it, and with `LOG_EXCEPTIONS` its
  line was marked `~_` and lost its duration. In the suite's new driver, 8 of
  36 lines were marked and 8 more sat one level too shallow. In programs built
  by GCC at `RelWithDebInfo`, 43 of the 15,961 call sites of yaml-cpp's `parse`
  tool and 20 of the 22,150 of spdlog's example named the function around the
  inlined one; none in the same programs built by Clang, or by GCC without
  optimization. A range that covers no address is now dropped where it is
  read.
- **With GCC's link-time optimization (`-flto`), the constructor or destructor
  of a type with internal linkage has its name in the debug information.** In
  such a build the debug information of a function's code reaches the
  function's name through two references, and libbacktrace followed one. A
  function with a linkage name has it at the first. A constructor or
  destructor of a type in an anonymous namespace has none, so its code had a
  file and a line and no function. The tracer finds the parent of a call by
  the function its call site lies in, and for the calls of such a constructor
  it found none: when a function that was inlined into the constructor had
  left by `longjmp`, the constructor's next call was drawn under the frame
  that had been left. The reader now follows the second reference
  (`THIRD_PARTY.md`).
- **With `LOG_EXCEPTIONS`, a function that catches keeps its line in a program
  whose debug information names no functions** (built with `-gsplit-dwarf`,
  whose `.dwo` files the resolver does not read, or with Clang's
  `-gline-directives-only`). At a catch the tracer reclaims the records that
  lie above the record of the function that caught. Where the debug
  information had a line for the catch and no function, it took the symbol
  table's function for that, and the symbol table knows the physical function
  only, whatever is inlined into it. A function that caught an exception and
  was inlined into its caller was then reclaimed at its own catch, while it
  went on running: its line was marked `!_` and lost its duration, and the
  catch line and the calls it made afterwards were drawn one level too
  shallow. The function that caught is now taken from the debug information
  only, as a frame's parent already is. Such a program is traced exactly like
  one without debug information, which README describes. The price shows with
  Clang, which runs no exit hooks while an exception unwinds: a frame that an
  exception left inside the catcher's own physical frame is no longer
  reclaimed at the catch on the symbol table's word, and stays until the
  catcher returns. Measured on 200 generated programs built with
  `-gsplit-dwarf`, with all changes of this list from the one about deep call
  trees on, against the library before them: 421 false marks (a mark on a frame
  that returned) before and none now; lines at a wrong depth 25,423
  before and 18,047 now in the GCC builds, 30,562 before and 49,938 now in the
  Clang builds, which is what the same programs have without any debug
  information.
- **A function that forwards to an inlined function of its own name keeps its
  later calls at their depth.** The rules that reclaim the record of a frame
  that was left (by a `longjmp`, or with Clang by an exception) find a record
  by its function: the function a call site lies in, the function that caught,
  the function another one was inlined into. They compared base names, the
  last part of a name without its scope and parameters, and two functions can
  share that: a `parse(text)` that forwards to `detail::parse(text)`, an
  overload that calls another overload, a lambda that runs another one (both
  are `operator()`). When the inner function was inlined into the outer one
  and then left by an exception or a jump, its dead record was taken for the
  outer function's. Nothing was reclaimed, and the calls the outer function
  made afterwards were drawn one level too deep, under the frame that had been
  left, until the outer function returned. In the suite's new driver for this,
  7 of 51 lines sat too deep with GCC and 13 with Clang. Every record now
  carries its function as the debug information names it, with the full
  signature where the debug information has one. Two functions of one base
  name whose signatures differ are two functions, and so are a function with a
  signature and one without. Clang's debug information
  has a signature for every C++ function, GCC's for every function with
  external linkage. Two functions that GCC's debug information knows by a bare
  name (`static`, anonymous namespace, a lambda) are still compared by that
  name, so with GCC the case remains for two such functions; README lists it.
  In 1,401 generated programs, each built by GCC and Clang without and with
  optimization, the changes of this list from the one about deep call trees
  on took the lines at a wrong depth from 3,643 to none together, and no
  program got worse.
  The comparison is one of two pointers in the usual case, where it was one of
  two names: counted with callgrind over 600,000 traced calls, those changes
  together take 0.5 % (GCC) and 1.4 % (Clang) fewer instructions than the
  library before them, built at `RelWithDebInfo`. Three names
  in the headers changed with it, all of them for the tracer's own use:
  `ResolvedFrameView::callee_base_name` is `callee_function`,
  `caller_function_from_debug_info` is `caller_function`, and
  `inline_chain_at()` is `innermost_function_at()`.
- **A program built with GCC's link-time optimization (`-flto`) is traced with
  every linker.** An object file compiled with `-flto` does not list the two
  hooks among the symbols it needs: the calls are written when the code is
  generated, at link time, after the library's archive has been searched. GNU
  ld 2.42 (Ubuntu 24.04) and gold then bound the calls to the C library's own
  hooks, which do nothing, and the program ran untraced without any message.
  `callstacklogger::instrumented` now asks the linker for the two hooks by name
  (`-Wl,--undefined=`), so they come from the library whatever the linker.
  Nothing changes for a program that was traced before: GNU ld 2.46 took the
  hooks from the library by itself, and Clang's objects list them. The plain
  target, `callstacklogger::callstacklogger`, does not carry the request, so a
  program that links it without using it still contains nothing of the library;
  if you add `-finstrument-functions` yourself and link that target, pass the
  two options when you build with `-flto` (README, "Available CMake targets").
- **A function whose name spells a type is printed by its name.** The tracer
  gave every name it printed to the C++ demangler, which also reads the
  mangling of a TYPE: a C function named `f` was printed "float", one named
  `i` "int", `Ss` "std::string" and `Pi` "int*". The same happened to GCC's
  bare debug-information name of a static C++ function `f`, which the frame
  rules compare. A name is now demangled only when the demangler reads it
  as a name: a C++ name (it starts with `_Z`) or the old name of global
  constructors (`_GLOBAL__I_...`). Every other name is printed as it is. The
  names of exception types in event lines are demangled as before.
- **A wrong call tree when GCC 15 builds the library for processors with
  AVX2.** The tracer finds the frames that left without their exit hook (a
  `longjmp`, an exception under Clang) by each frame's stack level, which it
  computes from the hook's frame address plus a distance that it measures once
  per call site. For x86-64-v3 or x86-64-v4, or with `-march=native` on a
  processor with AVX2, GCC 15 realigns the enter hook's stack, and where the
  hook also passes arguments on the stack it sets the frame pointer only after
  the realignment. The hook's frame address then moved by 16 bytes with the
  alignment of the stack at the call, the levels came out wrong, and frames
  that were still running were removed: v1.0 built that way at `-O3` (CMake's
  `Release`) lost the record of `main` in two of its own tests, and the calls
  after that sat at depth 0 instead of 1. The hooks are now two small
  functions without locals that read the addresses and hand them to the hook
  proper, which may realign its stack without harm. GCC 13.3 and 16.2 did not
  realign the hook this way, and neither did Clang. Ubuntu 26.04's GCC 15 for
  x86-64-v3, which GitHub's runners use, builds for that level by default.

### Speed

- The hooks look up the cached stack level of a traced frame themselves
  instead of calling a function for it: a traced call takes about 1 to 2 %
  fewer instructions with the library built at `RelWithDebInfo`, and about
  0.2 % fewer at `-O0`. At `RelWithDebInfo` that is more than the split of the
  hooks (under Fixes) added to every traced call.

### Tests, benchmark, CI

- The test suite passes when every target is optimized at link time
  (`CMAKE_INTERPROCEDURAL_OPTIMIZATION=ON`), where 20 tests failed with GCC
  and one with Clang. The library variants the tests build now ask the linker
  for the hooks, as `callstacklogger::instrumented` does; without that, their
  programs bound the hook calls to the C library's empty hooks and ran
  untraced. Three fixtures whose layout exists only when each source file is
  compiled on its own are compiled without link-time optimization in such a
  build. Builds without the option are not changed.

## v1.0

The first numbered release. The library's behavior is the one documented in
the README; this entry lists what changed against the last unnumbered state
of `master`.

### Symbol resolution without GPL code

- Addresses are resolved with [libbacktrace](https://github.com/ianlancetaylor/libbacktrace)
  (BSD-3-Clause) instead of libbfd from GNU binutils (GPL-3.0-or-later). A
  program built with `callstacklogger::instrumented` no longer contains GPL
  code, so a diagnostic build can ship under the commercial license. The
  dependency tables before and after, with every license, are in
  `THIRD_PARTY.md`.
- `binutils-dev` / `binutils-devel` / `libzstd-devel` are no longer needed.
  libbacktrace's sources are downloaded at configure time from a pinned
  commit (SHA-256 checked) and compiled into the library; set
  `FETCHCONTENT_SOURCE_DIR_CSLG_LIBBACKTRACE` to a local copy for offline builds.
- The public header `include/callStack.h` includes no third-party header any
  more (it included `bfd.h`). The resolver struct it declares is now called
  `addressResolver` (was `bfdResolver`); the free functions of the API are
  unchanged.
- Each thread keeps a small cache (32 KB) in front of the shared lookup tables,
  so a traced call whose callee and call site the thread has seen takes no
  lock. With eight threads tracing at full speed the cost per call stays at
  the single-thread cost (it rose by two thirds before, and a thread's first
  lookup in a large library stalled the other threads' calls meanwhile); a
  hot loop on one thread is about 10 % cheaper.
- Trace output is unchanged wherever a name or a line could be resolved. The
  degraded texts changed: `<bfd_error>` is now `<unknown function>`, a name
  that only the dynamic symbol table knows is printed without the
  ` <bfd_error>` suffix, and `<no sections in object file>` /
  `<not sectioned address>` no longer occur. Separate debug files
  (`.gnu_debuglink`, build IDs under `/usr/lib/debug`), zlib- and
  zstd-compressed debug sections and MiniDebugInfo (`.gnu_debugdata`) are read.
- The resolver opens only files the kernel names for a mapping: a plugin
  deleted after loading is reported as `<could not open object file>` even
  when a file has been created under the name `/proc/self/maps` shows for it
  (`<path> (deleted)`), and the vdso, which dladdr() names
  `linux-vdso.so.1`, is never looked up in the current directory. Earlier
  releases opened both names and read whatever file they found.
- A truncated object file (a half-copied plugin, for example) is rejected and
  reported as `<could not open object file>`; libbacktrace alone would map
  the missing bytes and fault when reading them. The same goes for object
  files whose headers point outside the file (a section index out of range,
  a note larger than its section); a truncated separate debug file or dwz alt
  file is skipped.
- Only regular files are opened when looking for separate debug files and dwz
  alt files. A FIFO under the name of a debug file hung earlier releases at
  the first traced call into the object: opening a FIFO waits for a writer.
- Under Clang, `callstacklogger::instrumented` no longer adds `-gdwarf-4`
  with `LOG_EXCEPTIONS`: libbacktrace walks Clang's DWARF 5 inline chains, so
  the frame reconciliation of inlined frames is exact with Clang's default
  debug format.

### On-demand API

- `get_call_stack()` names each frame after the function that owns it, the
  outermost function of the inline chain at the frame's return address (minus
  one byte, into the call). Earlier versions took the innermost function
  there, which at `-O2` is often a helper inlined right after the call, so a
  frame could read as `__normal_iterator::__normal_iterator(...)` or
  `std::basic_ios::basic_ios()` instead of the function that made the call.
  The hooks' naming is unchanged.

### Linking

- The functions of the libbacktrace copy inside the library carry a prefix of
  their own (`cslg_vendored_backtrace_*`), so a program that links another
  libbacktrace statically (its own copy, Boost.Stacktrace's libbacktrace
  backend) links and traces as before.
- Programs export only the symbols that must be visible in the dynamic symbol
  table — the two hooks, for `dlopen()`ed plugins, and with `LOG_EXCEPTIONS`
  the five interposed runtime entry points — through
  `--export-dynamic-symbol`, instead of every symbol through `-rdynamic`.
  `-rdynamic` remains the fallback for linkers without that option (GNU ld
  before binutils 2.35) and the choice behind the new CMake option
  `CSLG_EXPORT_ALL_SYMBOLS=ON`. Visible difference: an executable stripped
  of its symbol table without a separate debug file shows no names at all
  with the narrow export (it showed names without lines before); keep a
  `.gnu_debuglink` debug file next to a stripped binary.
- New CMake helper `cslg_keep_debug_info(<target> [INSTALL_DESTINATION <dir>])`:
  after each link it writes `<target>.debug` and adds a `.gnu_debuglink` to the
  binary, so that a later `strip --strip-all` keeps names and lines resolvable
  as long as the debug file ships next to the binary or under
  `/usr/lib/debug`.
- The library prints one warning on `stderr` when the executable has neither
  a symbol table nor debug information, because none of its functions can be
  named then and the trace would otherwise stay empty without explanation.
  MiniDebugInfo (`.gnu_debugdata`, what Fedora's stripped binaries keep)
  counts as a symbol table.
- The CMake project declares its version with
  `project(call-stack-logger VERSION 1.0)`, so a consumer that pulls the
  library in with FetchContent or `add_subdirectory` can read
  `call-stack-logger_VERSION`.
- `DISABLE_INSTRUMENTATION=ON` now makes `callstacklogger::instrumented`
  contribute nothing to a program: no `-finstrument-functions`, no `-g`, no
  exported symbols, no library. A program that calls `get_call_stack()` in
  such a build links `callstacklogger::callstacklogger` explicitly. The test
  suite proves the target inert by comparing a program built with it against
  one built without (`tests/disabled/`).
- The static library is compiled position-independent, so it links into
  position-independent executables on hosts whose compiler defaults to
  fixed-address ones.

### Tests, benchmark, CI

- New integration tests: a separate debug file made with `objcopy` in the
  build, zlib- and zstd-compressed debug sections, a plugin deleted after
  loading, a truncated plugin, malformed plugins, a truncated alt file, FIFOs
  under the names of debug files, addresses outside every object, PIE and
  non-PIE executables, a stripped executable with and without a debug file
  and with MiniDebugInfo, a program that defines libbacktrace's functions
  itself.
- `bench/`: a benchmark of the warm per-call cost, the cold resolution cost
  and the resident memory, buildable against any checkout
  (`bench/run_bench.sh`), with a `bench` target behind `BUILD_BENCH=ON`.
- A CI job (`export-all-symbols`) and a compose service (`test-export-all`)
  build with `CSLG_EXPORT_ALL_SYMBOLS=ON`: the `-rdynamic` link of the
  releases before v1.0, and the fallback for linkers without
  `--export-dynamic-symbol`.
- CI and the Docker image install no `binutils-dev`; the LeakSanitizer
  suppression file for libbfd is gone (the sanitizer jobs run without
  suppressions); the Docker image installs `ca-certificates` for the
  configure-time downloads.
