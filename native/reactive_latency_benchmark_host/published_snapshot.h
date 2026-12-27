#pragma once
#include <windows.h>
#include <cstdint>
#include <cstddef>

// Read-only observer ABI. An address is deliberately published as a named
// window property; the reader uses ReadProcessMemory, never window text/files.
struct alignas(8) PublishedJsonSnapshot {
    char magic[16] = "KYO_RO_JSON_V1";
    std::uint32_t abi = 1;
    std::uint32_t capacity = 16384;
    volatile LONG64 sequence = 0;
    std::uint32_t length = 0;
    std::uint32_t reserved = 0;
    char payload[16384]{};
};
static_assert(offsetof(PublishedJsonSnapshot, payload) == 40);
