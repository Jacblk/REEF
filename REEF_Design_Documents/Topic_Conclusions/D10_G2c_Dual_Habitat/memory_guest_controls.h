/* Host-only synthetic OS calls. The image builder never defines MEMORY_OFFLINE_CONTROL. */
#include <stdarg.h>
#undef STEP
#undef HIGH
#define STEP (64u * 1024u)
#define HIGH (32u * STEP)
static uint64_t control_ns = 1;
static unsigned reads, outstanding_alarm;
static void *control_memory;
static size_t page_bytes(void) { return 4096; }
static uint64_t mono_ns(void) { return control_ns; }
static void wait_until(uint64_t t) { if (t > control_ns) control_ns = t; }
static void deadline(unsigned seconds) {
    if (seconds != 30 && seconds != 0) abort();
    if (!seconds && (!outstanding_alarm || control_memory)) abort();
    outstanding_alarm = seconds;
}
static uint64_t available_bytes(void) {
    ++reads;
    return getenv("MEMORY_TEST_SHORT_RESERVE") && reads == 3 ? RESERVE : 256u * MIB;
}
static void *reserve_mapping(size_t bytes) {
    if (!outstanding_alarm || control_memory) abort();
    return control_memory = malloc(bytes);
}
static int free_mapping(void *p, size_t bytes) {
    (void)bytes;
    if (!p || p != control_memory) abort();
    free(p);
    control_memory = NULL;
    return 0;
}
static int control_char(void) {
    int c = getchar();
    if (c == '\n') control_ns += 5000 * NS_MS;
    if (c == '\n' && control_memory && reads > 1 && getenv("MEMORY_TEST_CORRUPT"))
        *((uint64_t *)control_memory) = 0;
    return c;
}
#define getchar control_char

static int control_print(const char *format, ...) {
    va_list args;
    va_start(args, format);
    int result = vprintf(format, args);
    va_end(args);
    if (reads == 2 && !strncmp(format, "MEM-BEGIN ", 10) && getenv("MEMORY_TEST_INTERRUPT"))
        _Exit(86);
    return result;
}
#define printf control_print
