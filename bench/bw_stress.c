#define _GNU_SOURCE
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define TOTAL_BUF_BYTES ((size_t)512 * 1024 * 1024)
#define TOTAL_WORDS (TOTAL_BUF_BYTES / 8)

static volatile uint64_t sink_u64;

static double now_sec(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec * 1e-9;
}

static inline void load64_ldnp(const uint64_t *p, uint64_t *out8) {
    __asm__ volatile (
        "ldnp %[a0], %[a1], [%[p], #0]\n\t"
        "ldnp %[a2], %[a3], [%[p], #16]\n\t"
        "ldnp %[a4], %[a5], [%[p], #32]\n\t"
        "ldnp %[a6], %[a7], [%[p], #48]\n\t"
        : [a0]"=&r"(out8[0]), [a1]"=&r"(out8[1]), [a2]"=&r"(out8[2]), [a3]"=&r"(out8[3]),
          [a4]"=&r"(out8[4]), [a5]"=&r"(out8[5]), [a6]"=&r"(out8[6]), [a7]"=&r"(out8[7])
        : [p]"r"(p)
        : "memory"
    );
}

static inline void store64_stnp(uint64_t *p, const uint64_t *in8) {
    __asm__ volatile (
        "stnp %[v0], %[v1], [%[p], #0]\n\t"
        "stnp %[v2], %[v3], [%[p], #16]\n\t"
        "stnp %[v4], %[v5], [%[p], #32]\n\t"
        "stnp %[v6], %[v7], [%[p], #48]\n\t"
        :
        : [p]"r"(p),
          [v0]"r"(in8[0]), [v1]"r"(in8[1]), [v2]"r"(in8[2]), [v3]"r"(in8[3]),
          [v4]"r"(in8[4]), [v5]"r"(in8[5]), [v6]"r"(in8[6]), [v7]"r"(in8[7])
        : "memory"
    );
}

static inline uint64_t pat_word(size_t idx, uint64_t seed) {
    return (idx * 0x9E3779B97F4A7C15ULL) ^ seed ^ 0x5A5A5A5A5A5A5A5AULL;
}

typedef struct {
    uint8_t *src;
    uint8_t *dst;
    size_t words;       // words for this thread's slice
    int mode;           // 0=read, 1=write, 2=nt-copy, 3=memcpy, 4=fill+verify pattern
    int iters;          // for modes 0..3; for mode 4 unused (uses duration)
    double stop_at;     // for mode 4
    int cpu;
    uint64_t errors;
    int passes_done;
} worker_arg;

static void *worker(void *arg) {
    worker_arg *w = (worker_arg *)arg;
    cpu_set_t set;
    CPU_ZERO(&set);
    CPU_SET(w->cpu, &set);
    pthread_setaffinity_np(pthread_self(), sizeof(set), &set);

    uint8_t *src = w->src;
    uint8_t *dst = w->dst;
    size_t nblocks = (w->words * 8) >> 6; // 64B blocks
    size_t base_word = (size_t)(src - (const uint8_t *)0) / 8; // not used for seed; use index within slice plus offset in dst

    if (w->mode == 0) {
        uint64_t v[8];
        uint64_t acc = 0;
        for (int it = 0; it < w->iters; it++) {
            for (size_t i = 0; i < nblocks; i++) {
                load64_ldnp((const uint64_t *)(src + i * 64), v);
                acc ^= v[0] ^ v[1] ^ v[2] ^ v[3] ^ v[4] ^ v[5] ^ v[6] ^ v[7];
            }
        }
        sink_u64 = acc;
    } else if (w->mode == 1) {
        uint64_t v[8] = {1, 2, 3, 4, 5, 6, 7, 8};
        for (int it = 0; it < w->iters; it++) {
            for (size_t i = 0; i < nblocks; i++) {
                v[0] += 0x111;
                store64_stnp((uint64_t *)(dst + i * 64), v);
            }
        }
        sink_u64 = v[0];
    } else if (w->mode == 2) {
        uint64_t v[8];
        for (int it = 0; it < w->iters; it++) {
            for (size_t i = 0; i < nblocks; i++) {
                const uint64_t *sp = (const uint64_t *)(src + i * 64);
                uint64_t *dp = (uint64_t *)(dst + i * 64);
                load64_ldnp(sp, v);
                store64_stnp(dp, v);
            }
        }
        sink_u64 = dst[0];
    } else if (w->mode == 3) {
        for (int it = 0; it < w->iters; it++) {
            memcpy(dst, src, w->words * 8);
        }
        sink_u64 = dst[0];
    } else if (w->mode == 4) {
        // Sustained pattern write + read-verify loop until stop_at
        uint64_t seed = 0x1234abcdULL + (uint64_t)w->cpu * 0x10001ULL;
        uint64_t v[8], exp[8];
        uint64_t local_err = 0;
        int passes = 0;
        while (now_sec() < w->stop_at) {
            // write pattern into dst slice
            for (size_t i = 0; i < nblocks; i++) {
                for (int k = 0; k < 8; k++) exp[k] = pat_word(i * 8 + k, seed);
                store64_stnp((uint64_t *)(dst + i * 64), exp);
            }
            // read back and verify
            for (size_t i = 0; i < nblocks; i++) {
                load64_ldnp((const uint64_t *)(dst + i * 64), v);
                for (int k = 0; k < 8; k++) exp[k] = pat_word(i * 8 + k, seed);
                uint64_t diff = 0;
                for (int k = 0; k < 8; k++) diff |= (v[k] ^ exp[k]);
                if (diff) local_err++;
            }
            passes++;
            // also touch src with pattern occasionally so more of DRAM address space is stressed
            if ((passes & 3) == 0) {
                for (size_t i = 0; i < nblocks; i += 2) {
                    for (int k = 0; k < 8; k++) v[k] = pat_word(i * 8 + k, seed + 0x77ULL);
                    store64_stnp((uint64_t *)(src + i * 64), v);
                }
            }
        }
        w->errors = local_err;
        w->passes_done = passes;
        (void)base_word;
    }
    return NULL;
}

static void run_bw(const char *name, int mode, int nthreads, const int *cpus, uint8_t *src, uint8_t *dst) {
    pthread_t tids[16];
    worker_arg args[16];
    size_t words_total = TOTAL_WORDS;
    size_t words_per_thread = (words_total / nthreads) & ~(size_t)7;
    int iters = 20;
    double mult = (mode >= 2) ? 2.0 : 1.0;
    double total_bytes = (double)words_per_thread * nthreads * 8.0 * iters * mult;

    double t0 = now_sec();
    for (int i = 0; i < nthreads; i++) {
        args[i].src = src + i * words_per_thread * 8;
        args[i].dst = dst + i * words_per_thread * 8;
        args[i].words = words_per_thread;
        args[i].mode = mode;
        args[i].iters = iters;
        args[i].cpu = cpus[i];
        pthread_create(&tids[i], NULL, worker, &args[i]);
    }
    for (int i = 0; i < nthreads; i++) pthread_join(tids[i], NULL);
    double dt = now_sec() - t0;
    printf("BW %-22s threads=%d time=%.3fs  %.2f GB/s  (%.2f GiB/s)\n",
           name, nthreads, dt, (total_bytes / dt) / 1e9, (total_bytes / dt) / 1073741824.0);
    fflush(stdout);
}

typedef struct {
    worker_arg w[8];
    pthread_t tids[8];
    double t_start, t_end;
} stress_group;

int main(void) {
    uint8_t *src = NULL, *dst = NULL;
    if (posix_memalign((void **)&src, 64, TOTAL_BUF_BYTES) != 0) return 1;
    if (posix_memalign((void **)&dst, 64, TOTAL_BUF_BYTES) != 0) return 1;
    memset(src, 1, TOTAL_BUF_BYTES);
    memset(dst, 2, TOTAL_BUF_BYTES);

    printf("=== PHASE A: Non-temporal exact DRAM traffic bandwidth (buffers 512MB each) ===\n");
    fflush(stdout);

    int sets[4][8] = {{4}, {4, 5}, {4, 5, 6, 7}, {0, 1, 2, 3, 4, 5, 6, 7}};
    const char *lbl[4] = {"1x A76", "2x A76", "4x A76", "8x all cores"};
    int cnt[4] = {1, 2, 4, 8};

    for (int c = 0; c < 4; c++) {
        char b[64];
        snprintf(b, sizeof(b), "Read-ldnp %s", lbl[c]);
        run_bw(b, 0, cnt[c], sets[c], src, dst);
        snprintf(b, sizeof(b), "Write-stnp %s", lbl[c]);
        run_bw(b, 1, cnt[c], sets[c], src, dst);
        snprintf(b, sizeof(b), "NT-Copy(r+w) %s", lbl[c]);
        run_bw(b, 2, cnt[c], sets[c], src, dst);
        snprintf(b, sizeof(b), "libc-memcpy %s", lbl[c]);
        run_bw(b, 3, cnt[c], sets[c], src, dst);
    }

    printf("\n=== PHASE B: Sustained 60s write+read-verify stress on 4x A76 (error count must be 0) ===\n");
    fflush(stdout);

    size_t words_per_t = (TOTAL_WORDS / 4) & ~(size_t)7;
    double t_start = now_sec();
    double stop_at = t_start + 60.0;
    stress_group g;
    memset(&g, 0, sizeof(g));
    g.t_start = t_start;

    int cpu4[4] = {4, 5, 6, 7};
    for (int i = 0; i < 4; i++) {
        g.w[i].src = src + i * words_per_t * 8;
        g.w[i].dst = dst + i * words_per_t * 8;
        g.w[i].words = words_per_t;
        g.w[i].mode = 4;
        g.w[i].stop_at = stop_at;
        g.w[i].cpu = cpu4[i];
        pthread_create(&g.tids[i], NULL, worker, &g.w[i]);
    }

    for (int s = 10; s <= 60; s += 10) {
        while (now_sec() - t_start < s) {
            struct timespec ts = {0, 200000000};
            nanosleep(&ts, NULL);
        }
        double nowt = now_sec() - t_start;
        // estimate accumulated errors so far (threads write w->errors only at end; report live heartbeat + temp via shell outside)
        printf("STRESS_HEARTBEAT elapsed=%.1fs threads_alive=4\n", nowt);
        fflush(stdout);
    }

    uint64_t total_errors = 0;
    int total_passes = 0;
    for (int i = 0; i < 4; i++) {
        pthread_join(g.tids[i], NULL);
        total_errors += g.w[i].errors;
        total_passes += g.w[i].passes_done;
    }
    g.t_end = now_sec();
    printf("STRESS_RESULT duration=%.2fs total_passes=%d total_block_errors=%llu %s\n",
           g.t_end - t_start, total_passes, (unsigned long long)total_errors,
           total_errors == 0 ? "DATA_INTEGRITY_OK" : "DATA_ERRORS_FOUND");
    fflush(stdout);

    free(src);
    free(dst);
    printf("STRESS_ALL_DONE\n");
    fflush(stdout);
    return 0;
}
