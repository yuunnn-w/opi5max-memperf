# 如何尽可能逼近 Orange Pi 5 Max（RK3588 + LPDDR5）的内存带宽极限

本文回答一个核心问题：**在官方最高 DDR 规格之上，软件还能不能让内存带宽更接近理论值？哪些手段实测有效，哪些是物理/微架构天花板，哪些属于有死机风险的进阶实验？**

文中所有带宽数据均为在本项目交付方案（官方 BL31 v1.56 + DDR `lp5_freq=2750` 参数档 + RK3588 DMC devfreq 驱动锁 `performance`）真机上实测所得，压测校验 **0 误码**。

---

## 1. 先统一“带宽”口径（最常见的数字误会）

官方最高 DDR 参数档下：

- LPDDR5 WCK 实际 PLL 锁点 = **2736 MHz**（请求参数 `lp5_freq=2750`，PLL 步进取整为 2736 MHz）。
- 等效传输率 = `2736 × 2 = 5472 MT/s`。
- 物理总线宽度 = 4 通道 × 16-bit = **64-bit = 8 Byte**。
- **引脚理论峰值带宽** = `5472 MT/s × 8 B = 43,776 MB/s ≈ 43.78 GB/s`（十进制；`40.77 GiB/s`）。

这是 **DQ 数据线每秒能传的理论字节总数（读+写共用）**，在任何拷贝场景下都不可能 100% 达到。

**两种测试程序的打印口径不同，直接对比差一倍：**

| 工具 / 指标 | 打印数字代表什么 | 换算成 DRAM 双向总流量（R+W） |
|---|---|---|
| `tinymembench` 的 `C copy backwards` / `standard memcpy` / `C copy prefetched` | **每秒拷贝的字节数**（单向拷贝吞吐） | **≈ 打印值 × 2** |
| `tinymembench` 的 `standard memset` / `fill` | 每秒写入的字节数（纯写） | **≈ 打印值 × 1** |
| `bw_stress` 的 `libc-memcpy` / `NT-Copy`（`mode >= 2`，代码乘了 `mult=2.0`） | **DRAM 读+写双向合计流量** | **= 打印值本身**（÷2 才是拷贝字节数） |
| `bw_stress` / 汇编流式测试的 `Read-ldnp` / `Write-stnp` | **1× 纯读 或 纯写 单向字节速率** | 纯读 = 打印值（读）；纯写 = 打印值（写） |

举例核对（口径完全一致、互相印证）：
- `tinymembench standard memcpy` = `13,140.5 MB/s` 拷贝字节速率 → 对应 DRAM 双向流量约 **26.28 GB/s**。
- 汇编级非临时拷贝在 **2×A76** 下打印双向流量 `28.08 GB/s`（R = 14.04、W = 14.04 GB/s）→ 对应拷贝字节速率为 **14.04 GB/s**（多核并发，略高于单核 `memcpy` 的 13.14 GB/s，符合预期）。

---

## 2. 实测到的平台吞吐极限图谱（统一同机实测）

测试条件：CPU governor 锁 `performance`、DMC governor 锁 `performance`（`cur_freq = 2736000000`，`vdd_ddr_s0 = 875 mV`、`vdd_log_s0 = 750 mV`），缓冲区远大于 L1/L2/L3 缓存，非临时指令 `ldnp`/`stnp` 用汇编写死以排除编译器优化差异。

### 2.1 纯读（`ldnp`，绕过缓存分配）

| 核组合 | 纯读带宽 | 占引脚理论峰值比例 |
|---|---|---|
| 1× A76 大核 | **19.04 GB/s** | 43.5% |
| 2× A76 大核 | **24.94 GB/s** | 57.0% |
| **4× A76 大核** | **26.81 GB/s**（最高） | **61.2%** |
| 4× A76（关闭 THP 透明大页对照） | 26.78 GB/s | 61.2%（无差别） |
| 8 核全开（4×A76 + 4×A55 小核） | **23.91 GB/s** | 54.6%（小核拖后腿） |

### 2.2 纯写（`stnp`，非临时写）

| 核组合 | 纯写带宽 | 说明 |
|---|---|---|
| **1× A76 大核** | **29.14 GB/s** | **只用 1 个大核纯写就已经封顶了！** |
| 2× A76 大核 | 28.12 GB/s | 增加核数不再提高 |
| 4× A76 大核 | 28.39 GB/s | 同上 |
| 8 核全开（混入 A55） | **24.40 GB/s** | 小核参与反而下降 |

旁证：`tinymembench` 的 `standard memset` 同机测得 **`29,948.9 MB/s`（≈ 29.95 GB/s）**。两条独立测试路径一致表明：**纯写约 `29–30 GB/s` 是当前内存控制器/DRAM 写路径的下游吞吐天花板，瓶颈根本不在 CPU 核心数量或发射能力。**

### 2.3 拷贝与混合读写并发

| 负载模式 | 实测结果（双向总流量） | 关键观察 |
|---|---|---|
| 非临时拷贝 1×A76 | **24.81 GB/s**（R=12.41 / W=12.41） | 单核受 MSHR 限制 |
| **非临时拷贝 2×A76（最佳）** | **28.08 GB/s**（R=14.04 / W=14.04） | 折合拷贝字节速率 **14.04 GB/s** |
| 非临时拷贝 4×A76 | 25.29 GB/s | 超过 2 核后多核争抢反而略降 |
| 分离并发 `1R + 1W`（1 核纯读 + 1 核纯写） | **28.89 GB/s**（但 R=8.04 / W=20.85） | 总流量虽高，但**读严重被写饥饿**，不适合对称应用 |
| 分离并发 `2R + 2W` | **27.27 GB/s** | 双向混跑同样收敛在 ~27–28 GB/s |
| 分离并发 `4R + 4W` | 20.75 GB/s | 线程过多总线转向开销加剧 |
| `tinymembench C copy backwards`（单线程 C） | 拷贝 `12,422.2 MB/s`（≈ 双向 24.84 GB/s） | 原生 7.3 基线为 `9,526.3 MB/s`，**提升 +30.4%** |

### 2.4 实测过但**基本无收益**的“常见优化偏方”

- **开/关 THP（透明大页）**：纯读 26.78 vs 26.81 GB/s，差异在误差内，无收益。
- **把中断（IRQ）亲和性改绑到 A55 小核（CPU 0–3）**：与默认亲和性相比数值持平或略低，无提升（测试后已恢复原值）。

---

## 3. 为什么达不到 43.78 GB/s（三层物理原因）

1. **DRAM 协议硬开销（吃掉约 10–15%）**
   周期刷新（tREFI，约占 3–5%）、读写切换时的双向总线 turnaround（tWTR / tRTW）、行未命中时的预充电/激活时序（tRC/tRP）、bank group 交错限制。这决定了任何 DDR 控制器有效利用率天花板通常在理论线速的 **80–90%**（对理想纯流式控制器而言）。
2. **RK3588 内存子系统当前配置下的通路效率上限**
   实测纯写 1 个核就能跑满 ~29 GB/s 且加核不增，混合拷贝总流量收敛在 ~28 GB/s——说明约束在 **DDR 控制器调度 / MSCH 读延迟配置 / NoC 仲裁与 QoS / DSU 出口时钟**，而不在 CPU 核数。当前 BSP 精简驱动未开启 MSCH read-latency 精细调优（SIP 子命令 `SET_MSCH_RL = 0x0a`）、未调整 NoC `qos@` 优先级，也未启用瑞芯微 SLC（系统级缓存）。
3. **单线程 C 拷贝受 CPU 核 MSHR 深度限制（Little's Law）**
   单核 `C copy backwards` 只有 `12.42 GB/s` 拷贝字节速率，是因为单个 A76 核 L1/L2 同时能挂起的 cache-line 缺失请求（MSHR outstanding 数）有限：在内存延迟 ~80–100 ns 下，约 16–20 个未决 64B 请求只能支撑 ~12–16 GB/s 的单核拷贝带宽。**这不是 DRAM 频率低造成的——把 DDR 再超 500 MHz，单线程 C 拷贝也几乎不会变快。** 只有用多核并发或非临时流式指令（减少缓存层级占用、提高并行度）才能绕过它。

---

## 4. 立即可用的零风险优化（项目已默认开启或一行命令生效）

1. **锁最高 DDR 频率与电压（本项目镜像已默认做到）**
   - 设备树中 `dmc` 的 `governor = "performance"`，最高档 OPP 对应官方推荐电压 `center=875 mV / mem=750 mV`。
   - 若用户手动改成了 `simple_ondemand`（它会空闲降到 **528 MHz**、负载来才拉回 2736 MHz，已实测切频真实生效），跑带宽测试或低延迟内存任务前建议切回：
     ```bash
     echo performance | sudo tee /sys/class/devfreq/dmc/governor
     ```
     想要平时省电、用时自动升频则保留 `simple_ondemand`（`upthreshold=40` 下重载 1 秒内拉回满频）。
2. **CPU 大核绑核与线程数选择（应用层最有效的收益）**
   - 内存带宽敏感线程**只用 4 个 A76 大核（CPU 4–7）**，用 `taskset -c 4-7 <程序>` 或代码内 `pthread_setaffinity_np` 绑核；**不要把内存密集型多线程摊满 8 核**（实测混入 A55 后吞吐从 ~28 GB/s 掉到 ~24 GB/s）。
   - 推荐线程数：**纯写 1–2 个 A76 就够**；**纯读 2–4 个 A76**；**拷贝/读写混合优先试 2 个 A76 非临时拷贝**。
3. **算法/代码层使用非临时访存（`ldnp`/`stnp` 或编译器 `__builtin_nontemporal_store`/NEON 非临时 intrinsic）并做循环展开**
   避免普通 cached store 带来的 cache line RFO（先读后写放大），让单核纯写直接逼近 ~29 GB/s 的下游上限。
4. **NPU 频率（按用户原则不放进本项目补丁，开机后在系统里调）**
   原镜像内核本来就带 NPU devfreq 驱动（`rocket`），官方最高 OPP 为 **1.0 GHz / 850 mV**（设备 `/sys/class/devfreq/fdab0000.npu`）。需要 NPU 满血跑推理时开机后执行 `echo performance | sudo tee /sys/class/devfreq/fdab0000.npu/governor` 即可，无需改镜像。

---

## 5. 还想继续往 43.78 GB/s 靠近的三条进阶路线（潜力 vs 风险）

以下方向**尚未在默认镜像中启用**，属于需要单独做受控实验的研究项。不要对生产/日常使用盲试。

### 方向 A：NoC QoS 与 MSCH 内存调度器参数调优（中等风险，最值得尝试）

- **目标瓶颈**：混合读写时读写总线转向冲突、读请求被写突发饥饿（实测 `1R+1W` 中读只有 8 GB/s），以及纯读未决事务深度未拉满。
- **手段**：
  - 瑞芯微官方内核驱动（我们已通过 CI 从 `rockchip-linux/kernel` 拉取的 `rockchip_sip.h`）提供 `ROCKCHIP_SIP_CONFIG_DRAM_SET_MSCH_RL`（SMC 子命令 `0x0a`），用于调整内存调度器读延迟阈值（MSCH read latency），影响读写仲裁倾向。
  - RK3588 NoC 各主设备端口有 `qos@...` 寄存器组（DSU/CPU 集群端口的 `read_qos`/`write_qos` 优先级、`urgency` 模式），控制 A76 集群在 NoC 仲裁中的优先级和未决事务并发度。
- **正确做法**：写成带 `module_exit` 的标准内核调试模块，通过模块参数或 debugfs 暴露，**绝不走 `/dev/mem`**；默认不修改任何寄存器（`dry-run` 模式先只读导出当前值），然后每次只改一项、小步递增，跑 `bw_stress` 误码校验与死机监控。观察纯读能否从 26.8 往 30 GB/s 推、混合 R+W 能否突破 28 GB/s。
- **风险**：写错 QoS/MSCH 值可能让 NoC 总线互锁，现象是系统直接卡死、SSH 无响应，只能硬重启（不损坏 eMMC 数据，但浪费时间）。因此默认关闭、用户在场确认后再逐项试。

### 方向 B：提升 DSU 总线时钟 `sclk_dsu` → `aclkm_dsu`（中高风险，直击 A76 出口瓶颈）

- **现状**：在时钟树中，`aclkm_dsu`（DSU 访问内存的主口时钟）固定是 `sclk_dsu / 2`（分频器只读改不了）。当前 `sclk_dsu = 1188 MHz`（挂在 GPLL 上），所以 **`aclkm_dsu = 594 MHz`**（这正是之前系统检查中 `aclkm_dsu = 594 MHz` 的由来，不是缺驱动，而是分频后固定值）。
- **潜在空间**：RK3588 TF-A（BL31）的时钟代码支持 SCMI 下 DSU 时钟 `set_rate` 走 **DSU PVTPLL**（独立锁相环）路径。如果能安全把 `sclk_dsu` 从 1188 MHz 提到 ~1400–1500 MHz，则 `aclkm_dsu` 可从 **594 MHz 升到 ~700–750 MHz**，直接抬高 A76 大核簇访问内存的总线频率上限，有望同时改善单核/少核内存带宽和纯读吞吐。
- **前置条件与风险**：
  - 必须先核对 TF-A 源码中 `DSU` PVTPLL 频率表以及对应 OPP 电压表，确认当前 CPU/DSU 电源域电压是否够高（升频不升压是死机最常见原因）；
  - 还需确认 Orange Pi 7.3 内核的 SCMI clock 驱动是否允许对该时钟 ID 调 `set_rate`（若被标为 critical 或未开放，只能在 BL31/U-Boot 早期改表，改动风险更大）；
  - 一旦频率超过当前电压承受极限，CPU 簇会**瞬间卡死，只能硬重启**。只适合在用户明确授权、并且做好物理重启准备的前提下做专项实验，**不建议写进默认镜像**。

### 方向 C：继续超 DDR 频率本身（直接抬高理论线，但已证伪不建议）

- 43.78 GB/s 理论线随 DDR 频率线性增长；但 `lp5_freq=2750`（实锁 2736 MHz）已经是官方给这块 LPDDR5 颗粒的最高档参数。
- 我们实测 **3200 MHz 在重载下死机**，说明颗粒/板级布线/电压已到极限附近。再超频只会牺牲 0 误码稳定性换瞬时跑分，没有意义。

---

## 6. 一句话结论

- **现实可达的吞吐平台**：在官方最高 DDR 档位（2736 MHz 实锁）下，**纯写 ~29–30 GB/s、纯读 ~26.8 GB/s、混合/拷贝双向总流量 ~28 GB/s（相当于每秒拷贝 ~14 GB）** 就是当前内存控制器与固件配置下的稳定极限区间。
- **用户态怎样拿满它**：DMC/CPU governor 设 `performance` + 只用 **2–4 个 A76 大核**（拷 **2×A76 非临时拷贝**）+ **`ldnp`/`stnp` 非临时访存**，就能逼近上面这个实测上限，不需要任何超频或危险操作。
- **再往上的余量**：想突破 ~28 GB/s 混合吞吐天花板，最有价值的方向是 **方向 A（MSCH 读延迟 / NoC QoS 精细调优）** 和 **方向 B（DSU `sclk_dsu` 提频把 `aclkm_dsu` 从 594 MHz 提上去）**。两者都有硬死机（需硬重启）的可能，适合做成独立的、默认关闭的可选实验工具单独验证，而不是无保护地塞进开箱即用的镜像。


---

## 7. 第二轮补充实测：硬件 PMU 计数器验证、governor 与缓存分层（2026-12-23，真机）

> 本节数据全部来自真机第二轮受控实验，并用**内存控制器自带硬件性能计数器**交叉核对。本节结论修正并替代第 5 节中尚未经源码/硬件验证的部分假设（如 MSCH/SLC 猜想）。

### 7.1 如何零风险读取 DRAM 真实读写字节数（无需模块、无需 `/dev/mem`）

7.3 内核中的 `rockchip-dfi` 驱动（`rockchip,rk3588-dfi`）注册的是一个标准 **`perf` PMU 设备**，在 sysfs 中名为 **`rockchip_ddr`**：
- 路径：`/sys/bus/event_source/devices/rockchip_ddr/`
  - `type`：本机实测为 `10`（运行时读取文件获得，勿硬编码）；
  - `cpumask`：本机实测为 `4`（`perf_event_open` 时必须把 `cpu` 参数设为该 cpumask 中的 CPU、`pid=-1` 系统级计数；若 `pid != -1` 驱动 `event_init` 返回 `-EINVAL`）；
  - 事件号 `config`（`format/event = config:0-7`）：`0x0` = cycles，`0x1` = `read-bytes`（读字节），`0x2` = `write-bytes`（写字节），`0xb` = `bytes`（总字节）；返回值已是**精确字节数**（驱动内部按 `access × burst_len × buswidth` 折算）。
- **关键坑（源码证实）**：驱动声明了 `PERF_PMU_CAP_NO_EXCLUDE`，因此 `perf_event_attr` 里 **所有 `exclude_user` / `exclude_kernel` / `exclude_hv` / `exclude_idle` / `exclude_guest` 位必须全为 0**，否则内核 `perf_event_open` 直接返回 `EINVAL`（我们源码读到 `kernel/events/core.c` 的显式判断 `if (pmu->capabilities & PERF_PMU_CAP_NO_EXCLUDE && event_has_any_exclude_flag(event)) return -EINVAL`）。
- 用标准 `perf_event_open` 系统调用（arm64 系统调用号为 `__NR_perf_event_open` = **241**，使用 `<sys/syscall.h>` 宏即可）打开后用 `ioctl(fd, PERF_EVENT_IOC_RESET / ENABLE / DISABLE)` 包住计时区间即可读取硬件 DRAM 字节流量。全程只走标准 perf 子系统，不加载任何模块、不碰任何物理地址。

### 7.2 PMU 验证后的 DRAM 引脚真实带宽（CPU `performance`、DMC `performance`）

测量方法：每线程独立缓冲区切片（默认 32 MiB/线程，远大于 L1/L2/L3），每组测试跑 3 次取中位数，同时记录墙上吞吐与 `rockchip_ddr` PMU 的 `PMU_R` / `PMU_W` 硬件字节速率。**所有拷贝测试每次均做完整 `memcmp` 回读校验（下表全部为 `verify=OK`）**。

#### 纯读（墙上 GB/s vs 硬件实测 DRAM 读 GB/s）

| 访存方式 | 线程数（均为 A76 大核 CPU 4–7） | 墙上吞吐 GB/s | **PMU 实测 DRAM 读 GB/s** | 备注 |
|---|---|---|---|---|
| `ldp` 普通读（无预取） | 1 | 16.77 | 15.63 | 单核基线 |
| `ldnp` 非临时读（无预取） | 1 | 16.56 | 15.43 | 单核基线 |
| **`ldp` + `prfm pldl1keep` 提前 1024B** | **1** | **19.15** | **17.82** | **单核真实 DRAM 读提升 +15.5%（15.43 → 17.82）！** |
| `ldp` + `prfm pldl1keep` 提前 512B | 1 | 18.10 | 16.85 | 预取距离 512–1024B 最佳；4096B 过远反而掉到 ~12 GB/s |
| `ldp`（无预取） | 2 | 24.21 | 23.41 | |
| **`ldp` + `prfm` 1024B** | **2** | **26.26** | **25.40** | **只用 2 个 A76 就能跑到 4 核 ~97% 的读带宽** |
| `ldp`（无预取） | 4 | 26.30 | **26.02** | 4 线程纯读硬件 DRAM 流量封顶 ~26 GB/s |
| `ldnp`（无预取） | 4 | 26.28 | 26.00 | 非临时读与缓存读纯读带宽一致 |

**排除掉的伪优化（经 PMU 与验证检验）**：
- **多流跨步 MLP（单核内交错 2 或 4 条相距数 MiB 的流）**：`MLP4` 单核反而掉到 **10.65 GB/s**（PMU 10.19 GB/s）。原因是跨流间距取 `slice/4 = 8 MiB` 这种大 2 的幂跨步，正好踩中 DRAM bank 映射与 TLB 冲突。A76 自带的 L2 硬件预取器处理顺序流已经很高效。
- **多核纯读极限**：无论 `ldp` 还是 `ldnp` 或加 `prfm`，4 个大核 PMU 读流量都在 **25.4–26.0 GB/s**（峰值 26.8 GB/s 区间），**不会突破 ~26–26.8 GB/s 的 DRAM 读路径天花板**。

#### 纯写与拷贝（`verify` 全部 OK 的有效行）

| 负载 | 线程数 | 墙上值 | **PMU 硬件 DRAM 流量** | 说明 |
|---|---|---|---|---|
| 纯写 `stnp` | 1 | 29.68 GB/s | `PMU_W` = **27.58 GB/s** | 加核不再提升（2 线程 PMU_W 同为 27.58 GB/s） |
| `libc memcpy` | **2** | **14.09 GB/s 拷贝** | R=13.85 + W=14.01 = **27.86 GB/s 双向** | **glibc `memcpy` 内部已对大块拷贝用非临时存储，效果与手搓汇编几乎一致** |
| `ldnp` + `stnp` 直接非临时拷贝 | **2** | **14.15 GB/s 拷贝** | R=14.12 + W=13.77 = **27.89 GB/s 双向** | 与 2 线程 `libc memcpy` 只差 0.4%（测量误差内） |
| `ldnp`/`stnp` 拷贝 + `prfm` 预取源 | 2 | 13.47 GB/s 拷贝 | R=13.18 + W=13.48 | **负优化**：边预取进缓存边非临时写，白多走一遍缓存流量 |
| 目标缓冲相对源偏移 +128B（消除缓存组同映射） | 2 | 14.06 GB/s | R=14.04 + W=13.70 | 与偏移 0 相比无显著差异（不是瓶颈） |
| L1 中转缓冲“先块读后块写”攒批拷贝（B=512B–4096B） | 1/2/4 | 最好 `B=512`、2 线程 **14.16 GB/s** | R+W ≈ 27.99 GB/s | **最好也只是与直接拷贝打平**，B 更大反而掉到 ~13 GB/s。说明 RK3588 内存控制器已经在硬件层面做请求重排与突发合并，软件攒批绕不过硬件调度还白多一趟 L1 读写 |

> **测试中数据校验的价值实例**：测试块大小设为 `B=256B` 时，墙上一度显示“25.27 GB/s（4 线程）”，但 **PMU_W = 0.01 GB/s 且 `verify=FAIL`**——原因是辅助汇编块循环最小步长为 512B，`256 & ~511 = 0` 导致循环根本没执行拷贝（空循环刷出的假高带宽）！这再次印证：**任何内存带宽测试必须同时做数据正确性回读校验，否则空循环/缓存欺骗都能刷出漂亮假数字**。

#### 结论（硬件计数器证实）
在官方最高 DDR 参数（PLL 实锁 2736 MHz）和官方电压（875/750 mV）下，平台 DRAM 通路的真实物理上限就是：
- **纯读**：硬件 DRAM 读流量 **~26 GB/s**（峰值区间 ~26–26.8 GB/s）；
- **纯写**：硬件 DRAM 写流量 **~27.6 GB/s**（墙上 ~28–29.7 GB/s）；
- **混合拷贝**：硬件 DRAM 读+写总流量 **~27.9–28 GB/s**（对应每秒拷贝 **~14.1 GB**）。
这相当于 43.78 GB/s 引脚理论线的 ~60–64%。再往上的瓶颈在内存控制器/DSU 通路配置本身，**用户态指令/预取/攒批已无法突破这条线**。

### 7.3 修正第 5 节的推测：MSCH、NoC QoS、SLC、DSU 时钟源码核查结果

我们对上游源码（含从 `rockchip-linux/kernel` 官方仓库拉取的 `develop-6.1` 驱动源码与真机 DT/sysfs）做了核查，修正之前未经验证的猜想：

1. **MSCH read-latency（`SET_MSCH_RL = 0x0a`）不是 CPU 带宽旋钮**：在瑞芯微官方 BSP `rockchip_dmc.c` 中，`set_msch_readlatency` 只在 `rk3399_dmc_init` 和 `rk3528_dmc_init` 中挂载（**RK3588 分支没有挂载此接口**），其用途是给显示控制器 **VOP 防欠载**设置读延迟表（`vop-pn-msch-readlatency`），而不是给 CPU 内存访存提带宽。因此**不应把它作为提升 CPU 带宽的手段去试写**。
2. **RK3588 没有独立的 SLC（系统级缓存）驱动缺失问题**：在 BSP 源码和 RK3588 DTS 中检索不到 SLC 控制器节点或驱动。RK3588 的末级缓存就是 DSU 内部的 **3 MB L3**（每核另有 512 KB 私有 L2、64 KB L1D），硬件/BL31 已在管理它，不存在“开启 SLC 驱动就解锁带宽”的空间。
3. **`CONFIG_INTERCONNECT` 与 NoC `qos@` 节点现状**：开启 `CONFIG_INTERCONNECT=y` 只是启用了通用互联框架。真机 `/sys/kernel/debug/interconnect/interconnect_summary` 为**空表**（0 个 provider），因为 `rk3588-base.dtsi` 中的几十个 `qos@...` 节点 `compatible = "rockchip,rk3588-qos", "syscon"` **在 7.3 内核中没有任何驱动绑定**（真机读这些设备 `/sys/.../driver` 为空）。向未由驱动接管的 NoC QoS 寄存器盲写优先级有总线死锁风险，为遵守“安全前提”**本项目不做任何写操作**。
4. **DSU 总线时钟 `sclk_dsu` 的危险耦合（源码证实为何不宜动）**：`clk-rk3588.c` 中 `aclkm_dsu`、`aclkmp_dsu`、`aclks_dsu` 确实是 `CLK_DIVIDER_READ_ONLY`（只读分频），但 `sclk_dsu` 下还挂着 **`periph_dsu` → `tsclk_dsu` / `cntclk_dsu` 定时器时钟**。强行通过 `clk_set_rate` 改变 `sclk_dsu`（1188 MHz，父时钟 GPLL）不仅有总线死锁风险，还可能改变定时器时钟速率导致系统时间/clocksource 走时错误。同时 SCMI 时钟 `scmi_clk_dsu`（ID 1）是另一个由固件管理的 DSU 核心/域时钟，不等于 `sclk_dsu`。因此本轮**未做任何时钟频率写入实验**，仅做只读时钟树查看。

### 7.4 真正安全且收益巨大的发现：CPU governor 对“突发内存负载”的巨大影响

**先说结论**：原系统默认的 CPU governor 是 `ondemand`（空载时 A76 降到 1.2 GHz、A55 降到 1.0–1.2 GHz）。对于**持续满载跑分**（如 `tinymembench` 长循环），`ondemand` 会自动升到满频，带宽与 `performance` **完全相同**；但对于**真实业务中常见的“间歇性内存突发访问”（跑一小段内存操作后停顿/做别的事，过一会儿再跑）**，`ondemand` 的频率爬坡滞后会损失 **45%–60%** 的内存吞吐！

注意：RK3588 的 `cpufreq-dt` 在本板上分为 **三个调频 policy**（写 governor 时要同时覆盖所有 `policy*`，不要只改 `cpu0`）：
- `policy0`：CPU `0 1 2 3`（4 个 A55 小核）
- `policy4`：CPU `4 5`（前两颗 A76 大核）
- `policy6`：CPU `6 7`（后两颗 A76 大核）

#### 实测：停顿 150 ms 后突发读取 64 MiB 的完成时间（每轮重复多次取中位数，完全可复现）

| 各 policy 的 governor 设置（顺序：`policy0` / `policy4` / `policy6`） | 单线程读 64 MiB（绑 CPU 4） | 4 线程读（绑 CPU 4–7，各 16 MiB） |
|---|---|---|
| `ondemand / ondemand / ondemand`（**系统默认**） | **5.08 ms（13.2 GB/s）** | **4.20 ms（16.0 GB/s）** |
| `schedutil / schedutil / schedutil` | **5.10 ms（13.2 GB/s）**（无改善） | **3.86 ms（17.4 GB/s）**（改善很小） |
| `ondemand / performance / performance`（只锁大核，小核 `ondemand`） | ~4.98 ms（13.5 GB/s） | **4.16 ms（16.15 GB/s）**（**几乎无提升！**） |
| **`performance / ondemand / ondemand`（只锁小核 policy0 为 performance，大核仍 `ondemand`）** | — | **2.72 ms（24.70 GB/s）**（**大核保持 `ondemand` 也几乎跑满突发带宽！**） |
| **`performance / performance / performance`（全部 `performance`）** | **3.49–3.64 ms（18.5–19.2 GB/s）** | **2.64–2.66 ms（25.3–25.4 GB/s）** |

**关键机理（已用四组合交叉对照证实）**：
- **多线程突发带宽卡在小核簇 `policy0` 的 governor 上**：只把大核 `policy4`/`policy6` 设为 `performance` 没用（仍 ~16 GB/s）；只把 `policy0` 设为 `performance` 时，即使大核保持 `ondemand`，突发读取也能达到 **24.7 GB/s**（接近理论平台极限）。原因指向 BL31/SCMI 固件把 DSU 一致性互联总线的电源/性能状态与小核簇 `cpul` 调频域耦合——小核簇在低频率状态时，穿过 DSU/L3 一致性点的内存事务通路也跟着降速（`clk_summary` 中的 `scmi_clk_dsu` 显示缓存值 1.8 GHz 不反映这一内部状态调整）。
- **单核突发想要满速则需要全部 `performance`**：单核突发读取在 `policy0=performance` 下约 15.1 GB/s，全部 `performance` 时约 **18.5–19.2 GB/s**（比默认 `ondemand` 的 13.2 GB/s 快 **~45%**）。
- **`schedutil` 对内存突发也不灵**：`schedutil` 看的是指令利用率反馈，对内存停顿型负载响应同样慢（4 线程只有 17.4 GB/s）。

对照持续满载 `tinymembench`（同一份二进制，原生 GCC 编译）：
| Governor | `C copy backwards` | `standard memcpy` | `standard memset` |
|---|---|---|---|
| `ondemand`（此前实测） | 12,422.2 MB/s | 13,140.5 MB/s | 29,948.9 MB/s |
| `performance`（本次实测） | 12,432.6 MB/s | 13,131.5 MB/s | 29,922.3 MB/s |
持续跑分两种 governor 结果完全相同（`ondemand` 在持续负载下已升到 2.4 GHz），单线程 `C copy backwards` ~12.4 GB/s 确实是**延迟/MSHR 受限**而非 CPU 频率受限。

#### 零风险实用建议（不需要改内核、不需要超频）
- 跑**持续**满载任务时 governor 怎么设都一样，保持默认 `ondemand` 更省电。
- 如果你的业务是**对延迟/瞬时带宽敏感的间歇性负载**（实时推理帧处理、视觉采集处理流水线、游戏、交互式数据处理），可以在跑任务期间临时把 `policy0`（小核簇）或全部 policy 切到 `performance`，任务结束后切回 `ondemand`：
  ```bash
  # 开启满血突发响应（全部 policy，单核+多核突发都快）：
  for p in /sys/devices/system/cpu/cpufreq/policy*/scaling_governor; do echo performance | sudo tee "$p" >/dev/null; done
  # 恢复默认省电（只需一行）：
  for p in /sys/devices/system/cpu/cpufreq/policy*/scaling_governor; do echo ondemand | sudo tee "$p" >/dev/null; done
  ```
  若只关心 4 大核并发吞吐且想稍微省一点大核空载电，仅设 `policy0` 为 `performance` 就能拿到 ~24.7 GB/s 的 4 核突发带宽。以上均为标准内核 cpufreq sysfs 接口，**热切换、零风险、随时可恢复**，本项目未强制把它做成开机永久修改（留给用户按负载场景选择）。
  也可以用仓库自带的包装脚本自动临时切换并在退出/中断时恢复（无需手动恢复）：`sudo bash bench/run_with_perf.sh --cpus 4-7 -- <你的程序>`（已在真机验证命令内为 `performance`、退出后恢复 `ondemand`）。

### 7.5 比 DRAM 更大的真实带宽池：把算法工作集装进 L2/L3 缓存（缓存分块 Tiling）

对于真实计算（AI 推理算子、矩阵乘、图像卷积、特征匹配），**你根本不需要一直去搬 DRAM 的 26–28 GB/s**——如果把数据分块到能装进 CPU 私有 L2 缓存的大小，访存带宽会直接翻数倍！

实测单核 A76（绑 `cpu4`）在同一个缓冲区上反复循环读取（稳态）的带宽阶梯（本板缓存实测：L1D **64 KB/核**、L2 **512 KB/核 私有**、L3 **3 MB 八核共享**）：

| 工作集大小 | 驻留缓存层级 | 普通缓存读 `ldp` 带宽 | 非临时读 `ldnp` 带宽 | 对比 |
|---|---|---|---|---|
| **64 KB** | L1D（接近装满） | **111.37 GB/s** | 112.72 GB/s | 片上 L1 带宽极高 |
| **384 KB**（装得进 512 KB 私有 L2） | **L2** | **42.11 GB/s** | **25.71 GB/s** | **普通 `ldp` 比 `ldnp` 快 64%！** 数据已在 L2 时 `ldnp` 仍强行去 DRAM 搬，反而慢得多 |
| 1.5 MB（超过 512 KB L2，在 3 MB L3 内） | L3（单线程无预取受 L2 缺失延迟限制） | 17.42 GB/s | 18.51 GB/s | 单线程无预取下 L3 命中也受 MSHR 限制；配合预取/多核更好 |
| 4 MB（略超 3 MB L3） | L3 + DRAM | 19.72 GB/s | 17.21 GB/s | |
| **32 MB**（完全在 DRAM） | **DRAM** | 14.83 GB/s（加 `prfm` 单核到 ~17.8 GB/s，4 核 ~26 GB/s） | 15.12 GB/s | 掉到 DRAM 通路极限 |

**给开发者的黄金法则**：
1. **分块（Tiling / Blocking）尺寸按每个 A76 核 ≤ 384 KB 设计**（比如矩阵分块 tile 控制在 256–384 KB，刚好放进该核私有的 512 KB L2，给栈/其他数据留出余量）。一个核在 L2 里就能跑出 **~42 GB/s**，4 个 A76 各自处理自己 L2 内的独立数据块时，聚合有效带宽可达 **150 GB/s 量级**，远超 DRAM 引脚的 26–28 GB/s！
2. **L2 内常驻的计算用普通 `ldp`/`stp` 或标准 `memcpy`**，**只在最后一次写出结果到不再访问的大缓冲、或处理远大于缓存的纯流式数据时才用非临时 `ldnp`/`stnp`**。把 `ldnp` 用在 L2 能装下的热数据上会白白多损失 ~40% 性能。
3. 纯流式读无法分块进缓存时，**在代码里加 `prfm` 预取（`__builtin_prefetch(ptr + 1024, 0, 3)`，提前 512–1024 字节）** 可将单核 DRAM 读从 15.4 GB/s 提到 **17.8 GB/s（+15.5%）**；多线程纯流式读用 **2–4 个绑在 A76（CPU 4–7）上的线程**即可拿到全部 ~26 GB/s DRAM 带宽，没必要堆 8 核。
