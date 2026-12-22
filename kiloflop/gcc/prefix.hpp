// GCC and clang read this before every source, so that they see what the original compiler does.

// The original compiler starts 8-byte integers at any multiple of 4, and GCC at multiples of 8. The classes of a game
// have the original's layout, so GCC gets 8-byte types that start where the original's do.
typedef signed long long kiloflop_s64 __attribute__((aligned(4)));
typedef unsigned long long kiloflop_u64 __attribute__((aligned(4)));
#define s64 kiloflop_s64
#define u64 kiloflop_u64

// What the Metrowerks compiler has built in.
#define __memcpy __builtin_memcpy
#define __alloca __builtin_alloca
#define __declspec(kind) __attribute__((kind))

// `__option(name)` asks for one of its settings. One that is not listed here is off.
#define __option(name) KILOFLOP_OPTION_##name
#define KILOFLOP_OPTION_bool 1
#define KILOFLOP_OPTION_wchar_type 1
#define KILOFLOP_OPTION_little_endian 1
#define KILOFLOP_OPTION_enumsalwaysint 1

// The C and C++ library's headers ask which version of the compiler reads them. headers.py makes them ask for this.
#define KILOFLOP_MWERKS 0x4020
// They put this after a function's parameters, where GCC does not take an attribute.
#define _MSL_CANT_THROW

// NitroSDK's own version of this is assembly in the original compiler's syntax.
#define PLATFORM_INTRINSIC_FUNCTION_BIT_CLZ32(x) ((u32)__builtin_clz(x))
