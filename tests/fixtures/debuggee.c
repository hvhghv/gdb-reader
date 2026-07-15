#include <stdint.h>
#include <stdio.h>
#include <unistd.h>

volatile int watched_value = 0;
volatile int spin_guard = 0;

__attribute__((noinline)) int helper(int v) {
    watched_value += v;
    return watched_value * 2;
}

__attribute__((noinline)) int compute(int seed) {
    int total = 0;
    for (int i = 0; i < seed + 3; ++i) {
        total += helper(i + 1);
    }
    return total;
}

__attribute__((noinline)) void busy_loop(void) {
    while (!spin_guard) {
        watched_value += 1;
        usleep(1000);
    }
}

int main(int argc, char **argv) {
    int result = compute(argc);
    printf("debuggee argc=%d result=%d watched=%d first=%s\n",
           argc,
           result,
           watched_value,
           argc > 0 ? argv[0] : "");
    fflush(stdout);
    busy_loop();
    return result == 0;
}
