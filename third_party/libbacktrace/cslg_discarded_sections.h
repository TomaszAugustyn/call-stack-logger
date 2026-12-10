/*
 * Copyright © 2020-2026 Tomasz Augustyn
 * All rights reserved.
 *
 * Project Name: Call Stack Logger
 * GitHub: https://github.com/TomaszAugustyn/call-stack-logger
 * Contact Email: t.augustyn@poczta.fm
 */

/* Part of the corrected copy of libbacktrace's dwarf.c: the copy includes this
   file behind the pinned file's add_ranges(), which it renames to
   cslg_add_ranges_unfiltered() (third_party/libbacktrace/CMakeLists.txt makes
   the changes and says why).  It uses dwarf.c's private types and is of no use
   anywhere else.

   What it is for.  When the linker drops a section (--gc-sections, or the
   copy of an inline function that it did not keep), the debug information
   that describes the section stays in the file: the function's entry with
   its address range, the range in the list of its compilation unit, and the
   function's rows in the unit's line table.  Where they had the section's
   address the linker writes a fixed value: 0 (GNU ld, gold, lld), 1 at both
   ends of an entry of .debug_ranges (GNU ld, lld), -1 (lld when it is told to
   with -z dead-reloc-in-nonalloc) or -2 (certain versions of lld, by gdb's
   account).  libbacktrace reads all of that like the
   description of live code and adds the file's load address.  In a
   position-independent file the result lies over the first bytes of the
   file's own image, and a long discarded function reaches the program's
   code:

     - its rows of the line table sort between the rows of a function of the
       same unit that runs, and the search for an address takes the last row
       at or before it.  A call site in the running function then gets a line
       of the discarded one, although the debug information is complete;
     - its unit's range answers for code in front of every other range, and
       its function range for an address the unit is asked about.

   The two filters here drop such entries where they are read.  gdb's reader
   of the line table does the same with a sequence that starts at 0, -1 or -2
   (its check_line_address).  The filters rest on one fact: no code of a
   linked program or shared library starts at address 0 or 1 of its file.  In
   a position-independent file the ELF header lies there, and a file linked
   to a fixed address starts far above it.

   A range that is EMPTY is dropped in the same place, for a reason of its
   own.  The compiler describes a function that it inlined and then optimized
   away entirely (a constructor that only stores a number) as an inlined
   function whose range ends where it starts.  Such an entry covers no
   address, but it can hide one: libbacktrace keeps the functions inlined into
   a function in a list sorted by start, and report_inlined_functions() looks
   at the last entry that starts at or before the address and at earlier ones
   with the same start, no further.  When the empty range lies inside the
   range of another inlined function, the search stops at it for every address
   behind it and reports no inlined function there, so the address is said to
   lie in the function around both.  A range that ends before it starts is
   dropped with it.  */

/* True when LOW is where a discarded section's range starts.  LOW is an
   address as libbacktrace keeps it, with the load address added; ZERO is the
   load address, the place of the file's address 0.  */

static int
cslg_starts_at_discarded_section (uintptr_t low, uintptr_t zero)
{
  return (uintptr_t) (low - zero + 2) <= 3;
}

/* The same for an address as the file has it, ADDRSIZE bytes wide: the
   operand of DW_LNE_set_address, with which a sequence of the line table
   begins.  */

static int
cslg_is_discarded_section_address (uint64_t address, int addrsize)
{
  uint64_t highest;

  highest = (addrsize >= 8
	     ? ~(uint64_t) 0
	     : (((uint64_t) 1 << (addrsize * 8)) - 1));
  return address <= 1 || address >= highest - 1;
}

/* What the filter in front of a caller's ADD_RANGE needs: the function and
   its RDATA, and the load address.  */

struct cslg_range_filter
{
  int (*add_range) (struct backtrace_state *state, void *rdata,
		    uintptr_t lowpc, uintptr_t highpc,
		    backtrace_error_callback error_callback, void *data,
		    void *vec);
  void *rdata;
  uintptr_t zero;
};

/* Passes a range of code on.  Drops a range that a discarded section left
   behind, and a range that covers no address: one that is empty, or that ends
   before it starts.  Called by cslg_add_ranges_unfiltered() in place of the
   function the caller of add_ranges() gave.  */

static int
cslg_add_range_of_code (struct backtrace_state *state, void *rdata,
			uintptr_t lowpc, uintptr_t highpc,
			backtrace_error_callback error_callback, void *data,
			void *vec)
{
  struct cslg_range_filter *filter = (struct cslg_range_filter *) rdata;

  if (cslg_starts_at_discarded_section (lowpc, filter->zero)
      || highpc <= lowpc)
    return 1;
  return filter->add_range (state, filter->rdata, lowpc, highpc,
			    error_callback, data, vec);
}

/* add_ranges() as the rest of dwarf.c calls it, for the ranges of a
   compilation unit and of a function alike: the pinned function with the
   filter between it and ADD_RANGE.  */

static int
add_ranges (struct backtrace_state *state,
	    const struct dwarf_sections *dwarf_sections,
	    struct libbacktrace_base_address base_address, int is_bigendian,
	    struct unit *u, uintptr_t base, const struct pcrange *pcrange,
	    int (*add_range) (struct backtrace_state *state, void *rdata,
			      uintptr_t lowpc, uintptr_t highpc,
			      backtrace_error_callback error_callback,
			      void *data, void *vec),
	    void *rdata,
	    backtrace_error_callback error_callback, void *data,
	    void *vec)
{
  struct cslg_range_filter filter;

  filter.add_range = add_range;
  filter.rdata = rdata;
  filter.zero = libbacktrace_add_base ((uintptr_t) 0, base_address);
  return cslg_add_ranges_unfiltered (state, dwarf_sections, base_address,
				     is_bigendian, u, base, pcrange,
				     cslg_add_range_of_code, &filter,
				     error_callback, data, vec);
}
