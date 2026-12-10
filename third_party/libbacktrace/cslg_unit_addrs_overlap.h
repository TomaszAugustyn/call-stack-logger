/*
 * Copyright © 2020-2026 Tomasz Augustyn
 * All rights reserved.
 *
 * Project Name: Call Stack Logger
 * GitHub: https://github.com/TomaszAugustyn/call-stack-logger
 * Contact Email: t.augustyn@poczta.fm
 */

/* Part of the corrected copy of libbacktrace's dwarf.c: the copy includes this
   file in front of build_dwarf_data() and calls the function below where the
   original calls its own resolve_unit_addrs_overlap()
   (third_party/libbacktrace/CMakeLists.txt makes both changes and says why).
   It is a file of its own because it is a function and not a line or two; it
   uses dwarf.c's private types and is of no use anywhere else.

   What it is for. libbacktrace keeps the address ranges of all compilation
   units in one list, sorted by their start and, where two start at the same
   address, the longer first. Its search for an address takes the LAST range
   that starts at or before the address, and the ranges before it that start
   at the same address; it looks no further back. That is all it needs as long
   as the ranges of different units do not overlap.

   They do overlap. A function template or an inline function is compiled into
   every unit that uses it, and the linker keeps one copy; GNU ld then points
   the other units' debug information at the kept copy, so several units list
   its range. Each unit's adjacent ranges are merged into one when they are
   read (add_unit_addr()), so one unit has the range of a function alone,
   another that function and its two neighbours as one range, and the unit
   whose copies were kept has one range over all of them. An address behind a
   short range and inside a longer one that started earlier is then not found:
   the search stops at the short one.

   The original function closes such holes by inserting an entry behind a
   range for the rest of the range it lies in. It walks the list by calling
   itself for each range that has ranges inside it, and misses three cases:
   the rest behind a range that has ranges inside it in turn; the end of the
   list inside such a range, where the inserted entries are written over; and
   a range that starts at the same address as the range around it, where the
   check in front decides that nothing overlaps and nothing is done at all.
   For such an address backtrace_pcinfo() reports no file, no line and no
   function, although the debug information has all three.

   What this function does instead. It goes through the list once, one start
   address after the other, and keeps the ranges that have started in a stack,
   the latest on top. Behind the ranges of one start address it looks at the
   stretch up to the next start address. Whatever part of it a range on the
   stack still covers gets an entry of that range's unit, the latest-started
   range first: for ranges that lie inside each other that is the innermost
   one, which is the unit the original function chose. A range on the stack
   that has ended is dropped; none ends twice, so the pass is linear.

   Why that is enough. Take an address and the last start address at or
   before it. A range that started earlier and covers the address is on the
   stack when that start address is handled, since it has not ended. So
   either one of the ranges starting there covers the address, and the search
   finds it among them, or the address lies in the stretch behind the longest
   of them, where the entries inserted here cover exactly what the stack
   covers. An address that no range covers gets no entry. The shape of the
   overlaps does not matter: nested, nested several times, starting together,
   ending together or overlapping in part. tests/unit/test_unit_ranges.cpp
   checks it against a search through all ranges, for made-up and for random
   layouts.

   What is NOT a range of code. All of the above is about ranges that cover
   code. Two kinds of entry do not, and neither may fill a gap:

   A range that a discarded section left behind. When the linker drops a
   section (--gc-sections, or the copy of an inline function that it did not
   keep and could not point at the kept one), it writes a fixed value where
   the debug information had the section's address: 0, 1, -1 or -2
   (cslg_discarded_sections.h says which linker writes which). The unit's
   range then starts there, and libbacktrace adds the file's load address to
   it as to any other. In a
   position-independent file that is the start of the file's own image, so
   the range lies over the image's first bytes: over the ELF header and,
   when the discarded function was long, over real code. Such a range must
   not be taken for one that "started earlier and has not ended": the entries
   inserted from it would give every stretch of code that no unit describes
   (compiled without -g, assembler, the C runtime's start files) the file,
   the line and the name of a function that is not in the program. Here such
   a range stays in the list where it is, as the original leaves it, and is
   never a source for an inserted entry. (It cannot be taken out here:
   add_unit_addr() may have merged a real range into it that happened to
   start where it ends, and the entry does not say.) In the library no such
   range gets this far any more. The copy drops what discarded sections left
   behind where the ranges are read, before anything is merged
   (cslg_discarded_sections.h). The check stays: it is one comparison per
   range, and with it the function is right on its own, which is how
   tests/unit/test_unit_ranges.cpp calls it.

   A range that ends at or before its start. It covers nothing, and it would
   break the pass, which counts on a range ending behind its start. Such
   entries are taken out first.  */

/* cslg_starts_at_discarded_section(), which says whether a range is what a
   discarded section left behind, is defined in cslg_discarded_sections.h; the
   copy includes that file further up.  */

/* Appends one entry to VEC.  Returns 1 on success, 0 on failure.  */

static int
cslg_append_unit_addrs (struct backtrace_state *state,
			struct unit_addrs_vector *vec,
			uintptr_t low, uintptr_t high, struct unit *u,
			backtrace_error_callback error_callback, void *data)
{
  struct unit_addrs *p;

  p = ((struct unit_addrs *)
       backtrace_vector_grow (state, sizeof (struct unit_addrs),
			      error_callback, data, &vec->vec));
  if (p == NULL)
    return 0;
  p->low = low;
  p->high = high;
  p->u = u;
  ++vec->count;
  return 1;
}

/* ADDRS_VEC is sorted with unit_addrs_compare and has one entry behind its
   last that is not counted, as build_address_map leaves it.  BASE_ADDRESS is
   the load address of the file the ranges were read from.  Replaces the list
   by one in which the search of dwarf_lookup_pc finds a range for every
   address that some range of code covers.  Returns 1 on success, 0 on
   failure.  */

static int
cslg_resolve_unit_addrs_overlap (struct backtrace_state *state,
				 struct libbacktrace_base_address base_address,
				 backtrace_error_callback error_callback,
				 void *data,
				 struct unit_addrs_vector *addrs_vec)
{
  struct unit_addrs *old_addrs;
  size_t old_count;
  struct unit_addrs_vector new_vec;
  size_t *started;
  size_t started_count;
  size_t i;
  size_t kept;
  int overlap;
  uintptr_t zero;

  zero = libbacktrace_add_base ((uintptr_t) 0, base_address);
  old_addrs = (struct unit_addrs *) addrs_vec->vec.base;
  old_count = addrs_vec->count;

  /* A range that ends at or before its start covers nothing.  Out with it,
     in place; the entry behind the last one moves along.  */
  kept = 0;
  for (i = 0; i < old_count; i++)
    {
      if (old_addrs[i].high <= old_addrs[i].low)
	continue;
      old_addrs[kept++] = old_addrs[i];
    }
  if (kept != old_count)
    {
      old_addrs[kept] = old_addrs[old_count];
      old_count = kept;
      addrs_vec->count = kept;
    }

  /* A range of code that ends behind the next one covers addresses that the
     search would look for in the next one.  Where none does, which is the
     usual case for a file whose units share no code, the list is right as it
     is.  A discarded section's range ends behind the next one as soon as two
     sections of different length were discarded; that is no reason to do
     anything.  */
  overlap = 0;
  for (i = 0; i + 1 < old_count; i++)
    {
      if (old_addrs[i].high > old_addrs[i + 1].high
	  && !cslg_starts_at_discarded_section (old_addrs[i].low, zero))
	{
	  overlap = 1;
	  break;
	}
    }
  if (!overlap)
    return 1;

  started = ((size_t *)
	     backtrace_alloc (state, old_count * sizeof (size_t),
			      error_callback, data));
  if (started == NULL)
    return 0;
  started_count = 0;
  memset (&new_vec, 0, sizeof new_vec);

  i = 0;
  while (i < old_count)
    {
      uintptr_t reached;
      uintptr_t next_low;
      size_t j;

      /* The ranges that start at this address, the longest first.  */
      reached = old_addrs[i].high;
      for (j = i; j < old_count && old_addrs[j].low == old_addrs[i].low; j++)
	{
	  if (!cslg_append_unit_addrs (state, &new_vec, old_addrs[j].low,
				       old_addrs[j].high, old_addrs[j].u,
				       error_callback, data))
	    goto fail;
	  /* Only a range of code goes on: what a discarded section left
	     behind covers nothing behind other ranges.  */
	  if (!cslg_starts_at_discarded_section (old_addrs[j].low, zero))
	    started[started_count++] = j;
	}

      /* The stretch behind them, up to the next start address.  The entry
	 behind the last range has the largest address there is.  */
      next_low = old_addrs[j].low;
      while (reached < next_low)
	{
	  struct unit_addrs *covering;
	  uintptr_t end;

	  while (started_count > 0
		 && old_addrs[started[started_count - 1]].high <= reached)
	    started_count--;
	  if (started_count == 0)
	    break;
	  covering = &old_addrs[started[started_count - 1]];
	  end = covering->high < next_low ? covering->high : next_low;
	  if (!cslg_append_unit_addrs (state, &new_vec, reached, end,
				       covering->u, error_callback, data))
	    goto fail;
	  reached = end;
	}

      i = j;
    }

  /* The entry behind the last one, which the search may look at.  It is not
     counted.  */
  if (!cslg_append_unit_addrs (state, &new_vec, old_addrs[old_count].low,
			       old_addrs[old_count].high, NULL,
			       error_callback, data))
    goto fail;
  --new_vec.count;

  backtrace_free (state, started, old_count * sizeof (size_t),
		  error_callback, data);
  if (!backtrace_vector_release (state, &new_vec.vec, error_callback, data))
    {
      backtrace_vector_free (state, &new_vec.vec, error_callback, data);
      return 0;
    }
  backtrace_vector_free (state, &addrs_vec->vec, error_callback, data);
  *addrs_vec = new_vec;
  return 1;

 fail:
  backtrace_free (state, started, old_count * sizeof (size_t),
		  error_callback, data);
  backtrace_vector_free (state, &new_vec.vec, error_callback, data);
  return 0;
}
