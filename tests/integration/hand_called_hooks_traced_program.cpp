/*
 * Copyright © 2020-2026 Tomasz Augustyn
 * All rights reserved.
 *
 * Project Name: Call Stack Logger
 * GitHub: https://github.com/TomaszAugustyn/call-stack-logger
 * Contact Email: t.augustyn@poczta.fm
 */

/*
 * Hand-called-hooks driver — compiled WITH -finstrument-functions.
 *
 * A program may call the two hooks itself, for frames of its own making: an
 * interpreter that traces the functions of the script it runs. run_script()
 * does that from ONE place for every function of its script, and it keeps the
 * script's frames in its own data, not on the machine stack. So when the
 * script's fact() calls itself, the enter hook is called again through the
 * same hook call, at the same stack level and with the same two arguments,
 * while the outer fact() is still running.
 *
 * For a hook call the compiler wrote, a second entry through it at the same
 * level means that the earlier frame left without its exit hook (see
 * dead_records_from_same_hook_call in frameReconcile.h). Here it does not, and
 * the tracer can tell the two apart: this hook call stands in run_script(),
 * not in the function that enters, and no inline chain names that function
 * there. The script's frames have to be drawn nested, as they run.
 */

#include <cstdio>

#define NO_INSTRUMENT __attribute__((no_instrument_function))

extern "C" void __cyg_profile_func_enter(void* callee, void* caller);
extern "C" void __cyg_profile_func_exit(void* callee, void* caller);

// Stand-ins that give the script's functions an address and a name.
NO_INSTRUMENT void script_fact() {}
NO_INSTRUMENT void script_print() {}

struct ScriptStep {
    bool enter;
    void (*function)();
};

// fact() calls itself three times, the innermost calls print(); everything
// returns; then fact() runs once more.
static const ScriptStep script[] = {
    { true, script_fact },  { true, script_fact },   { true, script_fact },  { true, script_fact },
    { true, script_print }, { false, script_print }, { false, script_fact }, { false, script_fact },
    { false, script_fact }, { false, script_fact },  { true, script_fact },  { false, script_fact },
};

NO_INSTRUMENT __attribute__((noinline)) void run_script(const ScriptStep* steps, int count) {
    for (int i = 0; i < count; ++i) {
        void* const function = reinterpret_cast<void*>(steps[i].function);
        if (steps[i].enter) {
            __cyg_profile_func_enter(function, __builtin_return_address(0));
        } else {
            __cyg_profile_func_exit(function, __builtin_return_address(0));
        }
    }
}

int main() {
    run_script(script, static_cast<int>(sizeof script / sizeof script[0]));
    std::puts("hand_called_hooks done");
    return 0;
}
