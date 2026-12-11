/*
 * Copyright © 2020-2026 Tomasz Augustyn
 * All rights reserved.
 *
 * Project Name: Call Stack Logger
 * GitHub: https://github.com/TomaszAugustyn/call-stack-logger
 * Contact Email: t.augustyn@poczta.fm
 */

#include "callStack.h"
#include "backtraceExtension.h"
#include "frameReconcile.h"
#include "frontCache.h"
#include "prettyTime.h"
#include "stdSymbolFilter.h"
#include "tracerScope.h"

#include <algorithm> // for reverse
#include <backtrace.h>
#include <cstdio> // for fprintf
#include <cstdlib> // for strtoull
#include <cstring>
#include <cxxabi.h> // for __cxa_demangle
#include <dlfcn.h> // for dladdr1
#include <execinfo.h> // for backtrace
#include <fstream>
#include <functional> // for hash
#include <link.h> // for link_map
#include <map>
#include <memory>
#include <stdexcept>
#include <string_view>
#include <unistd.h>

namespace {

// Takes const char* directly to avoid constructing a temporary std::string at each
// call site — all callers pass const char* from libbacktrace/dladdr.
NO_INSTRUMENT
std::string demangle_cxa(const char* mangled) {
    int status;
    std::unique_ptr<char, void (*)(void*)> realname(
            abi::__cxa_demangle(mangled, nullptr, nullptr, &status), &free);
    if (status != 0) {
        return std::string(mangled);
    }

    return realname ? std::string(realname.get()) : "";
}

// is_std_library_symbol() — the Clang-only runtime std-library filter consulted
// by resolve_function_name() — lives in include/stdSymbolFilter.h so its pure
// mangled-name parsing is unit-testable on both compilers.

// Copies a non-owning view into the owning ResolvedFrame the public API
// returns, stamping it with the current time. Only the std::string-returning
// entry points (get_call_stack(), instrumentation::resolve()) pay for these
// copies; the enter hook formats straight from the view.
NO_INSTRUMENT
instrumentation::ResolvedFrame own_frame(const instrumentation::ResolvedFrameView& view) {
    instrumentation::ResolvedFrame frame;
    frame.timestamp = utils::pretty_time();
    frame.callee_address = view.callee_address;
    frame.callee_function_name = *view.callee_function_name;
    frame.caller_filename = *view.caller_filename;
    frame.caller_line_number = view.caller_line_number;
    return frame;
}

// What the kernel appends, in /proc/self/maps, to the path of a mapping whose
// file has been unlinked since it was mapped.
constexpr std::string_view DELETED_MAPPING_SUFFIX = " (deleted)";

// The main executable's file, whatever path it was started by and even if it
// has been replaced on disk since.
constexpr const char* EXECUTABLE_FILE = "/proc/self/exe";

// Columns of a /proc/self/maps line between the address range and the path:
// permissions, offset, device, inode.
constexpr int MAPS_COLUMNS_BEFORE_PATH = 4;

// Every name mangled under the Itanium C++ ABI starts with this; a DWARF name
// that does is a linkage name (DW_AT_linkage_name), not a bare one.
constexpr std::string_view MANGLED_NAME_PREFIX = "_Z";

// What separates a function's name from a compiler clone suffix in the
// symbol table ("foo.cold", "foo.constprop.0", "foo.isra.0").
constexpr char CLONE_SUFFIX_SEPARATOR = '.';

// How the old names of a file's global constructors and destructors start
// ("_GLOBAL__I_<name>", "_GLOBAL__D_<name>"); Clang still names a static
// initializer with a priority so ("_GLOBAL__I_000101").
constexpr std::string_view GLOBAL_CDTOR_NAME_PREFIX = "_GLOBAL_";

// Whether abi::__cxa_demangle reads `name` as the name of a function or an
// object: a C++ name ("_Z...") or the old name of global constructors or
// destructors ("global constructors keyed to <name>"). These are the two
// tests libstdc++'s demangler makes; it reads every other text as the
// mangling of a TYPE.
NO_INSTRUMENT
bool is_mangled_name(const char* name) {
    if (std::strncmp(name, MANGLED_NAME_PREFIX.data(), MANGLED_NAME_PREFIX.size()) == 0) {
        return true;
    }
    if (std::strncmp(name, GLOBAL_CDTOR_NAME_PREFIX.data(), GLOBAL_CDTOR_NAME_PREFIX.size()) != 0) {
        return false;
    }
    // A separator, I or D, and an underscore; each test stops at the end of a
    // shorter name.
    const char* rest = name + GLOBAL_CDTOR_NAME_PREFIX.size();
    return (rest[0] == '.' || rest[0] == '_' || rest[0] == '$') && (rest[1] == 'I' || rest[1] == 'D')
           && rest[2] == '_';
}

// The readable form of a FUNCTION's name, from the debug information, the
// symbol table or the dynamic symbol table: a mangled name (is_mangled_name())
// demangled, every other name as it is. abi::__cxa_demangle reads any other
// text as a TYPE's mangling, so a name that is not mangled but spells one
// came out as that type: a C function f printed "float", one named i "int",
// one named Ss "std::string", and GCC's bare name of a static function f was
// "float" in the frame rules. (demangle_symbol() keeps the full demangler:
// it is given the names of exception types, which are such manglings.)
NO_INSTRUMENT
std::string demangle_function_name(const char* name) {
    if (!is_mangled_name(name)) {
        return std::string(name);
    }
    return demangle_cxa(name);
}

// The texts printed in place of a callee name or a call site when the
// resolver has nothing better; they are part of the trace format (tests and
// the README spell them).
constexpr const char* NO_OBJECT_FOR_CALLEE = "<address to object not found>";
constexpr const char* NO_OBJECT_FOR_CALLER = "<caller address to object not found>";
constexpr const char* UNREADABLE_CALLEE_OBJECT = "<could not open object file>";
constexpr const char* UNREADABLE_CALLER_OBJECT = "<could not open caller object file>";
constexpr const char* UNNAMED_FUNCTION = "<unknown function>";

// A return address points at the instruction AFTER a call. One byte back lies
// inside the call instruction itself, so a call that ends a source line, or a
// function, is attributed to its own line and function, not to whatever
// follows it.
NO_INSTRUMENT
void* inside_call_instruction(const void* return_address) {
    return reinterpret_cast<void*>(reinterpret_cast<uintptr_t>(return_address) - 1);
}

// libbacktrace's error callback. It is called for malformed or unreadable
// files at registration and, per lookup, with errnum -1 when the registered
// files carry no debug information for the address ("no debug info ..."). Both
// are ordinary outcomes for the resolver — the object is negative-cached, the
// address degrades through the documented fallback texts — so nothing is
// printed, exactly as the BFD-based resolver printed nothing on its failures.
NO_INSTRUMENT
void on_backtrace_error(void* /*data*/, const char* /*message*/, int /*errnum*/) noexcept {}

// The callbacks libbacktrace invokes from C. They copy every string before
// returning (the documentation says the buffers may not outlive the callback)
// and catch everything: the copies allocate, and an exception must not unwind
// through libbacktrace's C frames. An allocation failure leaves `failed` set,
// which look_up() turns into "no information", like an address no file knows.

struct PcInfoCollector {
    std::vector<instrumentation::addressResolver::DwarfEntry> entries;
    bool failed = false;
};

NO_INSTRUMENT
int collect_pcinfo(void* data, uintptr_t /*pc*/, const char* file, int line, const char* function) noexcept {
    auto* out = static_cast<PcInfoCollector*>(data);
    try {
        instrumentation::addressResolver::DwarfEntry entry;
        entry.function = function != nullptr ? function : "";
        entry.file = file != nullptr ? file : "";
        entry.line = line > 0 ? static_cast<unsigned int>(line) : 0u;
        out->entries.push_back(std::move(entry));
    } catch (...) {
        out->failed = true;
        return 1; // stop the walk
    }
    return 0;
}

struct SymInfoCollector {
    std::string name;
    uintptr_t value = 0;
    bool failed = false;
};

NO_INSTRUMENT
void collect_syminfo(void* data, uintptr_t /*pc*/, const char* name, uintptr_t value,
                     uintptr_t /*size*/) noexcept {
    auto* out = static_cast<SymInfoCollector*>(data);
    if (name == nullptr) {
        return; // no symbol covers the address
    }
    try {
        out->name = name;
        out->value = value;
    } catch (...) {
        out->failed = true;
    }
}

} // namespace

namespace instrumentation {

// Must be called with s_resolver_mutex already held (locked in resolve()).
addressResolver::ObjectFile* addressResolver::ensure_object_loaded(const Dl_info& _info, uintptr_t load_bias) {
    // Single map lookup on the hot path: find() locates the cached entry, and
    // on a miss the emplace's iterator is reused for the return — no separate
    // count()/at() round trips.
    auto it = objects().find(_info.dli_fbase);
    if (it == objects().end()) {
        // Negative cache: a previous registration attempt for this object
        // already failed. Don't retry the open on every traced call — the
        // failure is sticky for the process lifetime (matching objects(),
        // which is never invalidated).
        if (object_load_failed().count(_info.dli_fbase) != 0) {
            return nullptr;
        }
        // An empty path means no usable file name exists for this object (no
        // mapping found and dladdr() left dli_fname null — e.g. objects the
        // dynamic linker knows no path for). Negative-cache like any other
        // unloadable object.
        const std::string path = object_file_path(_info);
        if (path.empty()) {
            object_load_failed().insert(_info.dli_fbase);
            return nullptr;
        }
        // A state of the object's own (threaded, with libbacktrace's lazy
        // executable discovery disabled — see src/backtraceExtension.c). A
        // state whose file then cannot be registered is lost (libbacktrace
        // cannot free one); the object is negative-cached, so that happens
        // once per object at most.
        backtrace_state* bt = cslg_backtrace_create_state(&on_backtrace_error, nullptr);
        if (bt == nullptr) {
            object_load_failed().insert(_info.dli_fbase);
            return nullptr;
        }
        // Registers the file's symbol table and DWARF data (or those of its
        // separate debug file) with that state at the object's load bias:
        // lookups then take runtime addresses as they are. A file that
        // cannot be read, is not ELF, or is truncated adds nothing and is
        // negative-cached — the open happens lazily at first sight of an
        // address inside the object, possibly long after the load, when the
        // file may have been deleted or replaced (see object_file_path).
        ObjectFile object;
        object.state = bt;
        int has_symtab = 0;
        int has_dwarf = 0;
        int has_own_symtab = 0;
        if (cslg_backtrace_add_file(bt, path.c_str(), load_bias, &on_backtrace_error, nullptr, &has_symtab,
                                    &has_dwarf, &has_own_symtab)
            == 0) {
            object_load_failed().insert(_info.dli_fbase);
            return nullptr;
        }
        object.has_symtab = has_symtab != 0;
        object.has_dwarf = has_dwarf != 0;
        object.has_own_symtab = has_own_symtab != 0;
        // The executable itself with neither a symbol table nor debug
        // information (stripped with `strip --strip-all`, and no separate
        // debug file found through its .gnu_debuglink or build ID): no
        // function in it can be named, so its traced calls leave no lines and
        // the trace file stays empty. Say so once, on stderr like the other
        // warnings, instead of leaving an empty file to puzzle over. Shared
        // libraries without symbols are not reported: system libraries come
        // that way, and their functions are not the ones being traced.
        if (path == EXECUTABLE_FILE && !object.has_dwarf && !object.has_own_symtab) {
            std::fprintf(stderr,
                         "[call-stack-logger] WARNING: the executable has no symbol table and no debug "
                         "information (stripped, and no .debug file found next to it or under "
                         "/usr/lib/debug): no function in it can be named, so its calls are not traced. "
                         "Keep a .gnu_debuglink debug file with a stripped binary (see README).\n");
        }
        it = objects().emplace(_info.dli_fbase, object).first;
    }
    return &it->second;
}

std::string addressResolver::get_argv0() {
    std::string argv0;
    std::ifstream ifs("/proc/self/cmdline");
    std::getline(ifs, argv0, '\0');
    return argv0;
}

std::optional<std::string> addressResolver::mapped_object_path(void* base) {
    // Each /proc/self/maps line reads "start-end perms offset dev inode [path]".
    // The path column is absent for anonymous mappings, is a bracketed
    // pseudo-name for [vdso] / [stack] and friends, and may contain spaces.
    std::ifstream maps("/proc/self/maps");
    std::string line;
    const unsigned long long target = reinterpret_cast<uintptr_t>(base);
    while (std::getline(maps, line)) {
        char* cursor = nullptr;
        const unsigned long long start = std::strtoull(line.c_str(), &cursor, 16);
        if (cursor == line.c_str() || *cursor != '-') {
            continue;
        }
        const char* range_end = cursor + 1;
        const unsigned long long end = std::strtoull(range_end, &cursor, 16);
        if (cursor == range_end || target < start || target >= end) {
            continue;
        }
        // Skip the four fixed columns (perms, offset, dev, inode) to reach the path.
        size_t pos = static_cast<size_t>(cursor - line.c_str());
        for (int column = 0; column < MAPS_COLUMNS_BEFORE_PATH; ++column) {
            pos = line.find_first_not_of(' ', pos);
            if (pos == std::string::npos) {
                return std::nullopt;
            }
            pos = line.find(' ', pos);
            if (pos == std::string::npos) {
                return std::nullopt;
            }
        }
        pos = line.find_first_not_of(' ', pos);
        if (pos == std::string::npos || line[pos] != '/') {
            return std::nullopt;
        }
        return line.substr(pos);
    }
    return std::nullopt;
}

std::string addressResolver::object_file_path(const Dl_info& symbol_info) {
    // The null check is load-bearing: comparing a null const char* against
    // std::string is undefined behavior.
    if (symbol_info.dli_fname != nullptr && symbol_info.dli_fname == argv0()) {
        // dladdr returns argv[0] in dli_fname for symbols contained in
        // the main executable, which is not a valid path if the
        // executable was found by a search of the PATH environment
        // variable; In that case, we actually open /proc/self/exe, which
        // is always the actual executable (even if it was deleted/replaced!)
        // but display the path that /proc/self/exe links to. (libbacktrace
        // resolves the symlink itself when it looks for a separate debug
        // file next to the executable.)
        return EXECUTABLE_FILE;
    }
    // For every other object dli_fname is the string the dynamic linker loaded
    // it by, verbatim — for dlopen("./plugin.so") that is the relative string.
    // This runs at FIRST SIGHT of an address inside the object, which can be
    // long after the dlopen and after the program chdir()ed: the relative path
    // then names an unrelated file (symbol names and lines come from the wrong
    // object) or nothing ("<could not open object file>" for every frame).
    // The kernel records the absolute path of each file-backed mapping at mmap
    // time, so the mapping containing dli_fbase is the reliable source.
    if (std::optional<std::string> mapped = mapped_object_path(symbol_info.dli_fbase)) {
        // The kernel appends DELETED_MAPPING_SUFFIX to the path of a mapping
        // whose file was unlinked after it was mapped. No file can be trusted
        // for such an object: the old path may now hold a rebuilt or unrelated
        // file, and anyone who can write to the directory can create a file
        // under the suffixed name too. The object is negative-cached instead —
        // honest, unlike reading whatever file now sits there.
        const std::string_view path(*mapped);
        if (path.size() >= DELETED_MAPPING_SUFFIX.size()
            && path.substr(path.size() - DELETED_MAPPING_SUFFIX.size()) == DELETED_MAPPING_SUFFIX) {
            return std::string();
        }
        return *mapped;
    }
    // No file-backed mapping contains the object (the vdso, whose [vdso]
    // mapping has no file; or /proc is not mounted). dli_fname is used only
    // when it is absolute: for the vdso it is "linux-vdso.so.1", which an
    // open() would look up in the CURRENT directory, where any file of that
    // name would be read as the vdso's symbols and lines.
    if (symbol_info.dli_fname != nullptr && symbol_info.dli_fname[0] == '/') {
        return std::string(symbol_info.dli_fname);
    }
    return std::string();
}

addressResolver::AddressInfo addressResolver::query_address(void* address) {
    AddressInfo result;
    link_map* map = nullptr;
    // dladdr1 with RTLD_DL_LINKMAP is dladdr plus the object's link_map, whose
    // l_addr is the load bias libbacktrace needs (dli_fbase is the map start,
    // which differs from the bias for a non-PIE executable). The bias is read
    // here, while the loader's lock has just been released and the map is
    // certainly alive — not later under s_resolver_mutex.
    if (dladdr1(address, &result.info, reinterpret_cast<void**>(&map), RTLD_DL_LINKMAP) == 0
        || result.info.dli_fbase == nullptr) {
        return result;
    }
    result.load_bias = map != nullptr ? static_cast<uintptr_t>(map->l_addr) : 0;
    result.valid = true;
    return result;
}

addressResolver::Lookup addressResolver::look_up(const ObjectFile& object, void* address) {
    Lookup lookup;
    backtrace_state* bt = object.state;
    const uintptr_t pc = reinterpret_cast<uintptr_t>(address);
    if (object.has_dwarf) {
        // One callback per function containing the address (several when it
        // lies inside inlined code, innermost first); with no debug
        // information for the address the callback reports null names and
        // line 0, and an error ("no debug info", errnum -1) is not a failure.
        PcInfoCollector pcinfo;
        backtrace_pcinfo(bt, pc, &collect_pcinfo, &on_backtrace_error, &pcinfo);
        if (!pcinfo.failed) {
            lookup.entries = std::move(pcinfo.entries);
        }
        // A single all-empty entry is what libbacktrace reports when nothing
        // describes the address; keep "no entries" for that.
        if (lookup.entries.size() == 1 && lookup.entries.front().function.empty()
            && lookup.entries.front().file.empty() && lookup.entries.front().line == 0) {
            lookup.entries.clear();
        }
    }
    if (object.has_symtab) {
        // The function or object symbol whose [value, value + size) contains
        // the address, from .symtab (or .dynsym when the file has no .symtab).
        SymInfoCollector syminfo;
        backtrace_syminfo(bt, pc, &collect_syminfo, &on_backtrace_error, &syminfo);
        if (!syminfo.failed) {
            lookup.symbol = std::move(syminfo.name);
            lookup.symbol_value = syminfo.value;
        }
    }
    return lookup;
}

std::string addressResolver::function_name_of(const Lookup& lookup, NameOf name_of) {
    // BFD's bfd_find_nearest_line() chose the name like this: a DWARF linkage
    // name (DW_AT_linkage_name, a mangled "_Z..." name) was final; otherwise
    // it looked the address up in the symbol table and preferred that name,
    // which for a static function, an anonymous-namespace function or a lambda
    // compiled by GCC is the mangled name with the parameter list ("_ZL14..."),
    // where DWARF only has the bare "file_static_func" — the trace shows
    // "file_static_func(int)" because of it. For languages without name
    // mangling (C) BFD took the DWARF name as it was; the symbol table then
    // either repeats it or adds a clone suffix ("foo.cold", "foo.constprop.0"),
    // which is the one case where the symbol table loses here.
    //
    // Which DWARF function enters the rule depends on what the address is:
    // the innermost of the inline chain for a callee's entry address (the
    // hooks; BFD's choice), the outermost for a return address inside a
    // physical frame (get_call_stack(); see NameOf). The symbol table's answer
    // is the same containing symbol either way.
    const bool outermost = name_of == NameOf::outermost_function;
    const std::string& dwarf = lookup.entries.empty()
            ? std::string()
            : (outermost ? lookup.entries.back().function : lookup.entries.front().function);
    if (!dwarf.empty() && dwarf.compare(0, MANGLED_NAME_PREFIX.size(), MANGLED_NAME_PREFIX) == 0) {
        return dwarf;
    }
    if (lookup.symbol.empty()) {
        return dwarf;
    }
    if (!dwarf.empty() && lookup.symbol.compare(0, dwarf.size(), dwarf) == 0
        && (lookup.symbol.size() == dwarf.size() || lookup.symbol[dwarf.size()] == CLONE_SUFFIX_SEPARATOR)) {
        return dwarf;
    }
    return lookup.symbol;
}

std::string addressResolver::innermost_base_name(const Lookup& lookup) {
    // libbfd answered with the inlined function's own DWARF name as well, but
    // only from its second lookup inside that function on: the first one
    // returned the host's symbol and the reply was then cached in its DWARF
    // tables. The enter hook of an inlined function always looked its inline
    // chain up first, so the call sites inside it got the DWARF name. Taking
    // the DWARF name every time keeps that answer without the history.
    const std::string& dwarf = lookup.entries.empty() ? std::string() : lookup.entries.front().function;
    const std::string name = dwarf.empty() ? function_name_of(lookup, NameOf::innermost_function) : dwarf;
    if (name.empty()) {
        return std::string();
    }
    return std::string(function_base_name(demangle_function_name(name.c_str())));
}

std::unordered_map<std::string, ChainFunction>& addressResolver::named_function_cache() {
    static auto* instance = new std::unordered_map<std::string, ChainFunction>();
    return *instance;
}

const ChainFunction& addressResolver::named_function(const std::string& name) {
    auto it = named_function_cache().find(name);
    if (it == named_function_cache().end()) {
        ChainFunction function;
        if (!name.empty()) {
            function.mangled = name.compare(0, MANGLED_NAME_PREFIX.size(), MANGLED_NAME_PREFIX) == 0;
            function.name = demangle_function_name(name.c_str());
            function.base = std::string(function_base_name(function.name));
        }
        it = named_function_cache().emplace(name, std::move(function)).first;
    }
    return it->second;
}

const ChainFunction& addressResolver::function_at_entry(const Lookup& lookup) {
    // The function whose code starts at an address is the OUTERMOST one the
    // debug information reports there. The name is the one an inline chain
    // has for a copy of the same function (both lead to one DWARF entry), so
    // the two compare without any knowledge of how the symbol table spells it.
    if (!lookup.entries.empty() && !lookup.entries.back().function.empty()) {
        return named_function(lookup.entries.back().function);
    }
    return named_function(lookup.symbol);
}

std::optional<std::string> addressResolver::resolve_function_name(void* address, const AddressInfo& address_info,
                                                                  NameOf name_of,
                                                                  const ChainFunction*& function) {
    // An invalid address_info means dladdr() failed for this address (its
    // Dl_info contents are undefined then).
    if (!address_info.valid) {
        return NO_OBJECT_FOR_CALLEE;
    }
    const Dl_info& info = address_info.info;
    // dli_sname is null for every callee without a dynamic symbol: static
    // functions, anonymous-namespace functions, lambdas (their operator()),
    // local classes. That is NOT a reason to drop the frame — the symbol
    // table / DWARF lookup below names such functions fine, and the
    // per-address name cache makes the extra work a one-time cost per callee.
    // The frame is dropped only when nothing has a name for it (the nullopt
    // returns below).

#ifdef __clang__
    // Runtime std library filter (Clang only). GCC excludes std library functions at
    // compile time via -finstrument-functions-exclude-file-list, so this is not needed.
    // See is_std_library_symbol() docstring for full explanation.
    if (info.dli_sname != nullptr && is_std_library_symbol(info.dli_sname)) {
        // No line for this frame, but its record keeps its function: an
        // inlined std function is the inline host of whatever is inlined into
        // it, and the frame reconciliation finds a host's record by that. The
        // dynamic symbol is the linkage name Clang's DWARF has as well.
        function = &named_function(info.dli_sname);
        return std::nullopt;
    }
#endif

    const ObjectFile* object = ensure_object_loaded(info, address_info.load_bias);
    if (object == nullptr) {
        return UNREADABLE_CALLEE_OBJECT;
    }

    const Lookup lookup = look_up(*object, address);
    const std::string name = function_name_of(lookup, name_of);
    // For the frame reconciliation the callee is the function the debug
    // information has where this code starts (the outermost one it reports at
    // the entry address), because inline chains and call sites are named from
    // the debug information too. Its name differs from the printed one for a
    // GCC function with internal linkage, whose printed name comes from the
    // symbol table: "void run<int>(int)" there, "run<int>" in DWARF, and for a
    // template called with a lambda the two spell the lambda differently.
    // Where the debug information has no function here, the printed name's is
    // the function. Only the hooks' frames are reconciled.
    if (name_of == NameOf::innermost_function && !lookup.entries.empty()
        && !lookup.entries.back().function.empty()) {
        function = &named_function(lookup.entries.back().function);
    } else if (!name.empty()) {
        function = &named_function(name);
    }
    if (name.empty()) {
        // Neither the debug information nor the symbol table of the file
        // names this address. With a dynamic symbol we can still name the
        // frame; without one there is no name from any source, so the frame is
        // not loggable (a bare line would say nothing).
        if (info.dli_sname == nullptr) {
            return std::nullopt;
        }
        if (function == nullptr) {
            function = &named_function(info.dli_sname);
        }
        return demangle_function_name(info.dli_sname);
    }
#ifdef __clang__
    // Re-apply the std-library filter to the resolved name: the dladdr check
    // above only sees dli_sname, which can be null (no dynamic symbol —
    // internal-linkage std instantiations and std-internal lambdas) or a
    // different, nearest-exported symbol than the precise symbol table entry
    // found here. Either way a std-library frame could slip past the first
    // check and get logged. Cold path only: this runs once per address, after
    // which the cached nullopt makes repeats a hash hit.
    if (is_std_library_symbol(name.c_str())) {
        // Not logged, but `function` is set for the frame reconciliation, like
        // that of the frames the first check filters.
        return std::nullopt;
    }
#endif
    auto demangled = demangle_function_name(name.c_str());
    return demangled.empty() ? std::nullopt : std::make_optional(demangled);
}

addressResolver::CachedLocation addressResolver::resolve_filename_and_line(void* address,
                                                                           const AddressInfo& address_info) {
    CachedLocation location;
    // An invalid address_info means dladdr() failed for the caller address (see
    // resolve_function_name()).
    if (!address_info.valid) {
        location.file = NO_OBJECT_FOR_CALLER;
        return location;
    }
    const Dl_info& info = address_info.info;
    // The dynamic symbol names the containing function when nothing better turns
    // up below (a stripped object); the symbol table / DWARF answer replaces it.
    if (info.dli_sname != nullptr) {
        location.function_base = std::string(function_base_name(demangle_function_name(info.dli_sname)));
    }

    const ObjectFile* object = ensure_object_loaded(info, address_info.load_bias);
    if (object == nullptr) {
        location.file = UNREADABLE_CALLER_OBJECT;
        return location;
    }

    const Lookup lookup = look_up(*object, address);
    // The innermost function containing the address, as the printed fallback
    // text names it (see function_name_of) ...
    const std::string function = function_name_of(lookup, NameOf::innermost_function);
    // ... and, for the frame reconciliation, as DWARF names it: inside an
    // inlined function the call site's direct parent is that function, which
    // the symbol table cannot name (see innermost_base_name).
    const std::string base = innermost_base_name(lookup);
    if (!base.empty()) {
        location.function_base = base;
        // innermost_base_name() falls back to the symbol table where DWARF
        // names no function. That name is good for a text, and it is the
        // physical function's: the reconciliation must not take it for the
        // direct parent of a call (see ResolvedFrameView). So the function
        // itself is handed on only where DWARF names it.
        if (!lookup.entries.empty() && !lookup.entries.front().function.empty()) {
            location.function = &named_function(lookup.entries.front().function);
        }
    }
    // A DWARF position needs both a file and a line: libbacktrace reports the
    // compilation unit's file with line 0 for an address no line row covers,
    // and BFD's "success" could carry an empty file with line 0 (DWARF's "no
    // source line" sentinel, observed for libc frames of optimized binaries,
    // which used to render as "(called from: :0)"). Such frames degrade
    // through the same fallbacks as an address without debug information: the
    // function name with ":???", then "<unknown function>".
    if (!lookup.entries.empty()) {
        const DwarfEntry& innermost = lookup.entries.front();
        if (!innermost.file.empty() && innermost.line != 0) {
            location.file = innermost.file;
            location.line = innermost.line;
            return location;
        }
    }
    if (!function.empty()) {
        location.file = demangle_function_name(function.c_str());
        return location;
    }
    // Nothing in the file describes the address (typical for stripped objects:
    // no symbol table, no DWARF). The dynamic symbol, when there is one, is
    // the last source of a name.
    if (info.dli_sname != nullptr) {
        location.file = demangle_function_name(info.dli_sname);
        return location;
    }
    location.file = UNNAMED_FUNCTION;
    return location;
}

thread_local FrontCache<addressResolver::CachedName, addressResolver::FRONT_CACHE_SLOTS>
        addressResolver::t_name_front;
thread_local FrontCache<addressResolver::CachedLocation, addressResolver::FRONT_CACHE_SLOTS>
        addressResolver::t_location_front;

bool addressResolver::resolve_no_unwind(void* callee_address, void* caller_address, ResolvedFrameView& out,
                                        NameOf name_of) {
    // The hooks' names and the physical frames' names live in separate caches
    // (see frame_name_cache); the hooks take the first branch on every call.
    const bool hooks = name_of == NameOf::innermost_function;
    std::unordered_map<void*, CachedName>& names = hooks ? name_cache() : frame_name_cache();

    // Warm path, no mutex: the hooks' front caches (see frontCache.h) hold the
    // nodes of the shared maps for the addresses this thread has seen. A
    // cached nullopt name means "filtered / not loggable" and is honored as
    // such, before the call site is even looked at.
    const CachedName* name = hooks ? t_name_front.find(callee_address) : nullptr;
    const CachedLocation* location = hooks ? t_location_front.find(caller_address) : nullptr;
    if (name != nullptr && !name->name) {
        out.callee_function = name->function;
        return false;
    }
    if (name == nullptr || location == nullptr) {
        // The shared maps, under the lock. The lock covers ALL libbacktrace
        // operations: the states' creation, every registration and every
        // lookup (libbacktrace parses a compilation unit's line table lazily
        // on first use and, in threaded mode, lets two threads both parse it,
        // keeping one copy and leaking the other). It also protects the
        // memoization maps. Timestamping and formatting happen in the callers,
        // after the lock is released, so the global serialization window every
        // traced call shares stays as small as the lookups themselves.
        //
        // The maps hand their values out as pointers into their nodes: valid
        // for the process lifetime and safe to read after the lock is dropped
        // (node-based maps, entries never erased or modified, containers
        // leaked — see ResolvedFrameView in types.h). That is also what lets
        // the front caches remember them.
        std::lock_guard<std::mutex> lock(s_resolver_mutex);
        if (name == nullptr) {
            auto name_it = names.find(callee_address);
            if (name_it != names.end()) {
                name = &name_it->second;
                if (hooks) {
                    t_name_front.store(callee_address, name);
                }
                if (!name->name) {
                    out.callee_function = name->function;
                    return false;
                }
            }
        }
        if (location == nullptr) {
            auto loc_it = location_cache().find(caller_address);
            if (loc_it != location_cache().end()) {
                location = &loc_it->second;
                if (hooks) {
                    t_location_front.store(caller_address, location);
                }
            }
        }
    }

    if (name == nullptr || location == nullptr) {
        // Cold path: first sight of the callee and/or the call site.
        //
        // dladdr() runs OUTSIDE s_resolver_mutex, deliberately. glibc's _dl_addr
        // takes the loader lock (dl_load_lock), and dlopen() holds that same lock
        // while it runs the loaded object's constructors. The static initializer
        // of an instrumented plugin fires the enter hook on the dlopen() thread
        // with the loader lock held, and that hook takes s_resolver_mutex. A
        // resolver that called dladdr() with s_resolver_mutex held could
        // therefore deadlock against it:
        //   thread A: s_resolver_mutex held -> dladdr() waits for dl_load_lock
        //   thread B: dl_load_lock held     -> enter hook waits for s_resolver_mutex
        // (reproduced with a plugin dlopen()ed while another thread traced not-yet-
        // cached addresses; pinned by DlopenConstructorTest). dladdr() is thread-safe
        // on its own; only libbacktrace and the caches need the mutex. On failure
        // the Dl_info contents are undefined, so a failed lookup is passed on as
        // an invalid AddressInfo.
        AddressInfo callee_info;
        AddressInfo caller_info;
        if (name == nullptr) {
            callee_info = query_address(callee_address);
        }
        if (location == nullptr) {
            caller_info = query_address(caller_address);
        }

        std::lock_guard<std::mutex> lock(s_resolver_mutex);
        // Another thread may have resolved the same address while the mutex was
        // released; find-or-emplace keeps exactly one entry per address either way,
        // and on a miss the freshly resolved value moves straight into the map.
        if (name == nullptr) {
            auto name_it = names.find(callee_address);
            if (name_it == names.end()) {
                CachedName resolved;
                resolved.name =
                        resolve_function_name(callee_address, callee_info, name_of, resolved.function);
                name_it = names.emplace(callee_address, std::move(resolved)).first;
            }
            name = &name_it->second;
            if (hooks) {
                t_name_front.store(callee_address, name);
            }
            if (!name->name) {
                out.callee_function = name->function;
                return false;
            }
        }
        if (location == nullptr) {
            auto loc_it = location_cache().find(caller_address);
            if (loc_it == location_cache().end()) {
                loc_it = location_cache()
                                 .emplace(caller_address,
                                          resolve_filename_and_line(caller_address, caller_info))
                                 .first;
            }
            location = &loc_it->second;
            if (hooks) {
                t_location_front.store(caller_address, location);
            }
        }
    }

    out.callee_function_name = &name->name.value();
    out.callee_function = name->function;
    out.caller_filename = &location->file;
    out.caller_line_number = location->line;
    out.caller_function_base = &location->function_base;
    out.caller_function = location->function;
#ifdef LOG_ADDR
    out.callee_address = std::make_optional(callee_address);
#endif
    return true;
}

void addressResolver::resolve_location(void* address, ResolvedFrameView& out, SiteCall site_call) {
    // Same two-phase shape as resolve_no_unwind(): the cache is consulted under
    // s_resolver_mutex, and on a miss dladdr() runs with the mutex RELEASED (it
    // takes glibc's loader lock — see the lock-order rule in resolve_no_unwind)
    // before the lookup and the insertion re-take it.
    {
        std::lock_guard<std::mutex> lock(s_resolver_mutex);
        auto loc_it = location_cache().find(address);
        if (loc_it != location_cache().end()) {
            out.caller_filename = &loc_it->second.file;
            out.caller_line_number = loc_it->second.line;
            out.caller_function_base = &loc_it->second.function_base;
            out.caller_function = loc_it->second.function;
            return;
        }
    }
    const AddressInfo address_info = query_address(address);
    std::lock_guard<std::mutex> lock(s_resolver_mutex);
    auto loc_it = location_cache().find(address);
    if (loc_it == location_cache().end()) {
        loc_it = location_cache()
                         .emplace(address, resolve_event_site_location(address, address_info, site_call))
                         .first;
    }
    out.caller_filename = &loc_it->second.file;
    out.caller_line_number = loc_it->second.line;
    out.caller_function_base = &loc_it->second.function_base;
    out.caller_function = loc_it->second.function;
}

namespace {

// One line-table answer for an address, for comparing rows.
struct LineRow {
    std::string file;
    unsigned int line = 0;

    NO_INSTRUMENT bool same_as(const LineRow& other) const {
        return line != 0 && line == other.line && !file.empty() && file == other.file;
    }
};

// The row covering `address`: the innermost entry's position.
NO_INSTRUMENT
LineRow line_row_at(const addressResolver::Lookup& lookup) {
    LineRow row;
    if (!lookup.entries.empty()) {
        row.file = lookup.entries.front().file;
        row.line = lookup.entries.front().line;
    }
    return row;
}

// The row at `address` resolved to its OUTERMOST inline frame: when the address
// lies inside code inlined from elsewhere, the line where the enclosing
// function called it (the last entry of the chain that has a position).
NO_INSTRUMENT
LineRow outermost_line_row_at(const addressResolver::Lookup& lookup) {
    LineRow row = line_row_at(lookup);
    if (row.line == 0) {
        return row;
    }
    for (const addressResolver::DwarfEntry& entry : lookup.entries) {
        if (!entry.file.empty() && entry.line != 0) {
            row.file = entry.file;
            row.line = entry.line;
        }
    }
    return row;
}

} // namespace

addressResolver::CachedLocation addressResolver::resolve_event_site_location(void* address,
                                                                             const AddressInfo& address_info,
                                                                             SiteCall site_call) {
    CachedLocation location = resolve_filename_and_line(address, address_info);
    if (!address_info.valid) {
        return location;
    }
    if (!location.line) {
        // A catch site without any row. The entry of a landing pad that has no
        // location of its own (see below) is covered by the row of the code
        // before it, and where nothing of its compilation unit lies before it,
        // by none: the pad of the first function of a source file that has
        // unlikely code, which the linker puts in front of the unit's other
        // code. The site would read "function:???". The call at a catch site
        // returns into its handler, so the next instruction is the handler's
        // first statement, the place the case below falls back to as well.
        // (The other events' calls do not return, and what follows one of them
        // is some other code; their sites are left as they are.)
        // Until the rows that discarded sections leave behind were dropped,
        // such a row, which libbacktrace put at the start of the file's image,
        // was "the row before" for every address of a unit that had one, and
        // the case below handled this pad by accident.
        if (site_call != SiteCall::returns_into_its_handler) {
            return location;
        }
        const ObjectFile* object = ensure_object_loaded(address_info.info, address_info.load_bias);
        if (object == nullptr) {
            return location;
        }
        const LineRow after_call = outermost_line_row_at(
                look_up(*object, reinterpret_cast<void*>(reinterpret_cast<uintptr_t>(address) + 1)));
        if (after_call.line != 0) {
            location.file = after_call.file;
            location.line = after_call.line;
        }
        return location;
    }
    // GCC 13 at -O2 gives the entry of a landing pad no location of its own.
    // The pad is the first thing in the function's cold partition, and the line
    // row of whatever precedes it in .text.unlikely — another function's code —
    // covers its `call __cxa_begin_catch`, so the catch site reads as some line
    // of that other function (the throw line of exc_rec for the catch in
    // exc_rec_catcher of the test driver; GCC 16 and Clang give the entry the
    // catch clause's line). The line table cannot say where a row starts, but
    // the symbol table can bound it: a row that already covers the byte before
    // the containing symbol's first byte belongs to the code before the symbol.
    // The site is then taken from the first instruction after the call — the
    // handler's first statement, resolved to its outermost inline frame — or
    // reported without a line when that one leaks too.
    const ObjectFile* object = ensure_object_loaded(address_info.info, address_info.load_bias);
    if (object == nullptr || !object->has_symtab) {
        return location;
    }
    // The containing symbol: the function (or object) symbol whose range holds
    // the address, and its first byte.
    const Lookup at_site_lookup = look_up(*object, address);
    // (A symbol at address 0 has no byte before it to compare with.)
    if (at_site_lookup.symbol.empty() || at_site_lookup.symbol_value == 0) {
        return location;
    }
    const uintptr_t symbol_start = at_site_lookup.symbol_value;
    const LineRow at_site = line_row_at(at_site_lookup);
    if (!at_site.same_as(line_row_at(look_up(*object, reinterpret_cast<void*>(symbol_start))))
        || !at_site.same_as(line_row_at(look_up(*object, reinterpret_cast<void*>(symbol_start - 1))))) {
        return location;
    }
    // `address` lies inside the call (the interposer's return address minus
    // one), so one byte further is the instruction the call returns to.
    const LineRow after_call = outermost_line_row_at(
            look_up(*object, reinterpret_cast<void*>(reinterpret_cast<uintptr_t>(address) + 1)));
    if (after_call.line == 0 || after_call.same_as(at_site)) {
        location.line.reset();
        return location;
    }
    location.file = after_call.file;
    location.line = after_call.line;
    return location;
}

const ChainFunction* addressResolver::read_innermost_function(void* address,
                                                              const AddressInfo& address_info) {
    if (!address_info.valid) {
        return nullptr;
    }
    const ObjectFile* object = ensure_object_loaded(address_info.info, address_info.load_bias);
    if (object == nullptr) {
        return nullptr;
    }
    const Lookup lookup = look_up(*object, address);
    // Without a DWARF location there is no DWARF inline information either:
    // null tells the caller that nothing is known, which it treats as "no
    // inlining" only where that is provably safe.
    if (lookup.entries.empty() || lookup.entries.front().file.empty() || lookup.entries.front().line == 0) {
        return nullptr;
    }
    // Only on the debug information's word. Where it has a line for the
    // address and names no function (the line table is in the program and the
    // functions' entries are not: -gsplit-dwarf, Clang's
    // -gline-directives-only), the one name left is the symbol table's, and
    // the symbol table knows the PHYSICAL function alone, whatever is inlined
    // into it at that place. Taken for the function that caught, it made the
    // catch reclaim the record of a catcher that was inlined into that
    // function and went on running. Nothing is known then, as with no
    // location at all.
    const std::string& dwarf = lookup.entries.front().function;
    if (dwarf.empty()) {
        return nullptr;
    }
    const ChainFunction& function = named_function(dwarf);
    return function.base.empty() ? nullptr : &function;
}

const ChainFunction* addressResolver::resolve_innermost_function(void* address) {
    // Same two-phase shape as resolve_no_unwind(): cache under s_resolver_mutex,
    // dladdr() with the mutex released, lookup and insertion under it again.
    {
        std::lock_guard<std::mutex> lock(s_resolver_mutex);
        auto it = innermost_function_cache().find(address);
        if (it != innermost_function_cache().end()) {
            return it->second;
        }
    }
    const AddressInfo address_info = query_address(address);
    std::lock_guard<std::mutex> lock(s_resolver_mutex);
    auto it = innermost_function_cache().find(address);
    if (it == innermost_function_cache().end()) {
        it = innermost_function_cache()
                     .emplace(address, read_innermost_function(address, address_info))
                     .first;
    }
    return it->second;
}

std::vector<const ChainFunction*> addressResolver::read_chain_functions(const ObjectFile& object,
                                                                        void* address,
                                                                        std::vector<std::uint64_t>* numbers,
                                                                        uintptr_t* symbol_value) {
    // Pointers into named_function_cache(), whose entries never move.
    std::vector<const ChainFunction*> chain;
    const Lookup lookup = look_up(object, address);
    if (symbol_value != nullptr) {
        *symbol_value = lookup.symbol_value;
    }
    const std::vector<DwarfEntry>& entries = lookup.entries;
    if (numbers == nullptr) {
        for (const DwarfEntry& entry : entries) {
            if (!entry.function.empty()) {
                chain.push_back(&named_function(entry.function));
            }
        }
        return chain;
    }
    numbers->clear();
    // libbacktrace reports with each entry but the innermost the place where
    // the entry BEFORE it was called (DW_AT_call_file and DW_AT_call_line of
    // that inlined copy), which is the same for every address inside the copy.
    // Walking from the outermost entry inwards, `outward` is a hash of those
    // places from the current entry's own call site out to the physical
    // function: what tells this copy from every other one in the frame.
    std::uint64_t outward = 0;
    bool known = true;
    for (std::size_t i = entries.size(); i-- > 0;) {
        const DwarfEntry& entry = entries[i];
        if (!entry.function.empty()) {
            chain.push_back(&named_function(entry.function));
            const bool is_copy = i + 1 < entries.size();
            // 0 means "not known", so a hash that happens to be 0 becomes 1.
            numbers->push_back(!is_copy || !known ? 0 : outward != 0 ? outward : 1);
        }
        if (entry.file.empty() || entry.line == 0) {
            known = false;
        } else {
            // The mixing step of boost::hash_combine, widened to 64 bits.
            const auto mix = [&outward](std::uint64_t value) {
                outward ^= value + 0x9e3779b97f4a7c15ULL + (outward << 6) + (outward >> 2);
            };
            mix(std::hash<std::string>{}(entry.file));
            mix(entry.line);
        }
    }
    std::reverse(chain.begin(), chain.end());
    std::reverse(numbers->begin(), numbers->end());
    return chain;
}

std::unordered_map<void*, InlineEnterEvidence>& addressResolver::enter_site_cache() {
    static auto* instance = new std::unordered_map<void*, InlineEnterEvidence>();
    return *instance;
}

const InlineEnterEvidence* addressResolver::resolve_enter_site(void* hook_site, void* callee) {
    // Same two-phase shape as resolve_no_unwind(): cache under s_resolver_mutex,
    // dladdr() with the mutex released, lookups and insertion under it again.
    {
        std::lock_guard<std::mutex> lock(s_resolver_mutex);
        auto it = enter_site_cache().find(hook_site);
        if (it != enter_site_cache().end()) {
            return &it->second;
        }
    }
    // The site's object comes from the address inside the call: the first
    // instruction after it is the next byte and lies in the same function. The
    // callee may live in another object (an inline function whose address
    // resolves to the executable's copy while a plugin's copy is running).
    void* const inside_call = inside_call_instruction(hook_site);
    const AddressInfo site_info = query_address(inside_call);
    const AddressInfo callee_info = query_address(callee);
    std::lock_guard<std::mutex> lock(s_resolver_mutex);
    auto it = enter_site_cache().find(hook_site);
    if (it == enter_site_cache().end()) {
        InlineEnterEvidence evidence;
        // objects() never moves or erases an entry, so both pointers stay valid.
        const ObjectFile* site_object = nullptr;
        const ObjectFile* callee_object = nullptr;
        if (site_info.valid && callee_info.valid) {
            site_object = ensure_object_loaded(site_info.info, site_info.load_bias);
            callee_object = ensure_object_loaded(callee_info.info, callee_info.load_bias);
        }
        if (site_object != nullptr && callee_object != nullptr) {
            const Lookup at_entry = look_up(*callee_object, callee);
            const ChainFunction& function = function_at_entry(at_entry);
            uintptr_t function_at_call = 0;
            add_inline_reading(evidence,
                               read_chain_functions(*site_object, inside_call, nullptr, &function_at_call),
                               function);
            add_inline_reading(evidence, read_chain_functions(*site_object, hook_site), function);
            // The symbol table's function at the hook call starts at the
            // callee: the call stands in the entering function's own code.
            evidence.hook_call_in_function =
                    function_at_call != 0 && function_at_call == reinterpret_cast<uintptr_t>(callee);
        }
        it = enter_site_cache().emplace(hook_site, std::move(evidence)).first;
    }
    return &it->second;
}

std::unordered_map<void*, InlinedCopies>& addressResolver::inlined_copies_cache() {
    static auto* instance = new std::unordered_map<void*, InlinedCopies>();
    return *instance;
}

const InlinedCopies* addressResolver::resolve_inlined_copies(void* hook_site, void* callee) {
    // The shape of resolve_enter_site(), and its two chains.
    {
        std::lock_guard<std::mutex> lock(s_resolver_mutex);
        auto it = inlined_copies_cache().find(hook_site);
        if (it != inlined_copies_cache().end()) {
            return &it->second;
        }
    }
    void* const inside_call = inside_call_instruction(hook_site);
    const AddressInfo site_info = query_address(inside_call);
    const AddressInfo callee_info = query_address(callee);
    std::lock_guard<std::mutex> lock(s_resolver_mutex);
    auto it = inlined_copies_cache().find(hook_site);
    if (it == inlined_copies_cache().end()) {
        InlinedCopies copies;
        const ObjectFile* site_object = nullptr;
        const ObjectFile* callee_object = nullptr;
        if (site_info.valid && callee_info.valid) {
            site_object = ensure_object_loaded(site_info.info, site_info.load_bias);
            callee_object = ensure_object_loaded(callee_info.info, callee_info.load_bias);
        }
        if (site_object != nullptr && callee_object != nullptr) {
            const Lookup at_entry = look_up(*callee_object, callee);
            const ChainFunction& function = function_at_entry(at_entry);
            std::vector<std::uint64_t> numbers;
            for (void* address : { inside_call, hook_site }) {
                const std::vector<const ChainFunction*> chain
                        = read_chain_functions(*site_object, address, &numbers);
                add_inlined_copies(copies, chain, function, numbers);
            }
        }
        it = inlined_copies_cache().emplace(hook_site, std::move(copies)).first;
    }
    return &it->second;
}

std::optional<ResolvedFrame> addressResolver::resolve_no_unwind(void* callee_address, void* caller_address) {
    ResolvedFrameView view;
    if (!resolve_no_unwind(callee_address, caller_address, view)) {
        return std::nullopt;
    }
    return std::make_optional(own_frame(view));
}

std::optional<ResolvedFrame> addressResolver::resolve_physical_frame(void* return_address, void* caller_address) {
    ResolvedFrameView view;
    // One byte back into the call the frame made: a call that ends its
    // function returns to the first byte of the next one, which would
    // otherwise name the frame. The outermost function at that byte is the
    // frame's own even when the resume point sits in inlined code.
    void* inside = inside_call_instruction(return_address);
    if (!resolve_no_unwind(inside, caller_address, view, NameOf::outermost_function)) {
        return std::nullopt;
    }
    if (view.callee_address) {
        view.callee_address = return_address; // LOG_ADDR: report what backtrace() reported
    }
    return std::make_optional(own_frame(view));
}

bool addressResolver::resolve(void* callee_address, void* caller_address, ResolvedFrameView& out) {
    // The hook's `caller` argument is NOT the address of the call into
    // __cyg_profile_func_enter: both GCC and Clang emit the hook call as
    // `__cyg_profile_func_enter(fn, __builtin_return_address(0))` inside the
    // instrumented function, so it is that function's own return address — the
    // instruction right after the call site in the real caller. Step one byte
    // back so the address lies inside the call instruction itself; otherwise a
    // call that ends a source line would be attributed to the next line (the
    // same adjustment get_call_stack() applies to backtrace()'s return
    // addresses). No stack walk is needed to reach the caller.
    //
    // When the optimizer inlines an instrumented function into its caller, the
    // hooks still fire but __builtin_return_address(0) then belongs to the
    // enclosing physical frame, so the reported call site is that frame's — one
    // level up. Documented in README's RelWithDebInfo tip.
    return resolve_no_unwind(
            callee_address, inside_call_instruction(caller_address),
            out);
}

std::vector<std::optional<ResolvedFrame>> get_call_stack() {
    // Public API entry point — hold the re-entrancy guard for the whole capture
    // (rationale on TracerScope in tracerScope.h).
    TracerScope guard;
    // Room for this many frames first; doubled while backtrace() fills it, so
    // the depth has no limit.
    const size_t INITIAL_FRAMES = 1000;
    std::vector<void*> stack(INITIAL_FRAMES);
    int num = backtrace(&stack[0], static_cast<int>(INITIAL_FRAMES));
    if (num <= 0) {
        throw std::runtime_error("Callstack could not be built");
    }
    while (size_t(num) == stack.size()) {
        stack.resize(stack.size() * 2);
        num = backtrace(&stack[0], int(stack.size()));
    }
    stack.resize(static_cast<size_t>(num));
    std::vector<std::optional<ResolvedFrame>> res;
    res.reserve(static_cast<size_t>(num));

    // backtrace() fills stack[i] with the return address from frame i.
    // stack[0] is inside get_call_stack itself — omit it.
    // For each ancestor i (>= 1):
    //   - stack[i] is the return address INSIDE frame i's function: the
    //     instruction after the call frame i made. resolve_physical_frame()
    //     steps one byte back into that call and names the frame after the
    //     OUTERMOST function there — the frame's own, even when the resume
    //     point sits in a helper inlined right after the call (at -O2 the
    //     innermost function at that address is often such a helper).
    //   - The call site INTO frame i's function lives in frame i+1's body, just
    //     before the resume point at stack[i+1]. Subtract 1 byte to point inside
    //     the call instruction (the same step-back addressResolver::resolve applies
    //     to the return address the enter hook receives).
    //   - For the outermost frame there is no parent, so caller falls back to
    //     stack[i] itself; resolve will report the function's own location.
    const size_t n = static_cast<size_t>(num);
    for (size_t i = 1; i < n; ++i) {
        void* caller = stack[i];
        if (i + 1 < n) {
            caller = inside_call_instruction(stack[i + 1]);
        }
        res.push_back(addressResolver::resolve_physical_frame(stack[i], caller));
    }
    return res;
}

bool resolve(void* callee_address, void* caller_address, ResolvedFrameView& out) {
    // Entry point for the enter hook — same guard as get_call_stack(). The hook
    // already holds the guard, so this saves/restores it unchanged.
    TracerScope guard;
    return addressResolver::resolve(callee_address, caller_address, out);
}

std::optional<ResolvedFrame> resolve(void* callee_address, void* caller_address) {
    // Public, owning API entry point — same guard as get_call_stack(). The copy
    // into a ResolvedFrame happens outside s_resolver_mutex.
    TracerScope guard;
    ResolvedFrameView view;
    if (!addressResolver::resolve(callee_address, caller_address, view)) {
        return std::nullopt;
    }
    return std::make_optional(own_frame(view));
}

void resolve_site(void* address, ResolvedFrameView& out, SiteCall site_call) {
    // Same guard as the other entry points (the interposers call this from
    // inside their own guard, so it saves/restores it unchanged).
    TracerScope guard;
    addressResolver::resolve_location(address, out, site_call);
}

std::string demangle_symbol(const char* mangled) {
    return demangle_cxa(mangled);
}

const ChainFunction* innermost_function_at(void* address) {
    // Same guard as the other entry points; the hooks already hold it.
    TracerScope guard;
    return addressResolver::resolve_innermost_function(address);
}

const InlineEnterEvidence* inline_evidence_at_enter(void* hook_site, void* callee) {
    // Same guard as the other entry points; the enter hook already holds it.
    TracerScope guard;
    return addressResolver::resolve_enter_site(hook_site, callee);
}

const InlinedCopies* inlined_copies_at_enter(void* hook_site, void* callee) {
    TracerScope guard;
    return addressResolver::resolve_inlined_copies(hook_site, callee);
}

} // namespace instrumentation
