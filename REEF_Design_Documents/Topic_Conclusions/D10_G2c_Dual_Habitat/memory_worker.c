/* One bounded guest workload on a private serial channel. The shell remains PID 1. */
#define _GNU_SOURCE
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MIB (1024u * 1024u)
#define STEP (4u * MIB)
#define HIGH (128u * MIB)
#define RESERVE (32u * MIB)
#define NS_MS UINT64_C(1000000)

#ifdef MEMORY_OFFLINE_CONTROL
/* The offline harness supplies a small allocation, a synthetic clock and reserve. */
#include "memory_guest_controls.h"
#else
#include <errno.h>
#include <signal.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

static size_t page_bytes(void) {
    long n = sysconf(_SC_PAGESIZE);
    return n > 0 ? (size_t)n : 0;
}
static uint64_t mono_ns(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts)) exit(2);
    return (uint64_t)ts.tv_sec * UINT64_C(1000000000) + (unsigned long)ts.tv_nsec;
}
static void wait_until(uint64_t target) {
    for (;;) {
        uint64_t now = mono_ns();
        if (now >= target) return;
        uint64_t ns = target - now;
        struct timespec ts = {(time_t)(ns / UINT64_C(1000000000)), (long)(ns % UINT64_C(1000000000))};
        if (nanosleep(&ts, NULL) && errno != EINTR) exit(2);
    }
}
static uint64_t available_bytes(void) {
    FILE *f = fopen("/proc/meminfo", "r");
    if (!f) return 0;
    char row[160];
    uint64_t kib = 0;
    while (fgets(row, sizeof row, f)) {
        uint64_t n;
        char unit[8];
        if (sscanf(row, "MemAvailable: %" SCNu64 " %7s", &n, unit) == 2 && !strcmp(unit, "kB")) {
            if (n <= UINT64_MAX / 1024) kib = n;
            break;
        }
    }
    fclose(f);
    return kib * 1024;
}
static void *reserve_mapping(size_t bytes) {
    void *p = mmap(NULL, bytes, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    return p == MAP_FAILED ? NULL : p;
}
static int free_mapping(void *p, size_t bytes) { return munmap(p, bytes); }
static void deadline(unsigned seconds) { alarm(seconds); }
#endif

/* Every successful command, including RELEASE, consumes one distinct nonce. */
struct session {
    const char *boot;
    char trial[33], nonces[8][33];
    unsigned count;
};

static int hex_token(const char *s) {
    return strlen(s) == 32 && strspn(s, "0123456789abcdef") == 32;
}
static int consume_nonce(struct session *s, const char *n) {
    if (!hex_token(n) || s->count >= 8) return 0;
    for (unsigned i = 0; i < s->count; ++i)
        if (!strcmp(n, s->nonces[i])) return 0;
    strcpy(s->nonces[s->count++], n);
    return 1;
}

/* Reject empty fields, excess words, non-ASCII input and truncated frames. */
static int frame(char *buf, size_t size, char **words) {
    size_t used = 0;
    int count = 1, c;
    words[0] = buf;
    while ((c = getchar()) != EOF && c != '\n') {
        if (used + 1 >= size || c < 32 || c > 126) return 0;
        if (c == ' ') {
            if (count == 5 || buf + used == words[count - 1]) return 0;
            buf[used++] = '\0';
            words[count++] = buf + used;
        } else {
            buf[used++] = (char)c;
        }
    }
    if (c != '\n' || buf + used == words[count - 1]) return 0;
    buf[used] = '\0';
    return count;
}

static uint64_t page_mark(size_t offset, size_t page) {
    return UINT64_C(0x5245454600000000) | (uint64_t)(offset / page + 1);
}
static int verify_pages(unsigned char *mem, size_t begin, size_t end, size_t page) {
    for (size_t i = begin; i < end; i += page)
        if (*(volatile uint64_t *)(mem + i) != page_mark(i, page)) return 0;
    return 1;
}
static int error_record(struct session *s, const char *nonce, const char *mode,
                        const char *reason, size_t verified) {
    printf("MEM-ERROR %s %s %s %s %s %zu\n", s->trial, s->boot, nonce, mode, reason, verified);
    return 0;
}

static int run(struct session *s, const char *nonce, const char *mode) {
    const size_t page = page_bytes();
    const size_t target = !strcmp(mode, "high") ? HIGH : STEP;
    size_t verified = 0;
    const char *problem = "mapping";
    if (page < sizeof(uint64_t) || STEP % page)
        return error_record(s, nonce, mode, "page-size", 0);
    /* Default SIGALRM terminates this process even during a blocking serial write/read. */
    deadline(30);
    printf("MEM-ACK %s %s %s %s %zu %zu\n", s->trial, s->boot, nonce, mode, page, target);
    unsigned char *mem = reserve_mapping(target);
    if (!mem) return error_record(s, nonce, mode, problem, 0);
    uint64_t next = 0;
    while (verified < target) {
        wait_until(next);
        uint64_t start = mono_ns(), avail = available_bytes();
        next = start + 250 * NS_MS;
        if (avail < RESERVE + STEP) { problem = "reserve"; goto failed; }
        printf("MEM-BEGIN %s %s %s %s %zu %zu %" PRIu64 " %" PRIu64 "\n",
               s->trial, s->boot, nonce, mode, verified / STEP + 1, verified + STEP, avail, start);
        for (size_t i = verified; i < verified + STEP; i += page)
            *(volatile uint64_t *)(mem + i) = page_mark(i, page);
        if (!verify_pages(mem, verified, verified + STEP, page)) { problem = "verify"; goto failed; }
        verified += STEP;
        printf("MEM-STEP %s %s %s %s %zu %zu %" PRIu64 " %" PRIu64 "\n",
               s->trial, s->boot, nonce, mode, verified / STEP, verified, avail, start);
    }
    if (!verify_pages(mem, 0, target, page)) { problem = "verify"; goto failed; }
    printf("MEM-HOLD %s %s %s %s %zu\n", s->trial, s->boot, nonce, mode, verified);
    char line[256], *w[5];
    if (frame(line, sizeof line, w) != 5 || strcmp(w[0], "RELEASE") ||
        strcmp(w[1], s->trial) || strcmp(w[2], s->boot) || strcmp(w[3], nonce) ||
        !consume_nonce(s, w[4])) { problem = "release"; goto failed; }
    /* Honor a bound release even during abort. Reef grades its own hold endpoints. */
    if (!verify_pages(mem, 0, target, page)) { problem = "verify"; goto failed; }
    if (free_mapping(mem, target)) return error_record(s, nonce, mode, "unmap", verified);
    printf("MEM-RELEASED %s %s %s %s %s %zu\n", s->trial, s->boot, nonce, mode, w[4], verified);
    deadline(0);
    return 1;
failed:
    free_mapping(mem, target);
    return error_record(s, nonce, mode, problem, verified);
}

int main(int argc, char **argv) {
    if (argc != 3 || strlen(argv[2]) != 36) return 1;
    struct session s = {.boot = argv[2]};
    char line[256], *w[5];
    setvbuf(stdout, NULL, _IONBF, 0);
#ifndef MEMORY_OFFLINE_CONTROL
    if (signal(SIGALRM, SIG_DFL) == SIG_ERR) return 1;
#endif
    puts("G2B-READY");
    if (frame(line, sizeof line, w) != 2 || strcmp(w[0], "CHALLENGE") || !consume_nonce(&s, w[1])) return 1;
    printf("G2B-REPLY %s %s %s\n", s.nonces[0], argv[1], s.boot);
    const char *commands[] = {"CAPS", "RUN", "HEALTH", "RUN", "HEALTH"};
    for (unsigned stage = 0; ; ++stage) {
        int n = frame(line, sizeof line, w);
        if (n == 2 && !strcmp(w[0], "POWEROFF") && !strcmp(w[1], s.nonces[0])) {
            printf("G2B-POWEROFF %s\n", s.nonces[0]);
            return 0;
        }
        if (stage >= sizeof commands / sizeof commands[0] || n < 4 || strcmp(w[0], commands[stage]) ||
            !hex_token(w[1]) || strcmp(w[2], s.boot) || !consume_nonce(&s, w[3])) return 1;
        if (!stage) {
            if (n != 4) return 1;
            strcpy(s.trial, w[1]);
            printf("MEM-CAPS %s %s %s %u %u %u 250 %u 30000\n", s.trial, s.boot, w[3], STEP, HIGH, STEP, RESERVE);
        } else if (strcmp(w[1], s.trial)) {
            return 1;
        } else if (!strcmp(w[0], "RUN")) {
            const char *mode = stage == 1 ? "low" : "high";
            if (n != 5 || strcmp(w[4], mode) || !run(&s, w[3], mode)) return 1;
        } else {
            if (n != 4) return 1;
            printf("MEM-HEALTH %s %s %s\n", s.trial, s.boot, w[3]);
        }
    }
}
