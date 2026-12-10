/*
 * Copyright © 2020-2026 Tomasz Augustyn
 * All rights reserved.
 *
 * Project Name: Call Stack Logger
 * GitHub: https://github.com/TomaszAugustyn/call-stack-logger
 * Contact Email: t.augustyn@poczta.fm
 */

#pragma once

#include "types.h"

#include <cstdint>
#include <dlfcn.h>
#include <map>
#include <memory>
#include <mutex>
#include <optional>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

#ifndef NO_INSTRUMENT
    #define NO_INSTRUMENT __attribute__((no_instrument_function))
#endif

// The symbolizer behind the resolver is libbacktrace (vendored, see
// third_party/libbacktrace). Its state is opaque here: this header is part of
// the public API and must not require libbacktrace's headers in a consumer's
// build, so the state is only ever named through this forward declaration and
// touched in callStack.cpp.
struct backtrace_state;

namespace instrumentation {

/**
 * Loads symbols and resolves address pointers to ResolvedFrame
 *
 * Every object file the program has loaded (the executable, its shared
 * libraries, dlopen()ed plugins) is registered once, at first sight of an
 * address inside it, with a libbacktrace state of its own at the object's
 * runtime load bias; that state then answers symbol-table and DWARF lookups
 * for runtime addresses inside the object directly. The object behind an address comes from dladdr and
 * /proc/self/maps. For the use of dladdr see also:
 * https://sourceware.org/git/?p=glibc.git;a=blob;f=debug/backtracesyms.c
 */
template <typename Value, std::size_t SLOTS>
struct FrontCache; // frontCache.h, included by callStack.cpp only

// frameReconcile.h, included by callStack.cpp and trace.cpp only
struct ChainFunction;
struct InlineEnterEvidence;
struct InlinedCopies;

/// What the call at an exception event's site does when it is over. The call
/// of __cxa_begin_catch returns, into the handler it belongs to. The calls
/// behind the other events (__cxa_throw, __cxa_rethrow, std::rethrow_exception,
/// std::terminate) do not return, and the instruction that follows one of them
/// is some other code.
enum class SiteCall { does_not_return, returns_into_its_handler };

struct addressResolver {
public:
    /// What the resolver knows about one registered object file (an entry of
    /// objects(), keyed by the object's dli_fbase).
    struct ObjectFile {
        /// The libbacktrace state holding this object's symbol table and DWARF
        /// data, and nothing else's: a library loaded later into the address
        /// range of one unloaded before can never be answered with the
        /// unloaded one's names (one shared state would keep the unloaded
        /// module in its chain and return its answer first). Never freed —
        /// libbacktrace has no counterpart to backtrace_create_state(), and
        /// the caches point into it for the process lifetime anyway.
        backtrace_state* state = nullptr;
        /// The file (or its separate debug file) has a symbol table / DWARF
        /// debug information; lookups that cannot succeed are skipped.
        bool has_symtab = false;
        bool has_dwarf = false;
        /// The file itself carries a symbol table: a .symtab section (a full
        /// strip removes it; `has_symtab` is then true only through .dynsym)
        /// or MiniDebugInfo (.gnu_debugdata, kept by Fedora's strip).
        bool has_own_symtab = false;
    };

    /// Returns the cached (or freshly registered) ObjectFile for the object
    /// containing `_info` (its dladdr() result; `load_bias` is the object's
    /// link_map::l_addr obtained with it), or nullptr when the object file
    /// cannot be opened/parsed. Pointer stays valid for the process lifetime
    /// (objects() entries are never erased). Must be called with
    /// s_resolver_mutex held.
    NO_INSTRUMENT
    static ObjectFile* ensure_object_loaded(const Dl_info& _info, uintptr_t load_bias);

    /// Resolves callee + caller for the instrumentation hooks. `caller_address`
    /// is the hook's second argument: both GCC and Clang pass the instrumented
    /// function's own return address (`__builtin_return_address(0)`), i.e. the
    /// address just after the call instruction inside the REAL caller. This
    /// steps one byte back into that call instruction (so the line lookup lands
    /// on the call, not on whatever follows it) and resolves both addresses.
    /// Returns false when the callee is filtered / not loggable; on success `out`
    /// points straight into the memoization caches (no string copies — see
    /// ResolvedFrameView for the lifetime guarantee) with `timestamp` left for
    /// the caller to fill.
    NO_INSTRUMENT
    static bool resolve(void* callee_address, void* caller_address, ResolvedFrameView& out);

    /// Resolves callee + caller using both addresses verbatim — no return-address
    /// adjustment. Use this when `caller_address` already points inside the call
    /// instruction. Copies the cached strings into an owning ResolvedFrame and
    /// stamps it with the current time. Names by the innermost function (the
    /// hooks' rule); get_call_stack() uses resolve_physical_frame() instead.
    NO_INSTRUMENT
    static std::optional<ResolvedFrame> resolve_no_unwind(
            void* callee_address, void* caller_address);

    /// Non-owning form of resolve_no_unwind(): the memoized (or, on first
    /// sight, freshly resolved) callee name and caller location are returned as
    /// pointers into the caches. This is the only function that touches the
    /// caches together with resolve_location() below, so s_resolver_mutex is
    /// held exactly there and nowhere up the stack.
    /// Which function names a frame when the address lies inside inlined code.
    /// The hooks name a callee from its ENTRY address, where the innermost
    /// function of DWARF's inline chain is the function itself — BFD's choice,
    /// kept byte for byte. get_call_stack() names a PHYSICAL frame from a return
    /// address inside it, where the innermost function is often a helper
    /// inlined right after the call (a vector's iterator or move constructor,
    /// an ostringstream's constructor); the frame's own function is the
    /// OUTERMOST one of the chain, so that is what names it. `name_of` selects
    /// the rule and with it the name cache (name_cache() for the hooks,
    /// frame_name_cache() for physical frames); the location half is the same.
    enum class NameOf { innermost_function, outermost_function };

    NO_INSTRUMENT
    static bool resolve_no_unwind(void* callee_address, void* caller_address, ResolvedFrameView& out,
                                  NameOf name_of = NameOf::innermost_function);

    /// One frame of get_call_stack(): `return_address` is what backtrace()
    /// reported for the frame — the instruction after the call the frame made —
    /// and `caller_address` the call site that created the frame, already
    /// stepped back into its call instruction. The frame is named after the
    /// OUTERMOST function at `return_address - 1` (NameOf::outermost_function;
    /// the step back keeps a call that ends a function from being attributed to
    /// the function that follows it). Copies the result into an owning frame.
    NO_INSTRUMENT
    static std::optional<ResolvedFrame> resolve_physical_frame(void* return_address, void* caller_address);

    /// The location half of resolve_no_unwind() on its own: fills
    /// `out.caller_filename` / `out.caller_line_number` for `address` (an
    /// instruction address taken verbatim, e.g. a throw site) through the same
    /// memoized lookup call sites use, including its fallback texts. The other
    /// fields of `out` are left untouched. `site_call` says whether the call at
    /// the site returns (see resolve_event_site_location()).
    NO_INSTRUMENT
    static void resolve_location(void* address, ResolvedFrameView& out,
                                 SiteCall site_call = SiteCall::does_not_return);

    /// The innermost function at `address`, the site of a catch: the function
    /// that caught, which is an inlined copy when the handler was inlined.
    /// Named from DWARF only. Null when the address has no DWARF line
    /// information, or the debug information names no function for it (then
    /// nothing is known about inlining there; the symbol table's name would be
    /// the physical function's). Memoized per
    /// address; the pointer stays valid for the process lifetime like the
    /// other cache entries.
    NO_INSTRUMENT
    static const ChainFunction* resolve_innermost_function(void* address);

    /// What DWARF says about the function `callee` being entered through the
    /// hook call that returns to `hook_site`: which chains name it, whether it
    /// may be inlined into itself, and the candidates for its inline host (see
    /// InlineEnterEvidence in frameReconcile.h for why one chain is not
    /// enough). Two chains are read, inside the hook's call instruction and at
    /// the first instruction after it, and searched for the function as the
    /// debug information names it at its entry address (function_at_entry).
    /// Memoized per hook site — a site passes one callee — and valid for the
    /// process lifetime like the other cache entries.
    NO_INSTRUMENT
    static const InlineEnterEvidence* resolve_enter_site(void* hook_site, void* callee);

    /// Which inlined copies the chain entries are that resolve_enter_site()
    /// takes for `callee` at `hook_site` (InlinedCopies in frameReconcile.h):
    /// the same two chains, read with the call sites DWARF records for every
    /// inlined copy. Asked only when a record of the entering function's name
    /// is about to be reclaimed, so it is not part of resolve_enter_site();
    /// memoized per hook site like it.
    NO_INSTRUMENT
    static const InlinedCopies* resolve_inlined_copies(void* hook_site, void* callee);

    /// The dladdr() result for an address plus the containing object's load
    /// bias, both obtained OUTSIDE s_resolver_mutex (dladdr takes glibc's
    /// loader lock — see the lock-order note in resolve_no_unwind()). `valid`
    /// is false when dladdr() failed; the other fields are then unspecified.
    struct AddressInfo {
        Dl_info info {};
        uintptr_t load_bias = 0;
        bool valid = false;
    };

    /// dladdr1(RTLD_DL_LINKMAP) for `address`: the Dl_info and the link_map's
    /// l_addr, read while the map is certainly alive. Never call with
    /// s_resolver_mutex held.
    NO_INSTRUMENT
    static AddressInfo query_address(void* address);

    /// One entry libbacktrace reports for an address: the function containing
    /// it (its DWARF name, a linkage name where DWARF has one) and the source
    /// position. For an address inside inlined code there is one entry per
    /// inlined level, innermost first; `file`/`line` of an entry are the
    /// position inside that function (for all but the innermost: the call site
    /// of the next inner one). Empty strings / line 0 mean "not available".
    struct DwarfEntry {
        std::string function;
        std::string file;
        unsigned int line = 0;
    };

    /// libbacktrace's complete answer for one address, from the DWARF debug
    /// information (`entries`, innermost first; empty when no registered file
    /// describes the address) and from the symbol table (`symbol`, the
    /// function or object symbol containing the address, `symbol_value` its
    /// start; empty when none).
    struct Lookup {
        std::vector<DwarfEntry> entries;
        std::string symbol;
        uintptr_t symbol_value = 0;
    };

private:
    /// Runs backtrace_pcinfo() and backtrace_syminfo() for `address` (a
    /// runtime address inside `object`). Must be called with s_resolver_mutex
    /// held: libbacktrace's lazy per-unit parsing may otherwise run twice.
    NO_INSTRUMENT
    static Lookup look_up(const ObjectFile& object, void* address);

    /// The name of the function containing the address — the innermost or the
    /// outermost of DWARF's inline chain, per `name_of` — chosen as BFD's
    /// bfd_find_nearest_line() chose it (the resolver of releases before
    /// v1.0), so that the printed names stay what they were with libbfd:
    /// the DWARF linkage name when there is one, otherwise the symbol table's
    /// name (which carries the mangled parameter list for a static function,
    /// an anonymous-namespace function or a lambda), unless that only repeats
    /// the DWARF name or adds a clone suffix to it. Empty when nothing names
    /// the address.
    NO_INSTRUMENT
    static std::string function_name_of(const Lookup& lookup, NameOf name_of);

    /// The base name (function_base_name in frameReconcile.h) of the innermost
    /// function at the address, for the frame reconciliation only — it is never
    /// printed. Taken from DWARF whenever DWARF names the function: inside
    /// inlined code the symbol table only knows the inline HOST, and
    /// function_name_of() prefers the symbol table unless DWARF gives a mangled
    /// linkage name, which no C function has and, on GCC, no internal-linkage
    /// C++ function (static, anonymous namespace, lambda) — it would name the
    /// host there. Falls back to function_name_of() (symbol table, then
    /// nothing) when DWARF has no name for the address. Empty when nothing
    /// names it.
    NO_INSTRUMENT
    static std::string innermost_base_name(const Lookup& lookup);

    /// A function by the name the debug information (or, failing that, the
    /// symbol table) reports for it: demangled, with its base name and whether
    /// it was a linkage name; all empty for an empty name. Memoized by that
    /// name in named_function_cache(), because the same few functions appear
    /// in the inline chains of thousands of hook sites and demangling a
    /// template-heavy name costs more than the lookup that produced it. Must
    /// be called with s_resolver_mutex held; the reference stays valid for the
    /// process lifetime.
    NO_INSTRUMENT
    static const ChainFunction& named_function(const std::string& name);

    /// The function whose code starts at the address `lookup` was made for,
    /// as the debug information names it: the outermost DWARF function there
    /// (a linkage name where it has one, else the bare name), the symbol
    /// table's name where DWARF has none. An empty name when nothing names it.
    /// Must be called with s_resolver_mutex held.
    NO_INSTRUMENT
    static const ChainFunction& function_at_entry(const Lookup& lookup);

    /// Names the callee from `address_info`, the dladdr() result for
    /// callee_address (`valid` false when dladdr() failed). `function`
    /// receives the callee for the frame reconciliation (see CachedName): the
    /// function the debug information has at the entry address, where it has
    /// one, else the function of the name that is printed; also for a filtered
    /// callee, for which the function returns nullopt. Left null when nothing
    /// names the callee. Must be called with s_resolver_mutex held; the
    /// dladdr() call itself is made by resolve_no_unwind() OUTSIDE the mutex —
    /// see the lock-order note there.
    NO_INSTRUMENT
    static std::optional<std::string> resolve_function_name(void* callee_address,
                                                            const AddressInfo& address_info,
                                                            NameOf name_of, const ChainFunction*& function);

    /// One memoized callee name: the demangled name (nullopt = filtered / not
    /// loggable) and the function its frame records carry (ChainFunction in
    /// frameReconcile.h, an entry of named_function_cache(), used by the frame
    /// reconciliation), looked up once here so the enter hook never parses a
    /// name on the hot path. It is the function as the DEBUG INFORMATION names
    /// it, which is how inline chains and call sites are named, with its
    /// signature where the debug information has a linkage name. It exists for
    /// a callee Clang's std-library filter drops too: such a frame writes no
    /// line but has a record, and an inlined std function is the inline host
    /// of everything inlined into it. Null when nothing names the callee.
    struct CachedName {
        std::optional<std::string> name;
        const ChainFunction* function = nullptr;
    };

    /// One memoized call-site location: the file (or a fallback text), the line
    /// (none when unknown), the base name of the innermost function containing
    /// the address (empty when unknown; see ResolvedFrameView::caller_function_base)
    /// and that function as the debug information names it (an entry of
    /// named_function_cache()). The last is null when the debug information
    /// names none: the base name is then the symbol table's or the dynamic
    /// symbol's, the physical function, which says nothing about a function
    /// inlined into it at that address.
    struct CachedLocation {
        std::string file;
        std::optional<unsigned int> line;
        std::string function_base;
        const ChainFunction* function = nullptr;
    };

    /// Per-thread front caches of name_cache() and location_cache() for the
    /// hooks' warm path (see frontCache.h): the nodes of the shared maps for
    /// the addresses this thread has seen, found without s_resolver_mutex.
    /// 1024 slots each, 32 KB per thread in TLS, never destroyed.
    /// frame_name_cache() has none: a captured stack is resolved once per
    /// frame, never on a hot path. Defined in callStack.cpp.
    static constexpr std::size_t FRONT_CACHE_SLOTS = 1024;
    static thread_local FrontCache<CachedName, FRONT_CACHE_SLOTS> t_name_front;
    static thread_local FrontCache<CachedLocation, FRONT_CACHE_SLOTS> t_location_front;

    /// Same contract as resolve_function_name(): `address_info` is the caller's
    /// dladdr() result, obtained outside s_resolver_mutex.
    NO_INSTRUMENT
    static CachedLocation resolve_filename_and_line(void* caller_address, const AddressInfo& address_info);

    /// Location of an exception event's site (the interposer's return address
    /// minus one): resolve_filename_and_line() plus a check that the line row
    /// covering the address did not leak across a symbol boundary from the code
    /// before it (GCC 13 at -O2 gives a landing pad's entry no location of its
    /// own — see the definition), with the handler's first statement as the
    /// fallback. A catch site (`site_call` says that its call returns into the
    /// handler) that has no row at all gets the handler's first statement as
    /// well. Must be called with s_resolver_mutex held.
    static CachedLocation resolve_event_site_location(void* address, const AddressInfo& address_info,
                                                      SiteCall site_call);

    /// Reads the innermost function for `address` (see
    /// resolve_innermost_function) — must be called with s_resolver_mutex held;
    /// `address_info` is the address's dladdr() result obtained outside the mutex.
    NO_INSTRUMENT
    static const ChainFunction* read_innermost_function(void* address, const AddressInfo& address_info);

    /// The functions containing `address` as DWARF names them, innermost first,
    /// for resolve_enter_site(): the name libbacktrace reports for each level,
    /// demangled, with its base name and whether it was a linkage name. Levels
    /// DWARF does not name are left out; empty when it names none. `numbers`,
    /// when given, gets one number per function returned that tells which
    /// inlined copy it is: a hash of the call sites DWARF records for the copy
    /// and for every copy around it, outward (InlinedCopies::numbers). 0 for
    /// the outermost function, which is no copy, and where a call site is
    /// missing. `symbol_value`, when given, gets the start address of the
    /// symbol table's function at `address` (0 when it has none). Must be
    /// called with s_resolver_mutex held.
    NO_INSTRUMENT
    static std::vector<const ChainFunction*> read_chain_functions(const ObjectFile& object, void* address,
                                                           std::vector<std::uint64_t>* numbers = nullptr,
                                                           uintptr_t* symbol_value = nullptr);

    NO_INSTRUMENT
    static std::string get_argv0();

    /// Absolute path of the file mapped at `base`, taken from /proc/self/maps
    /// (the kernel records it at mmap time, so it stays valid after chdir()).
    /// nullopt when no file-backed mapping contains `base`.
    NO_INSTRUMENT
    static std::optional<std::string> mapped_object_path(void* base);

    /// Path of the object file described by `symbol_info` to register with
    /// libbacktrace: /proc/self/exe for the main executable, else the mapped
    /// file's absolute path, else dli_fname when it is absolute. Empty when
    /// nothing usable exists — also for a mapping whose file was deleted, and
    /// for the vdso (whose dli_fname is a bare name).
    NO_INSTRUMENT
    static std::string object_file_path(const Dl_info& symbol_info);

    // Static-state accessors. Function-local statics rather than namespace-scope
    // inline statics, deliberately: containers and std::string require DYNAMIC
    // initialization, and initialization order across translation units is
    // unspecified. An instrumented static constructor in a user TU that runs
    // after trace_begin() (so trace_ready is already true) but before this TU's
    // dynamic initializers would reach resolve() through unconstructed maps —
    // UB. Function-local statics are constructed on first use (thread-safely,
    // per C++11 magic statics), closing that window. Same rationale as the
    // g_trace() singleton in trace.cpp. The per-call cost is one
    // already-initialized guard check on paths that already take
    // s_resolver_mutex and do hash lookups — negligible.
    //
    // Each instance is heap-allocated and deliberately LEAKED (never destroyed),
    // again mirroring g_trace(): these caches are first used during tracing,
    // i.e. AFTER trace_begin() registered trace_shutdown via atexit, and exit
    // handlers run in reverse registration order — so with plain function-local
    // statics their destructors would run BEFORE trace_shutdown. In that window
    // shutdown_complete is not yet set, so a worker thread can still be inside
    // resolve() mutating these maps while the exiting thread destroys them — a
    // use-after-free that defeats the documented "torn final line at worst"
    // shutdown guarantee. (Under Clang the map destructors themselves could
    // additionally fire hooks through instrumented COMDAT std internals from a
    // user TU, mid-destruction.) Leaking removes static destruction of resolver
    // state entirely: the kernel reclaims the memory at process exit and LSan
    // treats reachable globals as live (nothing is reported). libbacktrace's
    // own memory comes from mmap and is never freed either, by its design.
    //
    // s_resolver_mutex stays a plain static below: std::mutex has a constexpr
    // constructor, so it is constant-initialized before any code runs — no
    // order hazard.
    NO_INSTRUMENT
    static std::map<void*, ObjectFile>& objects() {
        static auto* instance = new std::map<void*, ObjectFile>();
        return *instance;
    }

    /// Negative cache: base addresses whose object file failed to open/parse.
    /// Without it, every traced call whose callee or caller lands in an
    /// unloadable object (deleted .so, unreadable or truncated file, unparsable
    /// format) would re-run the open and the ELF checks — file I/O per call.
    /// Bounded by the number of distinct loaded objects. Protected by
    /// s_resolver_mutex.
    NO_INSTRUMENT
    static std::unordered_set<void*>& object_load_failed() {
        static auto* instance = new std::unordered_set<void*>();
        return *instance;
    }

    // Memoization caches for fully-resolved per-address results, consulted in
    // resolve_no_unwind() before libbacktrace. objects() remembers which
    // files are registered, but each resolve would still cost dladdr + a
    // DWARF line-table walk + a symbol-table search + __cxa_demangle — per
    // call, repeated in full every time the same function was called again.
    // Memoizing by exact address turns repeat resolutions into one hash lookup.
    // A cached nullopt in name_cache() is meaningful: it records "this callee
    // is filtered / not loggable" (e.g. Clang's std-library filter), making the
    // filter itself a hash hit on repeat calls.
    //
    // Growth is bounded by the program text, not by runtime input: keys are
    // code addresses, so distinct callees ≤ number of instrumented functions
    // and distinct callers ≤ number of call sites in the loaded code — both
    // fixed at link/load time. Typical programs: thousands of entries (hundreds
    // of KB); worst realistic case for very large binaries: a few hundred
    // thousand entries (tens of MB). Staleness caveat: dlclose + dlopen that
    // reuses an address keeps serving the old entry — the same accepted
    // trade-off as objects(). Protected by s_resolver_mutex.
    NO_INSTRUMENT
    static std::unordered_map<void*, CachedName>& name_cache() {
        static auto* instance = new std::unordered_map<void*, CachedName>();
        return *instance;
    }

    /// The names of PHYSICAL frames for get_call_stack(), keyed by the frame's
    /// return address minus one and named by the outermost function there
    /// (NameOf::outermost_function). Kept apart from name_cache(), whose
    /// entries name the innermost function at a callee's entry address: the
    /// two rules answer differently inside inlined code, and the hooks' cache
    /// stays exactly what it was. Bounded by the call sites a captured stack
    /// can contain; leaked and protected by s_resolver_mutex like the others.
    NO_INSTRUMENT
    static std::unordered_map<void*, CachedName>& frame_name_cache() {
        static auto* instance = new std::unordered_map<void*, CachedName>();
        return *instance;
    }

    NO_INSTRUMENT
    static std::unordered_map<void*, CachedLocation>& location_cache() {
        static auto* instance = new std::unordered_map<void*, CachedLocation>();
        return *instance;
    }

    /// The innermost function per address (resolve_innermost_function).
    /// Consulted only when an exception is caught in a frame that has records
    /// at its own level (LOG_EXCEPTIONS), so it stays small. Leaked and
    /// protected by s_resolver_mutex like the other caches.
    NO_INSTRUMENT
    static std::unordered_map<void*, const ChainFunction*>& innermost_function_cache() {
        static auto* instance = new std::unordered_map<void*, const ChainFunction*>();
        return *instance;
    }

    /// What DWARF says at each enter-hook site (resolve_enter_site). Consulted
    /// when a frame is entered whose level equals that of the record on top
    /// (an inlined function, a retry loop), so it is bounded by the hook call
    /// sites of such functions; leaked and protected by s_resolver_mutex like
    /// the other caches. Defined in callStack.cpp, where the value type is
    /// complete.
    NO_INSTRUMENT
    static std::unordered_map<void*, InlineEnterEvidence>& enter_site_cache();

    /// The inlined copies at an enter-hook site (resolve_inlined_copies):
    /// filled only for sites the namesake rule asks about; leaked and
    /// protected by s_resolver_mutex like the other caches.
    NO_INSTRUMENT
    static std::unordered_map<void*, InlinedCopies>& inlined_copies_cache();

    /// The functions named_function() has seen, by the name they were reported
    /// under. Bounded by the number of distinct functions in the inline chains
    /// read at enter-hook sites; leaked and protected by s_resolver_mutex like
    /// the other caches. Defined in callStack.cpp, where the value type is
    /// complete.
    NO_INSTRUMENT
    static std::unordered_map<std::string, ChainFunction>& named_function_cache();

    /// argv[0] as read from /proc/self/cmdline. Lazily initialized on first
    /// resolve (programs that never resolve don't read the file at all).
    NO_INSTRUMENT
    static const std::string& argv0() {
        static const std::string* instance = new std::string(get_argv0());
        return *instance;
    }

    // Protects objects(), the libbacktrace state and every call into it (its
    // lazy per-unit parsing in threaded mode lets two threads both parse and
    // leaks the loser's work), and the memoization caches. Lock-order rule:
    // nothing that takes glibc's loader lock — dladdr() above all — may run
    // while this mutex is held; see resolve_no_unwind() in callStack.cpp for why.
    inline static std::mutex s_resolver_mutex;
};

/**
 * Returns a vector of the ResolvedFrames representing current call-stack.
 *
 * There is no depth limit (room for 1000 frames first, doubled as needed). Throws runtime_error when the
 * call stack cannot be built.
 */
NO_INSTRUMENT
std::vector<std::optional<ResolvedFrame>> get_call_stack();

/// Returns the ResolvedFrame if address resolution succeeds, std::nullopt if fails.
/// `caller_address` is the return address as passed by `__cyg_profile_func_enter`
/// (see addressResolver::resolve).
NO_INSTRUMENT
std::optional<ResolvedFrame> resolve(void* callee_address, void* caller_address);

/// Allocation-free form used by the enter hook: fills `out` with pointers into
/// the resolver's caches (see ResolvedFrameView) instead of copying strings.
/// Returns false when the frame is filtered / not loggable. `caller_address` is
/// the hook's return-address argument; the one-byte step-back into the call
/// instruction happens inside.
NO_INSTRUMENT
bool resolve(void* callee_address, void* caller_address, ResolvedFrameView& out);

/// Resolves the source location of `address` — an instruction address taken
/// verbatim, such as the site of a throw — into `out.caller_filename` /
/// `out.caller_line_number`, exactly as call sites are resolved (memoized,
/// with the same fallback texts). Used for the LOG_EXCEPTIONS event lines.
/// `site_call` is `returns_into_its_handler` for the site of a catch.
NO_INSTRUMENT
void resolve_site(void* address, ResolvedFrameView& out, SiteCall site_call = SiteCall::does_not_return);

/// Demangles an Itanium C++ ABI symbol (a type_info name, a function symbol);
/// returns the input unchanged when it is not a mangled name.
NO_INSTRUMENT
std::string demangle_symbol(const char* mangled);

/// The innermost function at `address` (see
/// addressResolver::resolve_innermost_function), for the frame reconciliation
/// at a catch: the function that caught. Null when nothing is known.
NO_INSTRUMENT
const ChainFunction* innermost_function_at(void* address);

/// What DWARF says about the function `callee` entered through the hook call
/// that returns to `hook_site` (see addressResolver::resolve_enter_site), for
/// the frame reconciliation at the enter of a function that shares its
/// physical frame with the record on top.
NO_INSTRUMENT
const InlineEnterEvidence* inline_evidence_at_enter(void* hook_site, void* callee);

/// Which inlined copies the chain entries taken for `callee` at `hook_site`
/// are (see addressResolver::resolve_inlined_copies), for the frame
/// reconciliation's question whether a record of the entering function's name
/// is its running host.
NO_INSTRUMENT
const InlinedCopies* inlined_copies_at_enter(void* hook_site, void* callee);

} // namespace instrumentation
