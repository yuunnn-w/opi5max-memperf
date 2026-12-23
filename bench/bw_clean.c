#define _GNU_SOURCE
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define BUF_BYTES ((size_t)512 * 1024 * 1024)
#define RUN_SEC 14.0

static volatile uint64_t sink;

static double now_sec(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec * 1e-9;
}

typedef struct {
    uint8_t *src;
    uint8_t *dst;
    size_t bytes;
    int mode;
    int cpu;
} arg_t;

static void *worker(void *a) {
    arg_t *w = (arg_t *)a;
    cpu_set_t set;
    CPU_ZERO(&set);
    CPU_SET(w->cpu, &set);
    pthread_setaffinity_np(pthread_self(), sizeof(set), &set);

    size_t n = w->bytes / 8;
    uint64_t *dst64 = (uint64_t *)w->dst;
    const uint64_t *src64 = (const uint64_t *)w->src;
    double end = now_sec() + RUN_SEC;

    if (w->mode == 0) {
        uint64_t s0 = 1, s1 = 2, s2 = 3, s3 = 4, s4 = 5, s5 = 6, s6 = 7, s7 = 8;
        while (now_sec() < end) {
            for (size_t i = 0; i < n; i += 8) {
                s0 += src64[i + 0]; s1 += src64[i + 1]; s2 += src64[i + 2]; s3 += src64[i + 3];
                s4 += src64[i + 4]; s5 += src64[i + 5]; s6 += src64[i + 6]; s7 += src64[i + 7];
            }
        }
        sink = s0 + s1 + s2 + s3 + s4 + s5 + s6 + s7;
    } else if (w->mode == 1) {
        uint64_t v = 0x123456789abcdef0ULL;
        while (now_sec() < end) {
            for (size_t i = 0; i < n; i += 8) {
                dst64[i + 0] = v; dst64[i + 1] = v + 1; dst64[i + 2] = v + 2; dst64[i + 3] = v + 3;
                dst64[i + 4] = v + 4; dst64[i + 5] = v + 5; dst64[i + 6] = v + 6; dst64[i + 7] = v + 7;
            }
            v++;
        }
        sink = dst64[0];
    } else if (w->mode == 2) {
        while (now_sec() < end) {
            for (size_t i = 0; i < n; i += 8) {
                dst64[i + 0] = src64[i + 0]; dst64[i + 1] = src64[i + 1];
                dst64[i + 2] = src64[i + 2]; dst64[i + 3] = src64[i + 3];
                dst64[i + 4] = src64[i + 4]; dst64[i + 5] = src64[i + 5];
                dst64[i + 6] = src64[i + 6]; dst64[i + 7] = src64[i + 7];
            }
        }
        sink = dst64[0];
    } else {
        while (now_sec() < end) {
            memcpy(w->dst, w->src, w->bytes);
        }
        sink = w->dst[0];
    }
    return NULL;
}

int main(int argc, char **argv) {
    int mode = argc > 1 ? atoi(argv[1]) : 0;
    int nthreads = argc > 2 ? atoi(argv[2]) : 4;

    uint8_t *src = NULL, *dst = NULL;
    if (posix_memalign((void **)&src, 64, BUF_BYTES) != 0) return 1;
    if (posix_memalign((void **)&dst, 64, BUF_BYTES) != 0) return 1;
    memset(src, 0x11, BUF_BYTES);
    memset(dst, 0x22, BUF_BYTES);

    int cpus[8] = {4, 5, 6, 7, 0, 1, 2, 3};
    pthread_t tids[8];
    arg_t args[8];
    size_t per = (BUF_BYTES / nthreads) & ~(size_t)63;

    for (int i = 0; i < nthreads; i++) {
        args[i].src = src + i * per;
        args[i].dst = dst + i * per;
        args[i].bytes = per;
        args[i].mode = mode;
        args[i].cpu = cpus[i];
        pthread_create(&tids[i], NULL, worker, &args[i]);
    }
    for (int i = 0; i < nthreads; i++) pthread_join(tids[i], NULL);

    free(src);
    free(dst);
    return 0;
}
