# 内存带宽测试方法与实测数据

本文说明测试口径、复现步骤与本项目修补方案的实测数据。所有测试在 Orange Pi 5 Max（16 GB LPDDR5，64-bit 总线）上完成，镜像整片烧录到 eMMC，未做任何超出官方规格的 DDR 超频。

---

## 1. 测试条件与一致性要求

1. **整片刷机**：DDR blob（`idbloader`）与 BL31（U-Boot FIT）位于镜像前 30 MiB、rootfs 分区之外，验证固件参数变更必须整片烧录，只替换运行中系统的 `/boot` 不会生效。
2. **核对运行状态**：每次测试前记录内核版本、DMC governor/频率与时钟树状态：
   ```bash
   uname -r
   cat /sys/firmware/devicetree/base/model; echo
   for f in governor cur_freq available_frequencies; do echo "$f: $(cat /sys/class/devfreq/dmc/$f)"; done
   grep -E "scmi_clk_ddr|scmi_clk" /sys/kernel/debug/clk/clk_summary
   dmesg | grep -iE "bl31|dmc" | head -n 20
   ```
3. **CPU governor 与绑核**：短时内存带宽测试受 CPU 频率爬升速度影响很大。跑分时应将 CPU governor 设为 `performance`（`bench/run_bench.sh` 会自动临时设置并在退出时恢复原 governor），单线程测试绑在一个 A76 大核上（CPU 4–7，例如 `taskset -c 4`）。多轮测试（建议 ≥3 次）取中位数。
4. **同一二进制原则**：`tinymembench` 对编译器版本和编译选项（`-O2`/`-O3`、`-march`、静态/动态链接、glibc 版本）敏感。A/B 对比必须使用**同一个二进制文件**在前后两种状态下运行，不能混比不同编译参数产生的数值。
5. **测试前温度与环境**：冷启动静置片刻再测，记录环境温度与散热器条件；供电需满足 875 mV DDR 电压档的功耗。

---

## 2. 指标口径与单位换算

官方 2750 参数档的 PLL 实际锁点为 **2736 MHz（WCK）**，等效传输率 **5472 MT/s**（`2736 × 2`）。总线宽度为 **64-bit（8 Byte）**，引脚理论峰值带宽为：

```text
5472 MT/s × 8 Byte = 43,776 MB/s ≈ 43.78 GB/s（十进制；40.77 GiB/s）
```

| DDR 状态 | WCK 时钟 | 等效数据率 | 引脚理论带宽（64-bit） |
|---|---|---|---|
| 上游默认 `lp5_freq=2400` | 2400 MHz | 4800 MT/s | 38.40 GB/s |
| 官方最高 `lp5_freq=2750`（本项目默认） | 2736 MHz（PLL 实锁） | 5472 MT/s | 43.78 GB/s |

引脚理论带宽是 DQ 数据线原始线速，未扣除刷新周期（tREFI）、读写总线方向切换（turnaround）、行激活/预充电和内存控制器仲裁开销，实际应用带宽低于该数值属正常现象。

各工具输出数字的口径**并不相同**，对比前先按下表统一：

| 工具与指标 | 打印数字含义 | 换算为 DRAM 双向总流量（R+W） |
|---|---|---|
| `tinymembench` `C copy backwards` / `standard memcpy` / `C copy prefetched ...` | 每秒拷贝的字节数 | 约为打印值 × 2 |
| `tinymembench` `standard memset` / `C fill` | 每秒写入的字节数（纯写） | 约为打印值 × 1 |
| `bw_stress` `Read-ldnp`（`ldnp` 非临时读） | 单向纯读字节速率（代码乘 `mult=1.0`） | 读流量 = 打印值 |
| `bw_stress` `Write-stnp`（`stnp` 非临时写） | 单向纯写字节速率（代码乘 `mult=1.0`） | 写流量 = 打印值 |
| `bw_stress` `NT-Copy` / `libc-memcpy` | **已包含读+写双向合计流量**（代码乘 `mult=2.0`） | 打印值本身（÷2 才是拷贝字节速率） |

---

## 3. 测试工具与复现步骤

仓库 `bench/` 目录提供三个脚本/源码文件：

- `bench/bw_stress.c`：分配两个 512 MiB（64 字节对齐）缓冲区。
  - **Phase A（带宽）**：分别用 `ldnp` 纯读、`stnp` 纯写、`ldnp`/`stnp` 非临时拷贝、`libc memcpy` 四种模式，在 4 组 CPU 组合上测试：1×A76（`{4}`）、2×A76（`{4,5}`）、4×A76（`{4,5,6,7}`）、8 核混合（`{0..7}`）。
  - **Phase B（数据完整性压测）**：4 个 A76 核并发执行 60 秒非临时写入确定性伪随机 pattern + 读回逐块校验，输出 `STRESS_RESULT duration=... total_passes=... total_block_errors=... DATA_INTEGRITY_OK`（只有 `total_block_errors=0` 才算通过）。
- `bench/run_bench.sh`：在板端自动完成编译、运行与结果收集（需要 root）。
  - 用系统 `gcc` 编译 `bw_stress` 到 `/tmp/memperf_bench/`。
  - `tinymembench` 获取优先级：环境变量 `TINYMEMPREBUILT` 指定的预编译二进制 → 系统已安装的 `tinymembench` → 从 <https://github.com/ssvb/tinymembench> 固定 commit `a2cf6d7e382e3aea1eb39173174d9fa28cad15f3` 下载源码包到 `/tmp/memperf_bench/` 并本地 `make`。
  - 测试期间把所有 CPU `scaling_governor` 临时设为 `performance`，通过 `trap` 在退出时恢复原值。
  - `tinymembench` 只跑到带宽测试段结束（检测到 `ARM STNP fill` 后终止该子进程并 `wait` 回收），不跑后面的随机延迟长测试。
  - 结果保存在 `/tmp/memperf_bench/`：`bw_stress_result.txt`、`tinymembench_full.txt`、提取出的带宽段 `tinymembench_bw.txt`。
- `bench/run_with_perf.sh`：通用命令包装器，临时把 CPU governor 切为指定值（默认 `performance`）、可选绑核运行任意命令，命令结束、出错或收到信号时自动恢复原 governor。

在板子上复现（假设通过 SSH 登录板子）：

```bash
# 在电脑端把 bench/ 拷到板子
scp -r bench root@<板子IP>:/root/memperf_bench/

# 在板子上执行
sudo apt-get update && sudo apt-get install -y build-essential tinymembench
cd /root/memperf_bench
sudo bash run_bench.sh
```

运行单个内存敏感程序并临时锁定 CPU 性能 governor：

```bash
sudo bash bench/run_with_perf.sh --cpus 4-7 -- taskset -c 4-7 <你的程序> [参数...]
```

---

## 4. 实测数据

### 4.1 `tinymembench` 前后对比

条件：板端原生 GCC 15.2（Makefile 默认 `-O2`）编译的**同一个 `tinymembench` 二进制**，`taskset -c 4` 绑单个 A76 大核，测试期间 CPU governor 为 `performance`。双方 DDR 参数均为官方 2750 档（实锁 2736 MHz）。

- **基线（DMC 未启用）**：未加载 DMC 驱动、未执行 DMC OPP 初始化与电压配对，`center`（`vdd_ddr_s0`）保持启动默认的 850 mV。
- **完整方案**：官方 BL31 v1.56 + `rockchip_dmc` 驱动 `performance` governor（2736 MHz），`center` 875 mV、`mem` 750 mV。

| 指标（MB/s，每秒拷贝/写入字节数） | 基线（DMC 未启用） | 完整方案 | 提升 |
|---|---|---|---|
| `C copy backwards` | 9,526.3 | **12,422.2** | **+30.4%** |
| `standard memcpy` | 10,160.2 | **13,140.5** | **+29.3%** |
| `standard memset` | 23,328.9 | **29,948.9** | **+28.4%** |
| `C copy prefetched (64 bytes step)` | 10,171.7 | **13,670.5** | **+34.4%** |

按口径换算，`standard memcpy` 对应的 DRAM 双向总流量约为 **20.32 GB/s → 26.28 GB/s**。

交叉编译静态版（`gcc 11.2 -O3 -march=armv8.5-a -static`，**同一个二进制**前后各跑一次）的 `C copy backwards` 为 **8,191.8 → 11,847.5 MB/s（+44.6%）**。该组与上表绝对值不同源于代码生成差异，各自组内的相对提升方向一致。

### 4.2 `bw_stress` 带宽与 60 秒压测对比

条件：同一个 `bw_stress` 二进制，CPU governor 为 `performance`。
- **基线**：已使用官方 BL31 v1.56 和 DDR 2750 参数（PLL 2736 MHz），但未加载 DMC 驱动。
- **完整方案**：BL31 v1.56 + DMC 驱动激活并锁定 `performance`（含 875 mV / 750 mV 电压配对）。

| 测试项 | 口径 | 基线（DMC 未加载） | 完整方案 | 提升 |
|---|---|---|---|---|
| `libc-memcpy` 1×A76 | 双向 R+W | 19.69 GB/s | **26.57 GB/s** | +35.0% |
| `libc-memcpy` 2×A76 | 双向 R+W | 20.68 GB/s | **28.44 GB/s** | +37.5% |
| `libc-memcpy` 4×A76 | 双向 R+W | 19.93 GB/s | **24.48 GB/s** | +22.8% |
| `Write-stnp` 4×A76 | 单向纯写 | 20.73 GB/s | **26.47 GB/s** | +27.7% |
| `NT-Copy` 4×A76 | 双向 R+W | 20.36 GB/s | **25.32 GB/s** | +24.4% |
| 60 秒写后读回校验完成轮数（4×A76） | 校验吞吐轮数 | 4,224 轮（0 误码） | **5,433 轮（0 误码）** | **+28.7%** |

两组压测结果均为 `DATA_INTEGRITY_OK`（`total_block_errors=0`），全程无死机或重启，连续满载后温度约 61–62°C。可见只换 BL31 与 DDR 频率参数而不启用 DMC 驱动时，多核带宽仍卡在约 20 GB/s（双向），完整启用 DMC 与配套电压后才达到正常吞吐。

### 4.3 DMC 动态调频（DVFS）验证

在完整方案系统上无需刷机即可切换 governor 验证真实硬件变频：

| 操作 | 实测结果 |
|---|---|
| 初始状态 `governor=performance` | `/sys/class/devfreq/dmc/cur_freq` 与 `scmi_clk_ddr` 均为 `2736000000` Hz |
| 写入 `simple_ondemand` 后空闲约 6 秒 | `cur_freq` 与硬件时钟 `scmi_clk_ddr` 均降至 **`528000000` Hz** |
| 施加内存带宽负载 | **1 秒内**回升到 **`2736000000` Hz**（连续多次采样保持满频） |
| 写回 `performance` | 稳定保持 `2736000000` Hz |

切换前后读取 `/sys/class/devfreq/dmc/trans_stat`，记录了 `528 MHz` 驻留约 6248 ms、`2736→528 MHz` 1 次、`528→2736 MHz` 1 次（`Total transition : 2`），与 `clk_summary` 中 `scmi_clk_ddr` 的实际频率变化一致，确认驱动执行的是真实硬件 DFS 而非软件数值伪装。日常省电场景使用 `simple_ondemand` 即可，对延迟最敏感的满载场景使用 `performance`。

### 4.4 完整方案下的流式访存吞吐参考

在 CPU `performance`、DMC `performance`（2736 MHz）、大缓冲区（远大于 L1/L2/3 MB L3）下测得的参考吞吐（非临时指令 `ldnp`/`stnp`）：

| 负载类型 | 1×A76 | 2×A76 | 4×A76 | 8 核混合（4×A76 + 4×A55） |
|---|---|---|---|---|
| 纯读 `ldnp`（单向） | 19.04 GB/s | 24.94 GB/s | **26.81 GB/s** | 23.91 GB/s |
| 纯写 `stnp`（单向） | **29.14 GB/s** | 28.12 GB/s | 28.39 GB/s | 24.40 GB/s |
| 非临时拷贝 `ldnp`/`stnp`（双向 R+W） | 24.81 GB/s | **28.08 GB/s**（拷贝速率 14.04 GB/s） | 25.29 GB/s | — |

---

## 5. 应用层使用要点

1. **短时或间歇性内存负载注意 CPU governor**：持续满载循环下 `ondemand` 会升到大核高频，与 `performance` 差别不大；但在有空闲间隙的**突发式内存访问**下，`ondemand` 核频率偏低会明显拉低吞吐（实测 4 核突发纯读在默认 `ondemand` 下约 16 GB/s，切 `performance` 后约 25 GB/s，`schedutil` 对这类突发改善有限）。短时任务可用 `bench/run_with_perf.sh` 临时设置并在退出时自动恢复，无需全局常驻。本板 cpufreq 分为 3 个 policy（`policy0` 对应 CPU0–3，`policy4` 对应 CPU4–5，`policy6` 对应 CPU6–7），`run_with_perf.sh` 会统一处理所有 `policy*/scaling_governor`。
2. **线程数与绑核**：带宽敏感线程优先绑定 A76 大核（CPU 4–7，`taskset -c 4-7`）。纯写 1–2 个 A76 即可接近写通路吞吐上限；纯读与非临时拷贝以 2–4 个 A76 线程为宜，超过 4 线程或混入 A55 小核会因争抢和跨簇一致性开销使总吞吐下降。
3. **按工作集大小选择加载/存储指令**：数据流远超缓存容量时使用非临时访存（`ldnp`/`stnp` 或编译器 non-temporal intrinsic）可避免缓存行填充（RFO）额外流量和缓存污染；若单核工作集能放进 512 KB 私有 L2（实测约 ≤384 KB），普通缓存加载 `ldp` 明显更快（实测 384 KB 工作集单核 `ldp` 读为 42.11 GB/s，而 `ldnp` 仅 25.71 GB/s；64 KB 在 L1 内可达 111 GB/s 以上）。
