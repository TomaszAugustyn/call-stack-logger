---
name: runtime-eyes
description: Record and read the actual function-call flow of a C++ program on Linux with call-stack-logger. Shows the calls that led up to a crash or an unexpected exit with their call sites, which exception ended the program, and a shortened call tree of a run. Use when a C++ program built with CMake crashes, aborts, fails an assert, exits unexpectedly or behaves differently than its code suggests, and whenever the user mentions call-stack-logger, trace.out or a call-stack trace.
allowed-tools:
  - Bash(python3 ${CLAUDE_PLUGIN_ROOT}/runtime_eyes/cslg_crash_tail.py *)
  - Bash(python3 ${CLAUDE_PLUGIN_ROOT}/runtime_eyes/cslg_digest.py *)
---

# runtime-eyes: see what the program actually did

call-stack-logger writes every function call of a program to a text file as an
indented tree, with the file and line each call was made from. These scripts
turn such a file into short answers. Run them with plain Python 3 (3.10 or
newer); they need no installation and no network:

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/runtime_eyes/cslg_crash_tail.py <trace file or directory> [--full-names]
python3 ${CLAUDE_PLUGIN_ROOT}/runtime_eyes/cslg_digest.py <trace file> [--budget CHARS] [--depth N] [--focus FUNCTION]... [--called-from FILE:LINE]... [--flat] [--count FUNCTION] [--compare] [--only N] [--by-line] [--thread ID] [--slowest N] [--frequent N] [--brief] [--full-names]
python3 ${CLAUDE_PLUGIN_ROOT}/runtime_eyes/cslg_to_perfetto.py <trace file or directory> [-o OUTPUT]
```

If the three lines above still show a variable in curly brackets where a
folder should be, the plugin's folder was not filled in. The scripts and
`setup.md` are then in the folder `runtime_eyes` that lies next to the
`skills` folder: `../../runtime_eyes`, seen from the folder of this file.

The first two scripts only read a trace and print text, so this skill lets
Claude Code run them without asking the user, while the skill is in use. Write
each as one command of its own, exactly as above, or Claude Code asks the user
again.
Where the plugin's folder was not filled in, this permission does not apply,
and Claude Code asks before each command. The third script writes a file and
asks as every other command does.

Use the scripts, never read a whole trace file: a trace has one line per call
and often holds millions of lines. The scripts load all of it. For a trace
above 200 MB they say first, on standard error, how long that takes and how
much memory it needs, and their output says how to get a smaller trace.

## 1. Is the program traced yet?

If the user already has a trace of the run in question, go on with section 2.
Otherwise look for `callstacklogger` in the project's CMake files. A project
that was traced without an edit has no such line; its sign is a trace build
directory outside the project, whose `CMakeCache.txt` has a line that starts
with `CMAKE_PROJECT_` and names a file `trace-inject.cmake`. If the program is not traced yet,
read `${CLAUDE_PLUGIN_ROOT}/runtime_eyes/setup.md` and follow it. It lists the
whole job as numbered steps, from reproducing the problem to the clean-up. It
says to **ask the user before you trace their project** and why: the library
is AGPLv3-licensed (a commercial license exists; its permissive dependencies
are listed in the library's `THIRD_PARTY.md`), which some companies' rules
forbid, and a traced build is a diagnostic build that must not stay in a
product by accident. Its first way traces a project without editing any of
its files: one small file outside the project and one more option on the
configure line. The setup text also covers the build options, what to do when
the traced run ends differently from the user's, what to do when the trace
is too large, the offline build, stripped binaries, where the trace files
appear and how to remove everything again.
Tell the user what you added.

Short version of the options: configure with `-DLOG_ELAPSED=ON
-DLOG_EXCEPTIONS=ON` and a build type that keeps debug information. `Debug`
gives the exact call site of every call. With `RelWithDebInfo`, a function
that the optimizer inlined is reported with the call site of the function it
was inlined into, one level up; the calls it makes itself are reported
correctly. Where the optimizer merged identical calls into one, a call site
can also name another line of the same function than `Debug` would. GCC gives
the most complete exception information. Then run the program the way that
reproduces the problem. Run it directly, not through a pipe, which would hide
its exit status. Note the status and keep what the program prints, an
assert's text on standard error for instance: the trace records neither, and
the crash tail says how to read the status.

## 2. Find the trace

The program writes `trace.out` in its working directory (or the file named by
the `CSLG_OUTPUT_FILE` environment variable); every worker thread writes
`trace.out_tid_<thread id>` next to it. Runs append to the files; the scripts
read the most recent run and say at the top which files and which run they
used, with the run's time as the trace writes it, day-month-year. If no
trace appears, or it has no call lines, the section "No trace, or an empty
one" of `setup.md` lists the causes.

## 3. Read it with the scripts

When you are not sure which of the first two cases you have, a program that
printed an error and returned for instance, run the crash tail first: it
says how the run ended.

- **The program crashed, aborted, failed an assert or exited unexpectedly:**
  run `cslg_crash_tail.py` on the trace file (or on the directory with the
  traces). It prints the frames that were still active when the process ended,
  innermost first, with their call sites; the `!! terminate` line and the throw
  before it, if an exception ended the program; the last 30 lines of that
  thread; and one line per other thread. Read the active frames bottom-up as
  the chain of calls that led to the end, then read the block `Last 30 lines
  of this thread's run` for what happened just before. For a run that
  returned normally it prints one sentence, and either how many exception
  events the run holds, with the last throw and the last event, or that it
  holds none, and whether the trace shows that its build records them: go on
  with the digest then.
- **The program ran but did something unexpected:** run `cslg_digest.py`. It
  prints a call tree shortened by fixed rules to fit `--budget` characters
  (default 8000). Frames still pending, exception lines and marked frames are
  always shown, each with the path to it, so an output with many of them can
  be longer than the budget; the line before the last one then says so. Its
  options:
  - `--focus FUNCTION` keeps the paths to every call whose name contains
    FUNCTION and hides those calls last. Choose the narrowest name that fits.
    A name with its class works, as in `--focus Inventory::reserve`, and so
    does a name copied from the output with its parameter list; upper and
    lower case make no difference. Put a text with `<`, `(` or a space in
    quotes, as in `--focus "Stock<int>::take("`: the shell would read those
    characters itself, and Claude Code would ask before it runs the command.
    The bracket after a name ends the name, so `"take("` leaves `take_all`
    out. When the word matches several functions
    the header lists up to eight of them with their counts; a narrower focus
    lists the rest. When some matching calls do not fit, the line that stands
    for them says `N of them matching` and the last line gives the total, so
    raise `--budget` to see them. Give the option once for each function when
    you want the calls of several: with `--flat` they come as one list in the
    order they were made, which shows how the calls of one lie between those
    of another. A text that matches nothing by itself is named under the
    header, so a misspelled name does not read as a function that never ran.
  - `--called-from FILE:LINE` is a focus by call site: it takes the calls
    made from that line, written as the output writes it in `(called from:
    ...)`, whatever function they call. Without a line number it takes every
    call made from that file. Alone it works like `--focus`; with `--focus` a
    call has to match both, which leaves out a function's calls from other
    places. Given several times, it takes the calls made from each of the
    lines. The options below take either focus.
  - `--flat`, with a focus, prints the matching calls as a list and no tree:
    one line per call in the order they were made, with the function each
    was made in and which call from its line that was. Use it for the order
    of the calls and for the pass of a loop a call belongs to.
  - `--count OTHER`, with `--flat`, adds to each listed call how many calls
    of the function OTHER were made inside it, at any depth. OTHER is a part
    of a name and is matched as a focus is. When it matches several
    functions, their calls are counted together and the output names them:
    take a longer part then. The lines in front of the list name the calls
    from one line whose counts differ, as in `3, 3, 3, 0`, with the numbers
    those calls have in the list. Only calls that one call of their caller
    made from one line are compared that way, so put the focus on the
    function that the loop itself calls; for a function further down, read
    the column.
  - `--compare`, with `--flat`, needs no name: for the same groups of calls
    it names every function that ran a different number of times inside
    them, with one count per call, and exception events the same way. What
    differs in the fewest calls comes first, and of that what did not run at
    all in some of them, as in `3, 3, 3, 0` or `0, 0, 0, 1`. Take it when you
    do not know yet what the odd call did differently. In such a row `0 ×5`
    stands for five calls in a row with the count 0, and a very long name is
    cut in the middle. Calls that no single call of their caller made from
    one line form no group: `--by-line` compares the calls of a function
    wherever they were made.
  - `--only N`, with a focus and without `--flat`, prints the tree for the
    one call that the list numbers N: the path to it and what it did inside.
    The other matching calls are hidden, unless one lies on the path to a
    pending frame or an exception line.
  - `--by-line`, with a focus and without `--flat`, prints a table in place
    of the tree: what the matching calls called themselves, counted by the
    source line each call was made from. With `--only N` it is the table of
    that one call, and under it the order of its calls, in which the passes
    of a loop that did the same are folded: `34, (69, 77, 40 ×3) ×5, 85` is a
    call from line 34, five equal passes and the way out through line 85.
    Read it next to the function's source: it is the path that call took
    through its function. Without `--only`, every matching call of a function
    has one count in each row, in the order of the list, so a call that took
    another path shows as the count that differs; among many calls, a row
    names the few that differ by their numbers in the list, which `--only`
    takes. Only traced calls are
    counted: a line that calls nothing but the standard library has no row,
    and neither has a line that did not run. `*` in place of a line and `?`
    are explained in section 4. When the focus matches several functions,
    each gets a table as far as the budget has room, four at least, and the
    others are named under the tables.
  - `--depth N` shows the root line and N levels below it, as far as the
    budget allows: when fewer levels appear than you asked for, raise
    `--budget`. With `--only` it still counts from the root line; the header
    then says how deep the chosen call lies and which `--depth` shows what it
    did inside.
  - `--budget CHARS` also decides whether the middle of a long run of
    siblings is shown. `(+S siblings, N calls)` goes away only with a budget
    large enough for all of them, not a few at a time.
  - `--thread ID` picks one thread. `--slowest N` lists the calls with the
    largest own time. `--frequent N` lists the functions with the most calls
    and their share of the run: what a large trace is made of. The section
    "When the trace is too large" of `setup.md` says how to leave such
    functions out of the tracing. `--full-names` prints names and call sites
    as the trace has them (section 4).
  - `--brief` leaves out the sentences that explain the form of the output
    and are the same for every trace: the notes under the first line, the
    paragraph in front of a list, of a comparison and of a table, and the
    note on `call N from this line`. What the output says about the trace
    stays, the last line on what is hidden included. Read an output of each
    form once without it, then add it to the calls that follow. Where an
    output fills its budget, the room goes to the calls.
- **The user wants a timeline:** run `cslg_to_perfetto.py`; it writes
  `<trace>.perfetto.json`, which the user opens in the browser at
  https://ui.perfetto.dev. Times below one millisecond are approximate. The
  frames that had not returned when the process ended are drawn fading out to
  the right.

## 4. How to read the output

- `[  pending ]`: the function had not returned when the process ended. The
  chain of pending frames is the call stack at the end. It appears after a
  crash, but also after `exit()`, `abort()`, a failed `assert` or a signal, so
  say "frames active when the process ended", not "crash", unless the exit
  status of the run or the user confirms a crash. The crash tail's block
  `What ended it` says how to read the exit status. If the last lines under
  the innermost active frame are calls that returned, the process ended in
  that frame's own code after them, or in code that is not traced (a library,
  the standard library). If nothing stands under it, the process ended before
  that frame's first traced call; an earlier call of the same function that
  returned shows which call that would have been.
- `call N from this line`, on an active frame of the crash tail and on a line
  of the digest's tree: the caller had called this function N-1 times from
  that line before, in this one call of the caller. In a loop that usually
  means the Nth pass, but it is a count of calls. Before you name an input
  item ("the fourth order"), read the loop in the source: a loop that skips
  items, runs in another order than the input, or calls the function twice in
  one pass makes the two differ. Say in your answer that the position comes
  from a count. A line without the note was the first call from its line. On
  a `×3` line of the digest, `calls 2 to 4 from this line` names the calls
  that the line folds.
- The flat list of the digest (`--flat`) carries the same count in three
  places: `, call N from this line)` on the matching call itself, `in F (call
  N from file:line)` on the function it was made in, and `under F (call N
  from file:line)` for the nearest callers further out. A line has at most
  two notes on callers, the nearest first. Callers that were the first call
  from their line are not named, so a line without any note was made in first
  calls only.
- `!! throw`, `!! rethrow`, `!! catch`, `!! terminate`: exception events with
  the type, the `what()` text and the place of the event. The place is a
  source line, or `<function>:???` when the throw happens inside a library
  without debug information (`std::map::at` in libstdc++, for instance); the
  call that failed is then in the innermost active frame. A `terminate` line
  as the last line means nothing caught the exception; the frames then stay
  `[  pending ]`.
- `!_`: an exception left this frame. `~_`: `longjmp` left it. `|_` with a
  duration: it returned normally.
- `(depth N)` in front of a line's glyph: the line lies N levels deep. The
  library draws the tree for 256 levels; a deeper line keeps the indentation
  of level 256 and carries its depth as this number, and the outputs of the
  scripts keep that form.
- `[!199.642ms]`, `[! unwound ]`, `[~ unwound ]`: the mark inside the
  brackets repeats the frame's mark. `[!199.642ms]` is the time of a frame an
  exception left. `unwound` stands where no time could be measured, because
  the frame's exit was never recorded: after `longjmp`, and after an
  exception in a build with Clang.
- `[ 123.456us]`: the call's duration (with `LOG_ELAPSED`). A parent's time
  includes the tracer's own work on the calls inside it, so compare own times
  (`--slowest`) rather than totals.
- `(called from: file:line)`: the line in the caller where the call was made.
  The trace does not record which line of a function was running, nor the
  arguments or the return value of a call. `:???` means the caller had no
  debug information (a library built without `-g`, or a stripped binary). In
  an optimized build an inlined function shows the call site of the function
  it was inlined into (section 1), so its line can show the same call site as
  the line of its parent. A function marked always-inline does that in every
  build. In a table of `--by-line` such a call has `*` in place of its line:
  the trace places it on the line the listed call itself was made from. The
  same holds for a function whose own code lies on that very line, a function
  template that calls its next instantiation for instance. `?` there: the
  trace has no line number for the call. The destructor of a local object is
  reported from the line where its scope ends, also when an exception runs
  it: the function itself need not have reached that line.
- Constructors, destructors and assignment operators of the program's own
  types are calls like any other and appear in the tree, also the ones the
  compiler generates. When a container calls them, their call site is a line
  of a standard header. The standard library's own functions do not appear.
- `×N` in the digest: N identical calls in a row, each with identical calls
  inside, folded into one line with the lines below it. The duration in
  front is the first call's, `(total ...)` the sum of all N. The digest's
  last line counts the calls that were folded away.
- `… (+N ...)` in the digest stands for calls that are not shown. `(+N other
  calls)`: calls outside the `--focus`. `(+N calls, M levels deeper)`: a
  subtree below the depth limit, or below a matching call. `(+S siblings, N
  calls)`: the middle of a long run of siblings, S of them with N calls in
  all; the first three and the last three stay. `(+N calls)`: a subtree cut
  to fit the budget. `K of them matching` after any of these counts the calls
  of the focus among them.
- The digest's last line sums up what is hidden, one part for each of these
  rules, and with a focus how many of the matching calls are hidden. In `N
  calls below depth D (up to M levels deeper)`, M is the height of the
  tallest hidden subtree. `Nothing hidden` means the whole run is shown.
- Names and call sites are shortened for reading; the lines under the first
  line of the output say how (`--brief` leaves them out). `std::string`
  stands for the long
  `basic_string` spelling of the trace, containers are written without their
  default arguments (`std::map<std::string, double>`), and call sites are
  relative to the directory named there. `--full-names` prints the trace's
  own text: use it when you search the trace file for a name. If that
  directory is not on this machine, the trace was made elsewhere: read the
  same relative paths in the source at hand, and check a few call sites
  against their lines before you rely on line numbers. The output does not
  say which build type made a trace; for one you did not make, ask the user
  when the exact line matters (section 1).

## 5. Three ways to find the place

- **It works for some items and fails for one.** Find a function that runs
  once per item and list its calls: `--focus FUNCTION --flat`. The notes
  `call N from ...` tell the items apart. When the function is also called
  from other places, add the loop's own line, `--called-from FILE:LINE`.
  Add `--compare`: it names what the items did a different number of times,
  with one count per item, so the item that stands out shows as the `0` in
  `3, 3, 3, 0`, and what it did instead as `0, 0, 0, 3`. `--count OTHER`
  puts the count of one function on every line of the list. Open that item
  alone with
  `--focus FUNCTION --only N`, N being its number in the list, then a
  neighbour that worked, and compare the two. `--by-line` in place of the
  tree puts the calls of one function side by side, a row per source line
  and a count per call. Or print the tree with the same
  focus: what each item did stands below its line. At the default budget an
  item with many calls is one line, `… (+578 calls, 10 levels deeper)`; such
  numbers can already tell the items apart, and a larger `--budget` shows the
  calls. Items next to each other that made the same calls are folded into
  one `×N` line, so two different input items in one fold mean that the
  program treated them alike. The work for an item can also be done in
  another call of the same loop, before the item's own function is entered:
  list the loop's other calls the same way.
- **Which branch did the code take?** A branch shows in a trace only through
  the calls it makes. Look for a function that only one of the branches
  calls, and put the focus on it. `0 matching calls` means that no function
  with that text in its name ran: the branch was not taken, the name is
  spelled differently in the source, or its code is not traced. A wider word
  tells these apart: the header then lists the functions that did run, with
  their counts. For the way one call went through its own function, take
  `--focus FUNCTION --only N --by-line`: the lines that made calls, how
  often, and in which order.
- **A value is wrong.** A trace holds no values: no arguments, no return
  values, no variables. It says which code ran, in which order and from
  where, and so where to read the source. List the calls of the functions
  that change the value (`--focus FUNCTION --flat`, with one `--focus` for
  each function) and compare them with
  what the input should cause: how many there are, in which order, and which
  function made each. A call too many, a missing one or one made by an
  unexpected function is the place to read. Where the program walks a value
  piece by piece, the number of calls from a line of that loop measures it:
  count them where the value is used (`--called-from FILE:LINE --flat`,
  `--count`, or `--by-line` on the function with the loop, which counts all
  its lines at once), which tells whether the value was already wrong when it
  arrived. Code that calls only the standard library, string and container
  operations for instance, leaves no line in a trace: the last traced call
  before it bounds the place to read. The value itself takes a debugger or a
  print, or an assert of the program: a `Debug` build has them switched on
  ("When the traced run ends differently" in `setup.md`). The result of a
  system call or of a C library call, a write that failed for instance, is
  not in a trace either; `strace` on the same run shows those.

## Privacy

A trace holds function names, file paths and exception messages, and
everything you read from it goes to your model provider. Say so to the user
before you read the first trace of their code. When the user's request
already said yes to tracing and you ask nothing, put this notice into your
answer.

## Removing the instrumentation

When the question is answered, delete what you created: the trace build
directory, the trace files of your runs and any exported `.perfetto.json`.
Leave a trace that the user made. If you traced the project without
editing it, delete the file you wrote for that too, and the project is as it
was. If you added a block to a build file, delete the block (the FetchContent
lines and the `target_link_libraries` lines) or switch off the option that
guards it. `git --no-optional-locks status --short --ignored` shows what is
left; the last
section of `setup.md` has the details. A project that keeps the block can
configure with
`-DDISABLE_INSTRUMENTATION=ON` instead: the program is then the same binary as
one that never linked the library, but the library is still downloaded and
compiled.
