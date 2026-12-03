/*
 * Copyright © 2020-2026 Tomasz Augustyn
 * All rights reserved.
 *
 * Project Name: Call Stack Logger
 * GitHub: https://github.com/TomaszAugustyn/call-stack-logger
 * Contact Email: t.augustyn@poczta.fm
 */

/*
 * Unit tests for the zlib inflater of the vendored libbacktrace, which unpacks
 * the debug sections of a file built with -gz=zlib. The copy compiled here is
 * corrected (third_party/libbacktrace/CMakeLists.txt): the inflater refills
 * its bit buffer four bytes at a time and gave up when fewer than four bytes
 * of input were left, although a valid stream can still need them. That
 * happened when the stream ended three bytes past a four-byte boundary of its
 * address and its last codes were short. The section then stayed empty, and
 * call sites inside the file lost their file and line. The copy also keeps the
 * inflater from reading past a stream that is cut off after a stored block.
 *
 * Every sample below is a stream the uncorrected inflater rejects at that one
 * position and reads at the other three. The tests place each stream at all
 * four positions, in a heap block that ends with the stream's last byte, so
 * that a sanitizer build also reports a read past the input.
 */

#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <gtest/gtest.h>
#include <memory>
#include <optional>
#include <string>
#include <vector>

// tests/unit/zlib_inflate_hook.c
extern "C" long cslg_test_unpack_zdebug_section(
        const unsigned char* section,
        std::size_t section_size,
        unsigned char* out,
        std::size_t out_capacity);

namespace {

struct Sample {
    const char* what;
    std::vector<unsigned char> stream;
    std::string unpacked;
};

// File names, one after the other, each with its terminating zero: the content
// of a string section.
std::string file_names(int count) {
    std::string names;
    for (int i = 0; i < count; ++i) {
        names += "/src/lib/file_" + std::to_string(i) + ".cpp";
        names += '\0';
    }
    return names;
}

std::string with_zeros(std::initializer_list<const char*> strings) {
    std::string joined;
    for (const char* text : strings) {
        joined += text;
        joined += '\0';
    }
    return joined;
}

// clang-format off
const std::vector<Sample>& samples() {
    static const std::vector<Sample> all = {
        // The .debug_line_str section of this suite's zlib fixture library as the toolchain
        // of Ubuntu 24.04 (GCC 13.3) wrote it in a build directory named /tmp/b-gcc: the
        // stream that was found unreadable.
        { "a .debug_line_str section written by binutils",
          { 0x78, 0x9c, 0x6d, 0xcc, 0x81, 0x0d, 0xc0, 0x20, 0x08, 0x04, 0x40, 0x16, 0x6a, 0x7f,
            0x24, 0x53, 0x91, 0x10, 0x92, 0xaa, 0x04, 0xe8, 0xfe, 0x5d, 0xc0, 0x01, 0xee, 0x90,
            0xc1, 0x28, 0xc9, 0x4a, 0xd8, 0x2a, 0xd1, 0x78, 0xca, 0xf6, 0x02, 0xef, 0xe9, 0x21,
            0x99, 0x32, 0xda, 0x90, 0xfe, 0x69, 0x7b, 0xad, 0xdf, 0xec, 0x4e, 0xa8, 0xe9, 0xe8,
            0x97, 0xf2, 0x41, 0x11, 0x8e, 0x19, 0xfd, 0x86, 0xd2, 0x25, 0xca },
          with_zeros({ "/src/tests/integration/compressed_debug_lib.cpp", "/tmp/b-gcc/tests/integration",
              "/src/tests/integration" }) },
        // 21 file names packed with zlib's default settings: one block with matches.
        { "21 file names in one block",
          { 0x78, 0x9c, 0x6d, 0xcf, 0x41, 0x0a, 0x80, 0x20, 0x18, 0x05, 0xe1, 0x4e, 0xe4, 0xef, 0xb3,
            0xcc, 0x3a, 0x4d, 0x90, 0x18, 0x08, 0x2e, 0x24, 0xef, 0x0f, 0x2e, 0x5a, 0x05, 0xb3, 0x9d,
            0xd5, 0x7c, 0x36, 0xde, 0x6c, 0xad, 0xde, 0xf6, 0xd4, 0x56, 0x2e, 0xef, 0x72, 0xef, 0x8b,
            0xfd, 0x9a, 0xa0, 0x05, 0x68, 0x2b, 0xb4, 0x0d, 0x5a, 0x84, 0xb6, 0x43, 0x4b, 0xd0, 0x0e,
            0x68, 0x27, 0x3d, 0x23, 0x84, 0x24, 0x22, 0x8a, 0xc8, 0x22, 0xc2, 0x88, 0x34, 0x22, 0x8e,
            0xc8, 0x23, 0x02, 0x89, 0x44, 0xe1, 0x13, 0x4d, 0x28, 0xc5, 0x8e, 0x93 },
          file_names(21) },
        // 36 file names with a full flush in the middle: two blocks with an empty stored block
        // between them.
        { "36 file names in two blocks",
          { 0x78, 0x9c, 0x6c, 0xcf, 0x41, 0x0a, 0x80, 0x20, 0x18, 0x05, 0x61, 0x4f, 0xd4, 0xef, 0xd3,
            0xb4, 0x3c, 0x4d, 0x90, 0x24, 0x08, 0x2e, 0xa4, 0xee, 0x0f, 0x6d, 0x0b, 0x66, 0xfb, 0xad,
            0x66, 0xec, 0xb9, 0xab, 0x8d, 0x7e, 0x5a, 0xeb, 0xe3, 0x3a, 0xfc, 0x52, 0xe7, 0x74, 0xf6,
            0x33, 0x81, 0x05, 0xb0, 0x08, 0xb6, 0x82, 0x25, 0xb0, 0x0c, 0xb6, 0x81, 0xed, 0x60, 0x85,
            0x9a, 0x71, 0x84, 0x4e, 0x44, 0x2b, 0xa2, 0x17, 0xd1, 0x8c, 0xe8, 0x46, 0xb4, 0xa3, 0xcf,
            0xcf, 0x0b, 0x00, 0x00, 0xff, 0xff, 0x6d, 0xcf, 0x3b, 0x0a, 0x80, 0x30, 0x10, 0x45, 0x51,
            0x57, 0xe4, 0x98, 0x79, 0x7e, 0x57, 0x23, 0x18, 0x14, 0x02, 0x53, 0x84, 0x64, 0xff, 0x60,
            0x21, 0x58, 0xdd, 0xf6, 0x74, 0x27, 0xca, 0x65, 0x4f, 0x89, 0xfb, 0x4c, 0xfb, 0x98, 0x6b,
            0x1d, 0xac, 0xb7, 0x6c, 0xf1, 0xe3, 0x01, 0xe8, 0x13, 0x61, 0x22, 0x74, 0x42, 0x11, 0xce,
            0x84, 0x0b, 0xe1, 0x4a, 0xb8, 0x11, 0xd2, 0xc8, 0x69, 0x24, 0x1a, 0x89, 0x46, 0xa2, 0x91,
            0x68, 0x24, 0x1a, 0xe9, 0x1b, 0xbd, 0x94, 0x0c, 0xf5, 0xd7 },
          file_names(36) },
        // "ab" eight and a half times, packed without matches: two letters and the end mark,
        // the shortest codes there are.
        { "17 letters, each with a code of its own",
          { 0x78, 0x01, 0x05, 0xc1, 0x01, 0x01, 0x00, 0x00, 0x00, 0x80, 0x90, 0xad,
            0xfa, 0x3f, 0x22, 0x24, 0x49, 0x92, 0x0c, 0x3a, 0x52, 0x06, 0x7a },
          "ababababababababa" },
    };
    return all;
}
// clang-format on

// Unpacks the first `stream_size` bytes of `stream`, which should give `unpacked_size` bytes,
// with the stream's first byte `shift` bytes past a four-byte boundary. Returns what the
// inflater wrote, or nothing when it did not accept the stream.
std::optional<std::string> unpack(
        const std::vector<unsigned char>& stream,
        std::size_t stream_size,
        std::size_t unpacked_size,
        std::size_t shift) {
    // "ZLIB", the unpacked size in eight bytes, the stream: twelve bytes in front of the
    // stream, so the shift of the block's start is the shift of the stream.
    constexpr std::size_t HEADER_SIZE = 12;
    const std::size_t section_size = HEADER_SIZE + stream_size;
    const std::unique_ptr<unsigned char, void (*)(void*)> block(
            static_cast<unsigned char*>(std::malloc(shift + section_size)), std::free);
    if (!block || reinterpret_cast<std::uintptr_t>(block.get()) % 4 != 0) {
        ADD_FAILURE() << "no heap block that starts at a four-byte boundary";
        return std::nullopt;
    }
    unsigned char* section = block.get() + shift;
    std::memcpy(section, "ZLIB", 4);
    const std::uint64_t size = unpacked_size;
    for (std::size_t i = 0; i < 8; ++i) {
        section[4 + i] = static_cast<unsigned char>(size >> (8 * (7 - i)));
    }
    std::memcpy(section + HEADER_SIZE, stream.data(), stream_size);

    std::string out(unpacked_size, '\xff');
    const long written = cslg_test_unpack_zdebug_section(
            section, section_size, reinterpret_cast<unsigned char*>(out.data()), out.size());
    if (written < 0) {
        return std::nullopt;
    }
    out.resize(static_cast<std::size_t>(written));
    return out;
}

// How far past a four-byte boundary the stream ends, as a text for failure messages.
std::string position(std::size_t shift, std::size_t stream_size) {
    return "the stream starts " + std::to_string(shift) + " and ends " +
            std::to_string((shift + stream_size) % 4) + " bytes past a four-byte boundary";
}

} // namespace

TEST(ZlibInflateTest, ValidStreamIsReadWhereverItEnds) {
    for (const Sample& sample : samples()) {
        for (std::size_t shift = 0; shift < 4; ++shift) {
            SCOPED_TRACE(std::string(sample.what) + ": " + position(shift, sample.stream.size()));
            const std::optional<std::string> unpacked =
                    unpack(sample.stream, sample.stream.size(), sample.unpacked.size(), shift);
            if (!unpacked.has_value()) {
                ADD_FAILURE() << "the inflater rejected a valid stream";
                continue;
            }
            EXPECT_EQ(*unpacked, sample.unpacked);
        }
    }
}

TEST(ZlibInflateTest, StreamCutShortIsRejected) {
    // Reading the last bytes one at a time must not turn a stream that ends too early into a
    // readable one. Every sample is cut at every length: without its last bytes the checksum
    // is gone or wrong, and cut further the data itself ends before its end mark.
    for (const Sample& sample : samples()) {
        const std::size_t full = sample.stream.size();
        for (std::size_t kept = 1; kept < full; ++kept) {
            for (std::size_t shift = 0; shift < 4; ++shift) {
                if (unpack(sample.stream, kept, sample.unpacked.size(), shift).has_value()) {
                    ADD_FAILURE() << "the inflater accepted the first " << kept << " of " << full
                                  << " bytes of: " << sample.what << "; " << position(shift, kept);
                }
            }
        }
    }
}

TEST(ZlibInflateTest, StreamCutOffAfterAStoredBlockIsRejectedWithoutReadingPastIt) {
    // What zlib writes for "abc" up to a flush: the data, then an empty stored block, and
    // no last block and no checksum. After a stored block the inflater moves on to the next
    // four-byte boundary, and it used to do so without looking at the end of the input. The
    // stream must be rejected at every position; a sanitizer build fails here on a read
    // past the block, which the uncorrected inflater makes at two of the four positions.
    const std::vector<unsigned char> flushed = { 0x78, 0x01, 0x4a, 0x4c, 0x4a, 0x06,
                                                 0x00, 0x00, 0x00, 0xff, 0xff };
    for (std::size_t extra = 0; extra < 4; ++extra) {
        // The same with up to three bytes after the block, so that the input ends inside
        // the stretch the inflater walks.
        std::vector<unsigned char> stream = flushed;
        stream.insert(stream.end(), extra, 0);
        for (std::size_t shift = 0; shift < 4; ++shift) {
            SCOPED_TRACE(std::to_string(extra) + " bytes after the block: " + position(shift, stream.size()));
            EXPECT_FALSE(unpack(stream, stream.size(), 3, shift).has_value());
        }
    }
}

TEST(ZlibInflateTest, DamagedStreamIsRejected) {
    // One changed byte in the packed data: the inflater must notice, by the stream's
    // structure or by its checksum, at every position.
    for (const Sample& sample : samples()) {
        std::vector<unsigned char> damaged = sample.stream;
        damaged[damaged.size() / 2] ^= 0x10;
        for (std::size_t shift = 0; shift < 4; ++shift) {
            SCOPED_TRACE(std::string(sample.what) + ", one byte changed: " + position(shift, damaged.size()));
            EXPECT_FALSE(unpack(damaged, damaged.size(), sample.unpacked.size(), shift).has_value());
        }
    }
}
