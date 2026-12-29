#include <cstddef>
#include <cstdint>
#include <cstring>
#include "../third_party/meshoptimizer/meshoptimizer.h"

#if defined(_MSC_VER) && (defined(_M_X64) || defined(_M_IX86))
#include <intrin.h>
#include <nmmintrin.h>
#define EFF_CRC32C_X86_MSVC 1
#elif (defined(__GNUC__) || defined(__clang__)) && (defined(__x86_64__) || defined(__i386__))
#include <cpuid.h>
#include <nmmintrin.h>
#define EFF_CRC32C_X86_GCC 1
#endif

#if defined(_WIN32)
#define EFF_MESHOPT_EXPORT extern "C" __declspec(dllexport)
#else
#define EFF_MESHOPT_EXPORT extern "C" __attribute__((visibility("default")))
#endif

namespace {

constexpr uint32_t kCrc32cPoly = 0x82F63B78u;

struct Crc32cTables {
    uint32_t t[8][256];
    Crc32cTables() {
        for (uint32_t i = 0; i < 256; ++i) {
            uint32_t c = i;
            for (int b = 0; b < 8; ++b) {
                c = (c >> 1) ^ ((c & 1u) ? kCrc32cPoly : 0u);
            }
            t[0][i] = c;
        }
        for (int s = 1; s < 8; ++s) {
            for (uint32_t i = 0; i < 256; ++i) {
                uint32_t prev = t[s - 1][i];
                t[s][i] = (prev >> 8) ^ t[0][prev & 0xFFu];
            }
        }
    }
};

uint32_t crc32c_slice_by_8(uint32_t previous, const uint8_t* data, size_t length) {
    static const Crc32cTables tables;
    uint32_t crc = ~previous;
    const uint8_t* p = data;
    size_t remaining = length;
    while (remaining >= 8) {
        uint32_t lo;
        uint32_t hi;
        std::memcpy(&lo, p, 4);
        std::memcpy(&hi, p + 4, 4);
        lo ^= crc;
        crc = tables.t[7][lo & 0xFFu]
            ^ tables.t[6][(lo >> 8) & 0xFFu]
            ^ tables.t[5][(lo >> 16) & 0xFFu]
            ^ tables.t[4][(lo >> 24) & 0xFFu]
            ^ tables.t[3][hi & 0xFFu]
            ^ tables.t[2][(hi >> 8) & 0xFFu]
            ^ tables.t[1][(hi >> 16) & 0xFFu]
            ^ tables.t[0][(hi >> 24) & 0xFFu];
        p += 8;
        remaining -= 8;
    }
    while (remaining > 0) {
        crc = tables.t[0][(crc ^ *p++) & 0xFFu] ^ (crc >> 8);
        --remaining;
    }
    return ~crc;
}

#if defined(EFF_CRC32C_X86_MSVC)
bool cpu_has_sse42() {
    int info[4] = {0, 0, 0, 0};
    __cpuid(info, 1);
    return (info[2] & (1 << 20)) != 0;
}

uint32_t crc32c_sse42(uint32_t previous, const uint8_t* data, size_t length) {
    uint32_t crc = ~previous;
    const uint8_t* p = data;
    const uint8_t* end = data + length;
    while (p < end && (reinterpret_cast<uintptr_t>(p) & 7u) != 0) {
        crc = _mm_crc32_u8(crc, *p++);
    }
#if defined(_M_X64)
    uint64_t crc64 = crc;
    while (static_cast<size_t>(end - p) >= 8) {
        uint64_t word;
        std::memcpy(&word, p, sizeof(word));
        crc64 = _mm_crc32_u64(crc64, word);
        p += 8;
    }
    crc = static_cast<uint32_t>(crc64);
#else
    while (static_cast<size_t>(end - p) >= 4) {
        uint32_t word;
        std::memcpy(&word, p, sizeof(word));
        crc = _mm_crc32_u32(crc, word);
        p += 4;
    }
#endif
    while (p < end) {
        crc = _mm_crc32_u8(crc, *p++);
    }
    return ~crc;
}
#elif defined(EFF_CRC32C_X86_GCC)
bool cpu_has_sse42() {
    unsigned int a = 0, b = 0, c = 0, d = 0;
    return __get_cpuid(1, &a, &b, &c, &d) && (c & (1u << 20)) != 0;
}

__attribute__((target("sse4.2")))
uint32_t crc32c_sse42(uint32_t previous, const uint8_t* data, size_t length) {
    uint32_t crc = ~previous;
    const uint8_t* p = data;
    const uint8_t* end = data + length;
    while (p < end && (reinterpret_cast<uintptr_t>(p) & 7u) != 0) {
        crc = _mm_crc32_u8(crc, *p++);
    }
#if defined(__x86_64__)
    uint64_t crc64 = crc;
    while (static_cast<size_t>(end - p) >= 8) {
        uint64_t word;
        std::memcpy(&word, p, sizeof(word));
        crc64 = _mm_crc32_u64(crc64, word);
        p += 8;
    }
    crc = static_cast<uint32_t>(crc64);
#else
    while (static_cast<size_t>(end - p) >= 4) {
        uint32_t word;
        std::memcpy(&word, p, sizeof(word));
        crc = _mm_crc32_u32(crc, word);
        p += 4;
    }
#endif
    while (p < end) {
        crc = _mm_crc32_u8(crc, *p++);
    }
    return ~crc;
}
#endif

}  // namespace

EFF_MESHOPT_EXPORT uint32_t eff_crc32c_append(
    uint32_t previous,
    const uint8_t* data,
    size_t length
) {
    if (data == nullptr || length == 0) {
        return previous;
    }
#if defined(EFF_CRC32C_X86_MSVC) || defined(EFF_CRC32C_X86_GCC)
    static const bool has_sse42 = cpu_has_sse42();
    if (has_sse42) {
        return crc32c_sse42(previous, data, length);
    }
#endif
    return crc32c_slice_by_8(previous, data, length);
}

EFF_MESHOPT_EXPORT int eff_meshopt_version() {
    return MESHOPTIMIZER_VERSION;
}

EFF_MESHOPT_EXPORT size_t eff_meshopt_simplify_with_attributes(
    unsigned int* destination,
    const unsigned int* indices,
    size_t index_count,
    const float* vertex_positions,
    size_t vertex_count,
    size_t vertex_positions_stride,
    const float* vertex_attributes,
    size_t vertex_attributes_stride,
    const float* attribute_weights,
    size_t attribute_count,
    const unsigned char* vertex_lock,
    size_t target_index_count,
    float target_error,
    unsigned int options,
    float* result_error
) {
    return meshopt_simplifyWithAttributes(
        destination,
        indices,
        index_count,
        vertex_positions,
        vertex_count,
        vertex_positions_stride,
        vertex_attributes,
        vertex_attributes_stride,
        attribute_weights,
        attribute_count,
        vertex_lock,
        target_index_count,
        target_error,
        options,
        result_error
    );
}
