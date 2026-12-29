# 技术架构与设计说明

本文说明 `opi5max-memperf` 修改的固件组件、启动链布局、BL31 DDR SMC 协议、DMC devfreq 驱动设计以及 `userpatches` 集成方式。使用与构建方法见根目录 `README.md` / `README.en.md`。

---

## 1. 目标平台与内核配置基线

- 板卡：Orange Pi 5 Max（`BOARD=orangepi5max`，SoC RK3588），内存为 4 通道 × 16-bit LPDDR5（`channel mask=0xf`，物理位宽 **64-bit / 8 Byte**）。
- 上游构建分支：`orangepi-build` `next`（`BRANCH=next`，`BOARDFAMILY=rockchip-rk3588`，`LINUXFAMILY=rockchip-rk3588`）。
- 内核源码与配置：上游 `rockchip-rk3588.conf` 指定 `KERNELBRANCH='branch:orange-pi-7.3'`（仓库 `https://github.com/orangepi-xunlong/linux-orangepi`），`LINUXCONFIG="linux-rockchip-rk3588-next"`，内核版本 `7.3.8`（发行字符串 `7.3.8-rockchip-rk3588`）。
- U-Boot：`BOOTBRANCH='branch:v2017.09-rk3588'`（`u-boot-orangepi`），`BOOT_SCENARIO="spl-blobs"`，`BOOTCONFIG="orangepi_5_max_defconfig"`。
- 内核版本后缀与模块 ABI：上游 `linux-rockchip-rk3588-next.config` 中 `CONFIG_LOCALVERSION=""`、`# CONFIG_LOCALVERSION_AUTO is not set`，`-rockchip-rk3588` 后缀由构建系统传入 `LOCALVERSION=-rockchip-rk3588` 决定。上游配置使用 `CONFIG_PREEMPT=y`、`SMP`、`CONFIG_MODVERSIONS` 未开启、`CONFIG_MODULE_SIG` 未开启，因此模块 `vermagic` 为 `7.3.8-rockchip-rk3588 SMP preempt mod_unload aarch64`。本项目不改动这些影响 ABI 的选项，保证上游编译的模块与 initramfs 兼容。
- 本项目对内核 `.config` 的改动仅为 `config/kernel.fragment` 的 3 项：
  - `CONFIG_ARM_ROCKCHIP_DMC_DEVFREQ=y`（编译 DMC 驱动并内建）
  - `CONFIG_DEVFREQ_GOV_PERFORMANCE=y`（内建 `performance` governor，开机即可用）
  - `CONFIG_DEVFREQ_GOV_SIMPLE_ONDEMAND=y`（内建 `simple_ondemand` governor）

---

## 2. 镜像存储布局与启动链

官方 `.img`（GPT/MBR 混合前的保护 MBR，`0x55AA`）关键区域如下：

| 区域 | 偏移 / LBA | 内容 |
|---|---|---|
| MBR 分区表 | 扇区 0（`0x0`） | 单个 Linux 分区 `type=0x83`，起始 LBA `61440`（字节偏移 `0x1E00000`，30 MiB），文件系统标签 `opi_root` |
| `idbloader` | 扇区 64（`0x8000`） | `RKNS` 格式容器，包含 U-Boot SPL 与 DDR 初始化固件 blob（默认 `rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v1.24...bin`） |
| U-Boot FIT | 扇区 16384（`0x800000`） | `u-boot.itb`（FIT），含 `uboot`、`atf-1`、`atf-2`、`atf-3`、`fdt` 等节点 |
| rootfs（含 `/boot`） | 字节偏移 `0x1E00000`（30 MiB）起 | ext4，根文件系统与 `/boot` 同分区；启动脚本加载 `${prefix}Image`、`uInitrd`、`dtb/${fdtfile}` |

### 2.1 FIT 打包与哈希校验

- FIT 中 `atf-*` 镜像节点按 `PT_LOAD` 段文件大小降序命名，最大段（含 ELF 入口点）作为 `type="firmware"` 的 `atf-1`，其余作为 `loadables`。每个节点带有自己的 `load` 物理地址。
- 镜像数据存放在 FIT 外部数据区，偏移计算公式为 `base = align512(fdt_header_totalsize)`，各节点通过 `data-offset`（相对 `base`）与 `data-size` 定位。
- FIT 根节点下虽有 `signature` 节点（`algo = "sha256,rsa2048"`），但没有 `value` 属性，U-Boot 控制 DTB 中也没有对应的 `required` 公钥节点。因此 SPL/U-Boot 实际校验的是各镜像节点的 SHA256 `hash` 值，替换 BL31 后由上游构建流程重算各节点 `hash.value` 即可正常启动。

---

## 3. 三个根因的技术依据

### 3.1 DDR blob 参数与 PLL 实际频率

DDR blob 参数表以 `0x12345678` 为小端 magic，LPDDR5 四个频率打包在相邻两个 `u32` 中（各 12 bit）：`lp5_freq`（bit 0–11）、`f1`（bit 12–23）、`f2`（下一字 bit 0–11）、`f3`（bit 12–23）。参数由 `boot_fsp=0` 指定上电从 FSP0 启动。

| 参数 | 上游默认 | 本项目写入（`config/ddr-2750.params`） |
|---|---|---|
| `lp5_freq`（FSP0） | 2400 | **2750** |
| `lp5_f1_freq_mhz`（FSP1） | 534 | **528** |
| `lp5_f2_freq_mhz`（FSP2） | 1320 | **1068** |
| `lp5_f3_freq_mhz`（FSP3） | 1968 | **1560** |

- 瑞芯微官方 `ddrbin_tool.py` 定义的 RK3588 LPDDR5 `lp5_freq` 可配置范围为 400–2750 MHz，2750 即官方支持的最高档。
- 请求 `lp5_freq=2750` 时，DDR PLL 实际锁点为 **2736 MHz（WCK）**，对应等效数据率 `2736 × 2 = 5472 MT/s`；bootloader 写入设备树 `/chosen/rkddr,frequency-mhz` 的值即为 `2736`。
- 64-bit 总线下引脚理论带宽：`5472 MT/s × 8 B = 43,776 MB/s`（43.78 GB/s）；默认 2400 MHz（4800 MT/s）对应 38.40 GB/s。
- **为什么只改这 4 个参数不够**：DDR PLL 锁在 2736 MHz 只改变了 DRAM 接口时钟，没有触发 BL31 的 DCF/CM0 devfreq 初始化（`DRAM_INIT`）和 Linux 侧 OPP 电压配对。此时核心供电 `vdd_ddr_s0`（`center`）仍停在启动默认值 850 mV（官方 2750 档要求 875 mV），实测双向内存吞吐仍停留在约 20 GB/s。必须由 DMC 驱动完成固件初始化握手并把 `center`/`mem` 电压切到对应 OPP 的官方档位。

### 3.2 BL31：mainline TF-A v2.13.0 与瑞芯微 BL31 v1.56 的差异

上游 `external/config/sources/families/include/rockchip64_common.inc` 在 `BRANCH == "next"` 时把 `BL31_PATH` 指向 `rk3588_bl31_tfa_v2.13.0.elf`（`current` 分支仍使用 `rk3588_bl31_v1.56.elf`）。两者在 RK3588 DDR 管理上的差异：

| 项目 | mainline TF-A v2.13.0（上游 `next` 默认） | 瑞芯微官方 BL31 v1.56（本项目使用） |
|---|---|---|
| `SIP_DRAM_CONFIG`（`0x82000008`）等私有 SIP SMC | `plat_sip_calls.c` 仅处理 SCMI 代理 SMC（`0x82000010`），其余 SIP 调用一律返回 `SMC_UNK` | 完整实现 DDR SMC 服务（版本号 `0x100`） |
| SCMI DDR 时钟（`scmi_clk_ddr`） | 时钟表中 `clk_ops` 为 `NULL`，`clk_summary` 中 rate 显示为 0 | 正确汇报 DDR 实际频率（如 2736000000 Hz） |
| DDR CM0 固件段（`.ddr_m0_bin`） | ELF 中无该段，无 CM0 变频协处理固件 | ELF `PT_LOAD` 包含 `.ddr_m0_bin`（`0xf0000`，大小 `0x6000`） |
| 版本兼容要求 | — | 固件内字符串要求 DDR bin ≥ `V1.13`（当前 blob 为 `v1.24`，满足）、loader ≥ `V1.41`（本 BL31 为 `v1.56`，满足） |

官方 `rk3588_bl31_v1.56.elf` 的 ELF 头信息（仅用 `readelf` 读取段表，不修改二进制）：
- 入口地址 `e_entry = 0x60000`；
- 3 个非空 `PT_LOAD` 段：`0x60000`（文件大小 `0x246cc`，最大段）、`0xf0000`（`0x6000`，`.ddr_m0_bin`）、`0xff100000`（`0x9000`，PMU SRAM 代码段）。

上游 U-Boot 的 `decode_bl31.py` 读取环境变量 `BL31`（`os.environ`）指定的 ELF，把各 `PT_LOAD` 段拆出并按大小降序生成 `atf-1..3` 节点和 `u-boot.its`，再由 `mkimage` 打包成 `u-boot.itb`。本项目在 `userpatches/lib.config` 中同时导出 `BL31` / `BL31_PATH` 并替换 `UBOOT_TARGET_MAP` 的 `BL31=` 参数，并在镜像构建完成后用纯 Python 脚本 `scripts/patch_bl31_image.py` 对扇区 16384 的 FIT 做确定性后处理（见 5.4 节），保证最终 `.img` 的 FIT 包含官方 BL31 段。

### 3.3 内核侧缺失项与平台固定设计参数

`orange-pi-7.3` 源码中：
- `drivers/devfreq/` 下有 `rk3399_dmc.c` 和 `rockchip-dfi.c`（`dfi@fe060000`），但**没有** RK3588 使用的 `rockchip_dmc.c`；板级 DTS 也没有 `dmc` 节点和 OPP 表。
- 参考 BSP 设备树，RK3588 DMC 正常工作需要的设备树结构为 `&dfi { status = "okay"; }` 与 `dmc` 节点（`center-supply = <&vdd_ddr_s0>`、`mem-supply = <&vdd_log_s0>`）。

以下是平台固定设计参数，不属于需要开启或修改的配置：
- **`CONFIG_INTERCONNECT`**：7.3 内核 `drivers/interconnect/` 没有 Rockchip provider 驱动，`0002` 驱动也未调用任何 `icc_*` 接口，因此 `kernel.fragment` 不开启该项。
- **总线根时钟**：`aclk_center_root` = 702 MHz（其父 mux 可选列表 `clk_700m_src/400m/200m/24m` 中的最高档），`aclkm_dsu` = `sclk_dsu`（1188 MHz）固定二分频 594 MHz（时钟驱动标记 `CLK_DIVIDER_READ_ONLY`）。两者在官方 BSP 中也是相同数值。
- **共享缓存**：RK3588 的共享系统级缓存是 DSU 的 3 MB L3 cache（设备树 `l3-cache` 节点），无独立 SLC 硬件模块；相关 DSU/L3 初始化由 BL31 在启动和 `DRAM_INIT` 阶段完成。

---

## 4. DMC devfreq 驱动设计（`patches/kernel/0002`）

### 4.1 为什么不直接移植完整 BSP 驱动

瑞芯微 BSP 6.1 内核中的 `rockchip_dmc.c` 约 3500 行，依赖大量 7.3 内核不存在的私有头文件与子系统：
- `rockchip_opp_select.h`（基于芯片漏电分档的 `opp-microvolt-L1/L2/L3` 电压选择、`nvmem` 信息）；
- `rockchip-system-status.h` / `rockchip_system_monitor.h`（场景状态通知与 OPP DVFS 锁）；
- `rkfb_dmc.h` 与 DRM 内部接口（在 VBlank 内切频防止显示撕裂）；
- `../opp/opp.h` 内部结构（直接访问 `opp_table->lock`、`opp->supplies`）以及 PM domain 私有接口。

引入这些依赖需要同时修改 `drivers/opp/`、DRM、PM 框架等核心子系统，回归风险大。本项目驱动（约 730 行）只使用 7.3 标准 API：`devfreq`、`dev_pm_opp`、`regulator`、`clk`、`devfreq_event`、`cpu_latency_qos` 和标准 SMC 调用，保留完整的 BL31 固件初始化、CM0 切频握手、中断完成等待和电压联动逻辑。

### 4.2 设备树定义（`patches/kernel/0001`）

- `dmc` 节点属性：`compatible = "rockchip,rk3588-dmc"`、`interrupts = <GIC_SPI 73 IRQ_TYPE_LEVEL_HIGH 0>`、`interrupt-names = "complete"`、`devfreq-events = <&dfi>`、`clocks = <&scmi_clk 4>`（`clock-names = "dmc_clk"`）、`operating-points-v2 = <&dmc_opp_table>`、`upthreshold = <40>`、`downdifferential = <20>`、`governor = "performance"`、`center-supply = <&vdd_ddr_s0>`、`mem-supply = <&vdd_log_s0>`。
- 电压三元组格式为 `<target min max>`（`center` 三元组在前，`mem` 三元组在后）：

| DT OPP 请求频率 | `center` 三元组 (µV) | `mem` 三元组 (µV) |
|---|---|---|
| 528 MHz（`opp-528000000`） | `<675000 675000 875000>` | `<725000 725000 800000>` |
| 1068 MHz（`opp-1068000000`） | `<725000 725000 875000>` | `<737500 737500 800000>` |
| 1560 MHz（`opp-1560000000`） | `<800000 800000 875000>` | `<750000 750000 800000>` |
| 2750 MHz（`opp-2750000000`） | `<875000 875000 875000>` | `<750000 750000 800000>` |

### 4.3 SMC 调用约定与共享内存

- **SMC 功能号**：`SIP_DRAM_CONFIG = 0x82000008`、`SIP_SHARE_MEM = 0x82000009`（来自瑞芯微 `include/linux/rockchip/rockchip_sip.h`）。
- **寄存器传参**（`arm_smccc_smc`）：`x0 = fid`，`x1 = arg0`，`x2 = arg1`，`x3 = subcmd`。普通 DDR 命令使用 `arg0 = SHARE_PAGE_TYPE_DDR = 2`、`arg1 = 0`。
- **子命令号**（来自 `include/soc/rockchip/rockchip_sip.h`）：

| 子命令宏（`ROCKCHIP_SIP_CONFIG_*`） | 值 | 用途 |
|---|---|---|
| `DRAM_INIT` | `0x00` | 初始化 DDR 固件/CM0 DCF 上下文并填充共享页 |
| `DRAM_SET_RATE` | `0x01` | 请求切换到 `share_params.hz` 指定频率 |
| `DRAM_GET_VERSION` | `0x08` | 查询 BL31 DDR SMC 接口版本 |
| `DRAM_POST_SET_RATE` | `0x09` | 变频收尾 / 超时恢复处理（在中断处理函数或超时分支调用） |
| `MCU_START`（完整宏名 `ROCKCHIP_SIP_CONFIG_MCU_START`） | `0x0c` | 触发 MCU/CM0 执行切频流程 |
| `DRAM_GET_FREQ_INFO` | `0x0e` | 读取固件支持的 FSP 频率表 `freq_info_mhz[]` 与 `freq_count` |
| `DRAM_GET_STALL_TIME` | `0x11` | 查询切频停顿时间（协议常量核对保留） |

- **超时返回码**：`SIP_RET_SET_RATE_TIMEOUT = -6`，在 SMC 返回的 `res.a1` 中返回。
- **共享内存申请**：调用 `SIP_SHARE_MEM`，参数 `page_num = 2`（8 KB）、`share_page_type = SHARE_PAGE_TYPE_DDR = 2`；`res.a0 == 0` 时物理地址在 `res.a1`。映射方式：若物理页属于普通内存（`pfn_valid`）则 `vmap` 并使用 `pgprot_noncached(PAGE_KERNEL)`，否则 `ioremap`，映射后清零 8 KB。
- **`struct share_params` 布局**：共 15 个字段声明（14 个标量 `u32` 加 `u32 freq_info_mhz[MAX_FREQ_COUNT]` 数组，`MAX_FREQ_COUNT=6`，合计 20 个 `u32`、总大小 **80 字节**）。字段依次为 `hz`、`lcdc_type`、`vop`、`vop_dclk_mode`、`sr_idle_en`、`addr_mcu_el3`、`wait_flag1`、`wait_flag0`、`complt_hwirq`、`update_drv_odt_cfg`、`update_deskew_cfg`、`freq_count`、`freq_info_mhz[6]`、`wait_mode`、`vop_scan_line_time_ns`，类型、顺序与数组维度严格与瑞芯微官方源码一致。`scripts/check_protocol_against_rockchip.py` 在每次 CI 和本地构建时都会对照官方 `develop-6.1` 源码逐项校验 11 个宏常量（`SIP_DRAM_CONFIG`、`SIP_SHARE_MEM`、`SHARE_PAGE_TYPE_DDR`、`SIP_RET_SET_RATE_TIMEOUT` 及上述 7 个子命令）以及 `share_params` 的逐字段布局与总字节数（80 字节），不匹配则中止构建。

### 4.4 探测（probe）流程

1. 读取 DTS 属性、申请 `center` 和 `mem` 两个 regulator、获取 `dmc_clk` 与 `"complete"` 中断号，创建互斥锁 `dmcfreq->lock`。
2. **DFI `devfreq-event` 依赖处理**：若 DT 有 `devfreq-events` 属性，调用 `devfreq_event_get_edev_by_phandle()` 获取 DFI 计数设备。内核该函数在目标 `devfreq_event` 尚未注册时返回 `ERR_PTR(-ENODEV)`，若直接透传 `-ENODEV` 内核驱动核心不会重试，导致 DMC 先于 DFI 初始化时永久 probe 失败。驱动对此做如下处理：
   - DT 缺少 `devfreq-events` 属性 → 返回 `-ENODEV`（配置错误）；
   - 获取返回任何 `IS_ERR` 错误 → 统一转换为 `-EPROBE_DEFER`，由内核在 `rockchip-dfi` probe 完成后自动重新调度本驱动 probe。
3. **固件兼容性探测**：发送 `DRAM_GET_VERSION` SMC。若返回值非 0（例如系统运行在不支持 DDR SMC 的 BL31 上），通过 `dev_err_probe` 打印原因并返回 **`-ENXIO`** 干净退出，不影响系统正常启动。
4. 申请并映射 2 页（8 KB）共享内存并清零；注册 `"complete"` 中断处理函数后先 `disable_irq`（ISR 内调用 `DRAM_POST_SET_RATE` 并 `wake_up` 唤醒等待队列）。
5. 调用 `DRAM_INIT` 让 BL31 完成 CM0/DCF 初始化；随后调用 `DRAM_GET_FREQ_INFO` 读取固件回报的 `freq_count` 与 `freq_info_mhz[]`。
6. **OPP 与固件实际频率对齐**：DT 中最高 OPP 写的是请求参数 2750 MHz，而 PLL 实锁为 2736 MHz。驱动按 BSP `adjust_opp_table` 的方式将 DT 各 OPP 的电压三元组与固件 `freq_info_mhz[]` 的实际频率配对，用标准 `dev_pm_opp_add(dev, freq, center_uv)` 注册最终生效的 OPP（最高档为 `2736000000` Hz），并填充 `profile->freq_table` / `max_state`。驱动内部维护已成功设置的 `dmcfreq->rate` 作为当前频率状态，不依赖 `clk_get_rate` 的 SCMI 缓存值。
7. 可选 DT 属性 `wait-mode` 写入 `share_params->wait_mode`（默认 0）；`upthreshold`/`downdifferential` 读取 DT 属性覆盖默认值（40 / 20）。
8. 在注册 devfreq 之前先应用最高档 OPP 的电压（将 `center` 提到 875 mV、`mem` 设为 750 mV 的配套工作电压），然后调用 `devm_devfreq_add_device()` 注册设备，`devfreq` 默认 governor 取 DT 的 `performance`。

### 4.5 变频流程（`.target`）

- **电压与频率切换顺序**（与 BSP 一致）：
  - 升频：先升 `mem` 电压 → 再升 `center` 电压 → 最后切 DDR 频率；
  - 降频：先切 DDR 频率 → 再降 `center` 电压 → 最后降 `mem` 电压。
  - 电压通过 `regulator_set_voltage_triplet()` 设置，任何一步失败回滚到旧电压/频率。
- **固件切频命令**：在共享页参数中写入目标频率 `hz`（单位 Hz）及握手标志（`wait_flag1=1`、`wait_flag0=1`；不使用显示耦合，`lcdc_type`/`vop`/`vop_scan_line_time_ns` 等显示相关字段为 0），发送 `DRAM_SET_RATE` SMC。
- **异步完成中断流程**：若 SMC 返回 `res.a1`（按有符号整数解释）等于 `SIP_RET_SET_RATE_TIMEOUT`（`-6`），表示固件需要 CM0 异步执行切频：
  1. `enable_irq` 并使能 `cpu_latency_qos` 延迟限制请求（值 0，防止切频期间 CPU 进入深睡影响握手）；
  2. 发送 `MCU_START` SMC（`x1=0, x2=0, x3=0x0c`）；
  3. `wait_event_timeout` 等待完成中断唤醒（超时时间 85 ms，对应 BSP 的 `17*5` jiffies）；
  4. ISR 中执行 `DRAM_POST_SET_RATE` 并唤醒等待队列；若等待超时，主动调用一次 `DRAM_POST_SET_RATE` 做恢复；
  5. 释放 QoS 限制并重新 `disable_irq`。

### 4.6 并发、DFI 保护与休眠

- **DFI 并发互斥**：RK3588 平台上 CPU 与 DDR MCU 同时访问 DFI/DMC 寄存器可能导致系统死机（BSP 源码注释明确说明）。本驱动用同一把互斥锁 `dmcfreq->lock` 同时保护 `.target`（整个切频与电压调整过程）和 `.get_dev_status`（读取 `devfreq-event` DFI 负载计数），从驱动层面串行化所有 CPU 侧访问。
- **CPU 热插拔与休眠**：切频过程持有 `cpus_read_lock()` 防止 CPU 热插拔并发干扰。PM `suspend` / `resume` 回调中调用 `devfreq_suspend_device` / `devfreq_resume_device` 并同步禁用/使能 `devfreq_event` 计数设备。
- **governor 行为**：`performance` 直接选择最高 OPP，不启动周期性 DFI 轮询；`simple_ondemand` 通过 `get_dev_status` 周期性读取 DFI 负载，按 `upthreshold`/`downdifferential` 在 4 档 OPP 间调节。

---

## 5. `userpatches` 集成与后处理管线

### 5.1 `apply_overlay.py` 写入内容

脚本只向上游检出的 `userpatches/` 目录（上游 `.gitignore` 已忽略）及未跟踪标记文件写入内容，并在结束前后断言 `git status --porcelain --untracked-files=no` 为空：

| 写入路径（相对于 `orangepi-build` 根目录） | 内容 |
|---|---|
| `userpatches/<LINUXCONFIG>.config` | 上游 `external/config/kernel/<LINUXCONFIG>.config` 合并 `config/kernel.fragment` 后的完整配置 |
| `userpatches/kernel/<KERNELPATCHDIR>/*.patch` | 复制 `patches/kernel/*.patch`，并在 `--npu-driver official` 时追加 `patches/npu-official/*.patch`（清理上次本工具记录的全部旧补丁） |
| `userpatches/overlay/`（仅 `official`） | 安装 `overlay/rootfs-official/`（udev 规则、`modules-load.d/90-rknpu.conf`）、SHA256 校验后的 `librknnrt.so` 与许可证文件；`mainline` 时清理本工具上次写入的 overlay 文件 |
| `userpatches/customize-image.sh`（仅 `official`） | 在 chroot 内把 bind 挂载到 `/tmp/overlay` 的文件复制到 `/` 并运行 `ldconfig`；`mainline` 时删除（由上游恢复默认空模板） |
| `userpatches/lib.config` | 由 `overlay/lib.config.template` 渲染：设置并导出 `BL31_PATH` 与 `BL31`、替换 `UBOOT_TARGET_MAP` 的 `BL31=` 项，固定模式下设置 `KERNELBRANCH="commit:<sha>"` |
| `userpatches/config-default.conf` | 非交互默认参数（`BOARD`、`BRANCH`、`BUILD_DESKTOP`、`BUILD_MINIMAL`、`EXIT_PATCHING_ERROR=yes`、`DEST_LANG="en_US.UTF-8"` 等） |
| `userpatches/config-example.conf` | 与 `config-default.conf` 内容相同，防止上游 `build.sh` 自动创建 `ln -fs config-example.conf userpatches/config-default.conf` 符号链接覆盖我们的配置 |
| `userpatches/.opi5max-memperf-applied.json` | 记录本次写入的文件列表与 SHA256，便于重复执行时清理过期补丁 |
| `.ignore_changes`（检出根目录，未跟踪） | 存在时上游 `update_src()` 跳过自动 `git pull`/`git checkout`，保证构建 checkout 不被上游脚本重置 |

上游加载顺序保证 `lib.config` 在家族配置和 `prepare_boot_configuration()` **之后**被 source，因此此时 `UBOOT_TARGET_MAP` 已包含默认 `BL31=...` 字符串。`lib.config` 模板只替换以 `BL31=` 开头的首个字段并完整保留后续字段（如 `spl/... u-boot.itb;;idbloader.img u-boot.itb rkspi_loader.img` 后缀）。同时 `lib.config` 会 `export BL31` 环境变量：上游 U-Boot 的 `decode_bl31.py` 通过 `os.environ` 读取 `BL31` 来拆出 `PT_LOAD` 段写入 `atf-*` 节点，而上游第一次 `make $BOOTCONFIG`（不带 `BL31=` make 参数）就会生成 `u-boot.its` 并打包 `u-boot.itb`，不导出 `BL31` 环境变量会导致 `u-boot.itb` 缺少 `atf` 节点。`apply_overlay.py` 内置 bash 断言同时检查 `UBOOT_TARGET_MAP` 替换、`BL31_PATH` 和子进程环境中的 `BL31` 变量。

### 5.2 构建入口与后处理步骤

`scripts/build_upstream.sh`（Linux/root，CI 与本地共用）按以下顺序执行：
1. `fetch_upstreams.py` + `verify_resources.py`：拉取并校验瑞芯微 BL31、`ddrbin_tool.py`、`LICENSE` 与 `develop-6.1` 参考源码。
2. `check_protocol_against_rockchip.py`：核对 SMC 常量与 80 字节 `share_params` ABI。
3. 克隆/更新 `orangepi-build`（默认跟踪 `next` HEAD；`--pin-upstream yes` 时固定到 `manifest.json` 的 `pinned_ref`）。
4. 运行 `apply_overlay.py` 写入 `userpatches`（固定模式额外传 `--kernel-commit` 固定内核源码）。
5. 执行上游 `./build.sh`：`EXIT_PATCHING_ERROR=yes` 保证任何内核补丁打不上都会立即报错退出，不会产出漏补丁的镜像；`COMPRESS_OUTPUTIMAGE=no` 输出原始 `.img`；显式传入 `DEST_LANG=en_US.UTF-8`。上游 `debootstrap.sh` 的 `create_rootfs_cache` 对 resolute GNOME 使用 `target_locales=("$DEST_LANG", "zh_CN.UTF-8")` 调用 `locale-gen "${target_locales[@]}"`，而 `locale-gen` 只要第一个参数为空串就会转入无参数分支去生成 `/var/lib/locales/supported.d/` 与 `/etc/locale.gen` 的全部语言环境（约 480 个），在 QEMU arm64 模拟下单线程生成需数小时。因此模板和 CLI 都固定非空 `DEST_LANG`，只生成这 2 种语言环境。内核源码与工具链均由上游 `orangepi-build` 自己拉取管理。
6. 找到本次构建生成的 `.img`，移动到 `dist/<原名>_memperf.img`（同盘优先 `mv` 改名，跨盘回退稀疏拷贝）。随后先运行 `patch_bl31_image.py` 规范化 FIT 中的官方 BL31 段（生成 `bl31_fit_report.json`）；当 `--ddr 2750` 时再运行 `patch_ddr_image.py` 写入 `config/ddr-2750.params`（同时生成最终整盘 `.img.sha256`），当 `--ddr stock` 时运行 `patch_ddr_image.py --stock` 保留上游 DDR 参数并生成 SHA256。
7. 运行 `verify_built_image.py` 做只读成品校验并生成 `provenance.json`。

CI 的 `build-image.yml` 使用 `--build-opt rootfs` 分两阶段调用该脚本：第一阶段 `./build.sh` 带上游 `BUILD_OPT=rootfs ROOT_FS_CREATE_ONLY=yes`（注意上游 `ROOT_FS_CREATE_ONLY` 只在交互菜单分支自动设置，CLI 需显式传入），在生成完整 `.tar.lz4` 根文件系统缓存包后立即退出，随后 workflow 用 `actions/cache/save@v4` 显式保存缓存；第二阶段 `--build-opt image`（默认行为，本地构建不变）在上游原生缓存命中时直接解包根文件系统并完成编译、打包、DDR 参数后处理与校验。

### 5.3 RKNS 参数后处理与哈希重算（`scripts/ddr_rkns.py`）

1. 在 `.img` 偏移 `0x8000` 处读取 `RKNS` 头，检查 magic 与哈希标志（`flags & 0xF == 1` 表示 SHA256），先验证所有条目的 32 字节 SHA256 和头部签名哈希（覆盖 `idb[:HDR_SIGN_OFF]` 的 32 字节填充 SHA256）。
2. 在 RKNS 条目中找到包含 `0x12345678` 参数块的 DDR blob，导出到临时目录，调用官方 `ddrbin_tool.py -g` 导出参数文本。
3. 在导出的完整参数文本中把 `overrides`（默认 `config/ddr-2750.params` 的 4 项）对应的键替换为新值，生成 `param_patch.txt`，再调用官方 `ddrbin_tool.py rk3588 param_patch.txt <blob>` 写回 DDR blob（导出参数命令形式为 `ddrbin_tool.py rk3588 -g <输出txt> <输入blob>`）。若有键在导出文本中不存在则立即报错中止；写回后还会检查 blob 长度未变，并再次导出逐项核对每个修改键的值与目标值完全一致，否则中止脚本，不会静默产出参数错误的镜像。
4. 默认传 `--ver_edit= `（单个空格）：触发官方脚本 `verinfo_editable.isspace()` 分支保留原始版本时间戳字符串，使后处理结果可复现（传 `--update-timestamp` 才更新时间戳）。
5. 将修改后的 DDR blob 放回对应 RKNS 条目（保持原长度，尾部填充不变），重算该条目偏移 `+24` 处的 32 字节 SHA256，再重算整个 RKNS 头部签名哈希。
6. 把完整 `idbloader` 写回 `.img` 的 `0x8000` 偏移并 `fsync`，立即重新读取整个 `idbloader` 做逐字节一致性比对、RKNS 哈希与 `lp5_freq`/`f1`/`f2`/`f3` 参数检查，最后生成整盘 `.img` 的 `.sha256` 文件。

### 5.4 FIT 中官方 BL31 的确定性后处理（`scripts/patch_bl31_image.py`）

上游 U-Boot `v2017.09-rk3588` 的 `fit_nodes.sh` 依赖 `decode_bl31.py`（脚本声明 `#!/usr/bin/env python2`），其拆分结果取决于运行环境是否有 `python2` 以及环境变量传递，失败时 stderr 只进 `compilation.log` 且不中断后续构建，可能产出不含 `atf-*` 节点的 `u-boot.itb`。为消除该不确定性，`patch_bl31_image.py` 在 `.img` 后处理阶段用纯 Python（标准库 + `fit_rk.py`）直接生成与 Rockchip `mkimage -E` 外部数据布局一致的标准 FIT：

- 从 `.img` 现有 FIT（扇区 16384，`0x800000`）中提取 `uboot` 与 `fdt` 节点的原始字节和加载属性，**原样保留**；
- 解析官方 `rk3588_bl31_v1.56.elf` 的 `PT_LOAD` 段，按文件大小降序生成 `atf-1`（最大段且加载地址等于 ELF 入口地址，`type = "firmware"`，`load = 0x60000`）、`atf-2`、`atf-3`（`type = "firmware"`，`load` 分别为各段 `p_paddr`），属性与 `fit_nodes.sh` 输出一致；
- 每个镜像节点写入 `compression = "none"`、`data-offset`（相对 `base = align512(fdt_totalsize)` 的偏移，按 512 字节递增对齐）、`data-size` 和 `hash` 子节点（`algo = "sha256"`，`value` 为 32 字节原始 SHA256）；
- `/configurations/conf` 写入 `firmware = "atf-1"`、`loadables = "uboot", "atf-2", "atf-3"`、`fdt = "fdt"`、`description` 与 `rollback-index`，并保留无 `value` 的 `signature` 元数据节点，使 FIT 节点属性树与官方可启动 FIT 完全一致；
- 写入前检查新 FIT 不越过 rootfs 分区起始 LBA，且 FIT 末尾到 rootfs 之间的保留区域全部为零，绝不覆盖其它扇区数据；写入后立即从镜像重新读出校验所有 SHA256、`uboot`/`fdt` 未变及 BL31 各段字节完全一致（幂等，可重复执行）。

### 5.5 NPU 驱动可切换集成（`--npu-driver`）

构建入口支持 `--npu-driver official`（默认）与 `--npu-driver mainline`：

- **上游机制与缓存**：上游 `create_rootfs_cache` 生成的 rootfs `.tar.lz4` 缓存早于 `customize_image()` 生成。本项目把 NPU 相关的用户态文件放在 `userpatches/overlay` 与 `userpatches/customize-image.sh` 中，它们在缓存解包后的 `customize_image()` 阶段生效，因此两种 NPU 模式共享同一份上游 rootfs 缓存，不增加 Stage 1 构建开销。
- **`official` 模式**：应用 `patches/npu-official/0003`（厂商 `drivers/rknpu` v0.9.8 移植到 Linux 7.3.8 并把 5 Max NPU 设备树切到厂商绑定），合并 `config/npu-official.fragment`（关闭 `DRM_ACCEL_ROCKET`，`CONFIG_ROCKCHIP_RKNPU=m`），并通过上游 overlay 安装官方 `librknnrt.so`、udev 规则与开机模块加载配置。
- **`mainline` 模式**：只应用 `patches/kernel/0001`、`0002` 与 `config/kernel.fragment` + `config/npu-mainline.fragment`（`CONFIG_DRM_ACCEL_ROCKET=m`、`CONFIG_ROCKCHIP_RKNPU` 关闭），保持上游 Rocket 设备树与模块，不写入 NPU overlay。
- **`0003` 驱动的关键平台适配**：除主线 DRM/devfreq/IOMMU API 适配外，驱动在 7.x IOMMU API 上实现了完整的多域支持：domain 0 复用默认 DMA 域的 IOVA 分配器，domain 1–15 通过 `iommu_paging_domain_alloc_flags()` 分配独立页表与独立 4 GiB IOVA 空间，并通过域感知的 `iommu_map_sg`/`iommu_unmap` 映射与页级 cache 同步保证多域 BO 的正确性；模块初始化在注册平台驱动前先保持 NPU 各电源域上电（避免上游 `rk_iommu` 恢复合并 IOMMU 节点时访问尚未上电子域的 MMU bank），并在 NPU 运行时挂起期间让共享 IRQ 处理函数直接返回 `IRQ_NONE`（避免对时钟已关的 NPU 寄存器做 MMIO 写入）。
