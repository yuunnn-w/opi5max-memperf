# 内存与 NPU 基准测试方法、口径换算与 A/B 记录表

## 1. 为什么不能直接拿“43.78 GB/s”做 CPU 跑分目标

在官方最高 DDR 参数（`lp5_freq=2750`）下：

- LPDDR5 WCK = **2736 MHz**（DDR PLL 步进取整后的实际锁点），等效数据传输率 **5472 MT/s**。
- 物理总线宽度 = 4 通道 × 16-bit = **64-bit = 8 Byte**。
- **引脚理论峰值带宽** = `5472 × 8 = 43776 MB/s ≈ 43.78 GB/s`（十进制；按 GiB 算为 `40.77 GiB/s`）。

这是 **DQ 数据线每秒能打出的理论位数**，不含控制器刷新（tREFI）、总线 turnaround（读↔写切换总线方向转换）、行激活冲突、ECC/ODT、NoC 仲裁和 CPU 缓存/预取限制。**没有任何 CPU `memcpy` 或读写在真实 SoC 上能持续跑满 100% 引脚峰值**。业界衡量是否发挥内存系统性能，通常拿 SkatterBencher 这类官方 BSP 平台实测曲线做参照（2736 MHz 时 `C copy backwards` 约 15.7 GB/s，折算双向 DRAM 流量约 31 GB/s，相当于引脚峰值的 ~70%）。

---

## 2. 测试口径与换算关系（务必统一，否则数字会差一倍）

1. **tinymembench 的 `copy` 类指标**（如 `C copy backwards`、`standard memcpy`）：
   官方源码输出说明：“show how many bytes can be copied per second (**adding together read and written bytes would have provided twice higher numbers**)”。
   - 报告值 = **每秒拷贝的字节数**（例如 `9526 MB/s` = 9.53 GB/s 拷贝）。
   - 换算到 DRAM 总线读+写总流量：`DRAM R+W (GB/s) ≈ 拷贝值 × 2`（未扣除缓存命中部分；测试缓冲区远大于 L1/L2/3MB L3 缓存时近似成立）。
2. **`bw_stress` / `bw_clean` 与 DFI 硬件计数**：
   - 纯读测试的 DRAM 读流量直接就是读带宽（理想情况下写为 0，若有缓存写回应扣除少量写流量）。
   - 纯写测试若使用非临时（non-temporal）写指令绕过 cache 直接写内存，DRAM 写带宽接近引脚写效率；普通 cached 写还伴随 cache line 分配（read-for-ownership，除非用 full-line 写/非临时写优化），所以 `C fill` 等纯写报告值和 DRAM 实际写流量口径要看是否非临时写。
   - 项目测试报告同时给出 **软件指标（如 `C copy backwards` MB/s）** 和 **多核持续吞吐（GB/s）**，不混用单位。

---

## 3. 测试前准备

### 3.1 环境与供电检查

- 每次刷机测试前确认板上跑的是正确的内核和根分区（避免误登到局域网里其他同型号 Orange Pi 板子——局域网内若有多块板子，**先用 MAC 地址核对**，本 16GB 板 WiFi MAC 为 `<BOARD_NET_ID>`、有线 MAC 为 `<BOARD_NET_ID>`，并在 SSH 登录后核对 `uname -r`、`cat /sys/firmware/devicetree/base/model`、`findmnt /`）。
- 确认 eMMC 根分区空间充足、`cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor` 正常。
- 供电稳定（2750 档 + NPU 锁 1 GHz 会增加功耗，务必用足功率电源），环境温度相对稳定。

### 3.2 把测试程序放到板子上

在仓库根目录执行（Linux/Git Bash 有 `scp` 时）：

```bash
scp -r bench root@<板子IP>:/root/memperf_bench/
```

`run_bench.sh` 获取 `tinymembench` 的优先级为：`TINYMEMPREBUILT` 环境变量指定的预编译二进制 → 系统已安装的 `tinymembench`（如 `sudo apt install -y tinymembench`）→ 自动从上游 <https://github.com/ssvb/tinymembench> 固定 commit `a2cf6d7e382e3aea1eb39173174d9fa28cad15f3` 下载源码在板端编译。**仓库内不再存放任何第三方源码压缩包**（也可参考 `manifest.json` 中 `tinymembench` 条目核对来源）。

在板子上直接执行：

```bash
sudo apt-get install -y build-essential tinymembench   # 推荐，若板子已联网
cd /root/memperf_bench
sudo bash run_bench.sh
```

`run_bench.sh` **只使用标准 gcc、sysfs、devfreq 与内存应用层代码，绝不使用 `/dev/mem` 访问任何寄存器**，运行结束会恢复测试前的 CPU governor。

---

## 4. 建议的 A/B 实验矩阵

本项目的完整修补方案通过 `python scripts/build.py --ddr 2750`（或 `sudo bash scripts/build_upstream.sh --ddr 2750`）从上游构建。逐组对比时用 RKDevTool 在 Loader/MaskROM 模式下把整片 `.img` 烧录到 eMMC 测试（不要用“只替换运行中系统的 `/boot` 内核”代替整片刷写来测固件变量，因为 BL31 和 DDR blob 都在 eMMC 前 30MB 扇区里，必须整片烧写才生效）：

| 组号 | 构建/镜像方式 | DDR 参数 | BL31 | 内核与 DMC | 测试目的 |
|---|---|---|---|---|---|
| **A0** | Orange Pi 官方原版 `.img`（SHA 与官方 `.sha` 相符） | 原厂档位（实锁或出厂参数） | 上游 `next` 出厂 BL31 | 原厂 7.3.8，无 DMC devfreq | **原厂基线** |
| **A1** | `build_upstream.sh --ddr 2750` 后，在板端临时对比 governor，或研究时手动在 `orangepi-build` 保留 mainline BL31（`apply_overlay` 前备份 `lib.config` 改 `MEMPERF_BL31_ELF=""`） | 2750 | mainline TF-A（若未换官方 BL31） | 补丁内核（DMC 驱动检测到非瑞芯微 DDR SMC 时安全退出） | 验证驱动在缺少瑞芯微 DDR SMC 时不会把机器搞挂 |
| **A2** | 本项目完整镜像（`--ddr 2750`），开机后切 `governor` 对比 | 2750 | **官方 BL31 v1.56** | 补丁内核 + DMC `simple_ondemand` | 省电 governor 下轻载 528 MHz、重载自动升频表现 |
| **A3（本项目默认推荐）** | **本项目完整镜像（`build.py` 默认参数 `--ddr 2750`）** | **2750（实锁 2736）** | **官方 BL31 v1.56** | **补丁内核 + DMC `performance` 锁最高 OPP（875 mV）** | **完整方案**：官方 BL31 DDR SMC + DDR 2750 参数 + DMC 驱动真实变频/锁频 |

> 动态调频实测对比（无需重新刷机）：在 A3 同一系统上执行 `echo simple_ondemand | sudo tee /sys/class/devfreq/dmc/governor`，静置约 6 秒可见 `scmi_clk_ddr` 降到 528 MHz；跑内存负载 1 秒内拉回 2736 MHz；再 `echo performance | sudo tee /sys/class/devfreq/dmc/governor` 锁定满频，可验证驱动做的是真实硬件 DFS 而非固定频率伪装。

---

## 5. 每组要记录的关键项目

每个组合在烧录并进入系统后执行以下命令记录系统状态：

```bash
uname -a
cat /sys/firmware/devicetree/base/model; echo

# 内核日志中的 DDR / BL31 / DMC 证据
dmesg | grep -iE "dmc|bl31|atf|lpddr|ddr" | head -n 80

# devfreq 频率（含 DMC 与 NPU）
for d in /sys/class/devfreq/*; do
  echo "$d: gov=$(cat $d/governor 2>/dev/null) cur=$(cat $d/cur_freq 2>/dev/null) avail=$(cat $d/available_frequencies 2>/dev/null)"
done

# DDR 时钟树关键节点
grep -E "sclk_dsu|aclkm_dsu|aclk_center_root|scmi_clk_ddr" /sys/kernel/debug/clk/clk_summary
```

### 性能测试轮次（每组至少跑 3 轮取中位数）

1. 冷启动静置 3 分钟让温度稳定，记录初始温度。
2. 运行 `tinymembench`（关注 `C copy backwards`、`C copy`、`standard memcpy`、`standard memset`、内存延迟项 4MB/16MB 访问延迟）。
3. 运行 `bw_clean` 多核稳态纯读/纯写/拷贝（如文件存在则执行）。
4. 运行 `bw_stress` 非临时写 + 逐字读回校验 **60 秒起步**（超频/稳定性测试建议逐步加到 5–10 分钟），记录轮数、误码数、是否有 hang/重启。

### 结果记录表（本机 2026-12-23 已实测填入）

| 组号 / 说明 | DDR 实际锁点 | `C copy backwards` (MB/s) | `standard memcpy` (MB/s) | `standard memset` (MB/s) | 校验压测完成轮数 / 误码 | 备注 |
|---|---|---|---|---|---|---|
| 原厂 7.3.8 内核 + 原厂 TF-A（DDR 2750 参数档，实锁 2736） | 2736 MHz | **9,526.3** | **10,160.2** | **23,328.9** | 早期同配置 4,242 轮 / 0 误码 | 原生 `tinymembench` 同编译参数基线 |
| BL31 v1.56 + DDR2750（DMC 未激活，内核装了但未加载驱动） | 2736 MHz | — | — | — | **4,224 轮 / 0 误码**（`bw_stress` 同二进制） | `libc-memcpy` 4×A76 = 19.93 GB/s（读+写双向总流量，折合拷贝约 9.97 GB/s）；仍卡 ~21 GB/s 双向 |
| **完整 `dmc-perf`（BL31 v1.56 + DDR2750 + DMC 锁最高档 + 875 mV）** | **2736 MHz** | **12,422.2** | **13,140.5** | **29,948.9** | **5,433 轮 / 0 误码**（`bw_stress` 同二进制） | `libc-memcpy` 双向总流量 1×A76=26.57、2×A76=28.44 GB/s（折合拷贝速率分别为 13.29 / 14.22 GB/s）；温度约 61–62°C |

**同二进制交叉编译版 `tinymembench`（`gcc11.2 -O3 -march=armv8.5-a -static`）补充对比**（注意因编译参数与原生不同，绝对值不同，只看同二进制前后差值）：`C copy backwards` 在 DMC 前为 `8,191.8 MB/s` → DMC 后为 `11,847.5 MB/s`（+44.6%）。这同时证明了**对比跑分必须用同一个二进制**，混比不同编译器编译的程序会得出错误结论。

---

## 6. 稳定性与温控判据

- **算力/带宽提升必须附带稳定性**：任何一组在 60s 内出现内存校验误码、kernel panic、系统卡死或自动重启，直接判定该档不可用，不要拿它的瞬时峰值跑分作为结论。
- **NPU 负载测试配合**：如果同时测试 NPU 锁 1.0 GHz 对整体带宽/推理速度的影响，可用 RKNN 官方模型推理 demo（或 `stress-ng` 模拟内存争抢）观察锁 NPU 前后差异。NPU 调频在开机后用 sysfs 做即可，本项目不打包 NPU 逻辑（详见 README 7.3 节）。

---

## 7. 进阶：平台纯读/纯写/非临时拷贝极限与逼近理论带宽分析

完整实测表格（纯写 1×A76 即封顶 29.14 GB/s、纯读 4×A76 封顶 26.81 GB/s、2×A76 非临时拷贝双向 28.08 GB/s、8 核混小核反降、THP/IRQ 对照实验）以及 MSCH/NoC QoS、DSU 总线提频的可行性与风险评估，见 **[docs/PUSHING_LIMITS.md](PUSHING_LIMITS.md)**。
