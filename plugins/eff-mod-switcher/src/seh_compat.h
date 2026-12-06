#ifndef PLUGINS_EFF_MOD_SWITCHER_SRC_SEH_COMPAT_H_
#define PLUGINS_EFF_MOD_SWITCHER_SRC_SEH_COMPAT_H_

// MSVC builds use structured exception handling to guard arbitrary game/EFF
// pointers.  MinGW's GCC has no __try/__except, so use standard C++ exceptions
// there; the guard remains best-effort (SEH access violations are not C++
// exceptions) but keeps the plugin buildable and avoids changing MSVC output.
#if defined(_MSC_VER)
#define EFF_SWITCHER_TRY __try
#define EFF_SWITCHER_EXCEPT __except (EXCEPTION_EXECUTE_HANDLER)
#else
#define EFF_SWITCHER_TRY try
#define EFF_SWITCHER_EXCEPT catch (...)
#endif

#endif  // PLUGINS_EFF_MOD_SWITCHER_SRC_SEH_COMPAT_H_
