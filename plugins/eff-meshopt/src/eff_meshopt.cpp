#include <cstddef>
#include <cstdint>
#include "../third_party/meshoptimizer/meshoptimizer.h"

#if defined(_WIN32)
#define EFF_MESHOPT_EXPORT extern "C" __declspec(dllexport)
#else
#define EFF_MESHOPT_EXPORT extern "C" __attribute__((visibility("default")))
#endif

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
