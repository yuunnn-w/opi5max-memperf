# 架构分析、推理链与踩坑记录（ARCHITECTURE）

> **当前项目形态说明（重构后）**：本文记录的是驱动/BL31/DDR 参数方案的研发推理链、二进制证据与踩坑史（原理与实验结论全部保持有效）。
> 项目交付形式现已重构为**上游 `orangepi-xunlong/orangepi-build` 的原生 `userpatches` 补丁叠加项目**：补丁在 `patches/kernel/`，配置片段在 `config/kernel.fragment`，BL31 替换通过 `userpatches/lib.config` 完成，DDR 2750 参数在构建后用官方 `ddrbin_tool.py` 后处理写入 `.img`，并配有 GitHub Actions CI。仓库不再打包内核源码压缩包或固件二进制，全部从上游拉取（见 `README.md` 与 `THIRD_PARTY_NOTICES.md`）。文中若提及早期“拆旧 `.img` 替换文件”的手工管线脚本，均已被现在的上游全量构建流程取代。

本文完整记录从“原厂 Orange Pi 5 Max `linux7.3.8` 镜像内存带宽跑不满”出发，到最终形成“**DDR 官方 2750 参数 + 官方 BL31 v1.56 + 精简 RK3588 DMC devfreq 内核驱动**”方案的推理过程、源码与二进制证据，以及排查过程中走过的弯路与纠正。

---

## 1. 起点：硬件、镜像与原厂参数

### 1.1 硬件身份（实测确认）

- 板子：Orange Pi 5 Max（`Xunlong Orange Pi 5 Max`），SoC RK3588。
- 用户手上这块板子内存颗粒丝印：**上行 `3TB77`、下行 `D8CSZ`** → Micron `MT62F2G64D8CL-023 WT:B`（LPDDR5，`2G×64` = 16GB，标称 LPDDR5-8533）。
- 早期照片中颗粒丝印 `D9ZNT`（8GB 级 6400 MT/s 颗粒）属于另一块/参照板，不要与当前 16GB 板混淆。
- 实测物理总线：**4 个 16-bit 通道全部启用**（DDR blob 参数 `channel mask=15` 即 `0xf`，`stride type=2`），共 **64-bit（8 Byte）**。用 DFI 硬件计数器实测时 4 个通道流量精确各占约 25%（例如纯读 21.04 GB/s 时 4 通道各 5.26 GB/s），硬件层面否定了早期一度怀疑的“32-bit 总线”猜测。

### 1.2 镜像身份与内核构建元数据

- 镜像文件名：`Orangepi5max_1.0.6_ubuntu_resolute_desktop_gnome_linux7.3.8.img`
- 官方 `.img.sha` 中记录的原厂 SHA256：`73a01fa454ef07281d55b74a480653e193cb387e0051e2e6ff0ce41e864fe40a`（已从原厂 `.7z` 解压出纯净镜像核对一致）。
- 分区布局：单一 MBR（`0x55AA`），一个 Linux 分区 `type=0x83`：
  - 起始 LBA `61440` → 字节偏移 **`31457280`（`0x1e00000`，30 MB）**
  - 扇区数 `17805312` → 字节数 **`9116319744`**（约 8.49 GiB），label `opi_root`，**根文件系统与 `/boot` 在同一个 ext4 分区**（没有单独 boot 分区，`boot.cmd` 直接 `load ... ${prefix}Image`、`uInitrd`、`dtb/${fdtfile}`）。
- 板子运行后 `/etc/orangepi-release` 揭示的精确构建来源：

```
BOARD=orangepi5max
BOARDFAMILY=rockchip-rk3588
BUILD_REPOSITORY_URL=https://github.com/orangepi-xunlong/orangepi-build
BUILD_REPOSITORY_COMMIT=e96361f-dirty
DISTRIBUTION_CODENAME=resolute
VERSION=1.0.6
BRANCH=next
LINUXFAMILY=rockchip-rk3588
IMAGE_TYPE=user-built
```

- 内核包：`linux-image-next-rockchip-rk3588`，版本 `1.0.6`，内核 `7.3.8-rockchip-rk3588 #16 SMP PREEMPT Wed Dec 9 17:55:52 UTC 2026`。
- 原厂编译器：`aarch64-none-linux-gnu-gcc` **11.2.1**（`GNU Toolchain for the Arm Architecture 11.2-2022.02`）。

### 1.3 原厂 DDR blob 参数与官方最高档修改

- 官方 DDR blob：`rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v1.24_support_dmi_behavior_mode_1.bin`（在 `idbloader` 内，`0x8000` 处的 RKNS 头，DDR blob 位于 `.img` 偏移 `0x8800`、长度 90112 字节；DT 参数表 magic 为字节序列 `78 56 34 12`）。
- 原厂 `lp5` 参数：`lp5_freq=2400`、`lp5_f1_freq_mhz=534`、`lp5_f2_freq_mhz=1320`、`lp5_f3_freq_mhz=1968`、`boot_fsp=0`、`dfs_disable=0`。
- 用瑞芯微官方 `ddrbin_tool.py`（v1.35）改成官方最高档并实测稳定运行：

| 参数 | 原厂 | 修补后 |
|---|---|---|
| `lp5_freq` | 2400 | **2750** |
| `lp5_f1_freq_mhz` | 534 | **528** |
| `lp5_f2_freq_mhz` | 1320 | **1068** |
| `lp5_f3_freq_mhz` | 1968 | **1560** |
| 其余约 570 项参数 | — | **全部保持原样** |

- 导出参数 diff 验证过：除了这 4 项和 `ddrbin_tool.py` 默认更新的版本时间戳外，没有其他参数变化。项目里传 `--ver_edit= `（一个空格）触发官方脚本 `verinfo_editable.isspace()` 分支保留原时间戳字符串，从而**完全可复现**（实测可复现 blob 与之前实机稳定运行的 blob 仅有 9 个字节的时间戳个位差异，参数区域逐字节一致）。
- **PLL 实际锁点**：请求 `lp5_freq=2750` 时，DDR PLL 实际锁在 **2736 MHz**（WCK 2736 MHz = 5472 MT/s）。两个独立证据源一致：
  1. bootloader 写入 DT 的 `/chosen/rkddr,frequency-mhz` 值为 `2736`；
  2. DFI 硬件计数器 `COUNT_NUM` 实测 CK/dfi 时钟 `684.0 MHz`，LPDDR5 WCK = 4 × CK = **2736.0 MHz**。
- **稳定性**：2750 档（实锁 2736 MHz）通过 60 秒连续多线程非临时写 + 逐字读回校验压测（4242 轮，0 误码，不死机，温度约 40–46°C）；此前尝试 3200 MHz（PLL 实锁 3192 MHz）虽轻载能跑但重载压测死机，故本项目只走官方 2750 上限，不做激进超频。

---

## 2. 带宽测量事实：DDR 已上 2736 MHz，为什么还是慢？

### 2.1 tinymembench 口径

tinymembench 输出头部明确写明：

> Results for 'copy' tests show how many bytes can be copied per second (**adding together read and written bytes would have provided twice higher numbers**).

所以 `C copy backwards` 报 `9526.3 MB/s` 意味着**每秒拷贝 9.53 GB 数据**，对应的 DRAM 物理读+写总流量约为 **19 GB/s**（与 DFI 实测 ~20 GB/s 相互印证）。

### 2.2 本机实测（DDR 已运行在 2736 MHz，CPU 绑 A76 大核）

使用 DFI 硬件计数器统计真实进出内存控制器的读/写流量：

| 负载（5 秒稳态窗口） | DRAM 读 | DRAM 写 | 总 R+W |
|---|---|---|---|
| 1×A76 纯 C 读 | 17.77 GB/s | 0 | 17.77 GB/s |
| 2×A76 纯 C 读 | 21.31 GB/s | 0 | 21.31 GB/s |
| 4×A76 纯 C 读 | 21.04 GB/s | 0 | 21.04 GB/s |
| 4×A76 纯 C 写 | 0 | 20.54 GB/s | 20.54 GB/s |
| 4×A76 C copy 循环 | 10.07 GB/s | 10.13 GB/s | 20.20 GB/s |
| 4×A76 `libc memcpy` | 10.23 GB/s | 10.18 GB/s | 20.41 GB/s |

### 2.3 与官方 6.1 BSP 参考曲线对比

SkatterBencher 对 RK3588 的测试图（`TINYMEMBENCH (C COPY BACKWARDS)`）大致数据点：

- 内存 1800 MHz：`C copy backwards` ≈ **11.5 GB/s**（双向 ~23 GB/s）
- 内存 2124 MHz：≈ **12.1 GB/s**（双向 ~24 GB/s）
- 内存 2400 MHz：≈ **14.7 GB/s**（双向 ~29 GB/s）
- 内存 2736 MHz：≈ **15.7 GB/s**（双向 ~31.4 GB/s）
- 内存 ~3000–3200 MHz：≈ **16.8–17 GB/s**

**推论**：我们的 DDR 已经跑在 2736 MHz（比 BSP 的 1800 MHz 高 52%），但 `C copy backwards`（9.53 GB/s）**比 SkatterBencher 在 1800 MHz 下还低约 17%**，比 BSP 2736 MHz 低约 40%。纯读和纯写又各自封顶在 ~21 GB/s、交替拷贝时各分到一半（10 R + 10 W）。这强烈指向：**瓶颈不在内存引脚速率，而在 CPU/DSU 到 DDR 之间的总线/调度/初始化配置**（启动固件对 NoC/QoS/MSCH、L3 分区、DDR 控制器性能参数与 DDR CM0 协处理器的初始化状态）。

---

## 3. 逐条核查“缺失项”：哪些是假缺失、哪些是真缺失

用户最初引用的假设是：`CONFIG_INTERCONNECT` 没开、没有 DMC 驱动、没启用 SLC、总线时钟停在低档。下面逐条对照源码核实：

### 3.1 `CONFIG_INTERCONNECT`：对 RK3588 没有硬件后端

- 原厂 `/boot/config`：`# CONFIG_INTERCONNECT is not set`。
- 查看 `linux-orangepi` `orange-pi-7.3`（无论 `2719fa30` 还是 `1859415f`）与 **官方 6.1 BSP 分支 `orange-pi-6.1-rk35xx`** 的 `drivers/interconnect/`：
  - 目录下只有 `imx`、`mediatek`、`qcom`、`samsung`（7.3 多一个 `mediatek` 目录结构微调），**没有任何 Rockchip provider 驱动**。
  - 也就是说即便把 `CONFIG_INTERCONNECT=y` 编进内核，只会编译 `core.c`/`bulk.c`/`icc-clk.c` 等空框架，没有任何 RK3588 总线节点去调用 `icc_set_bw`。
- **瑞芯微在 RK3588 上的真实机制**：官方 6.1 BSP 里 DDR 调频靠 **`drivers/devfreq/rockchip_dmc.c`**，总线/NoC 性能计数靠 `dfi`（`rockchip-dfi.c`）和 QoS/MSCH 参数。BSP defconfig（`rockchip_linux_defconfig`）里也是开 `CONFIG_ARM_ROCKCHIP_DMC_DEVFREQ=y` 和 `CONFIG_DEVFREQ_EVENT_ROCKCHIP_NOCP=y`，而**不需要 `CONFIG_INTERCONNECT`**。

### 3.2 总线时钟 `aclk_center_root=702MHz`、`aclkm_dsu=594MHz` 并不是被压低

曾经怀疑总线时钟被卡在低档。核对 BSP `rk3588s.dtsi` 的 `&cru` 与 `clk-rk3588.c` 后确认：

1. **`aclk_center_root` 官方就是 702 MHz**：
   - BSP `rk3588s.dtsi` `cru` 节点 `assigned-clocks` 明确含 `<&cru ACLK_CENTER_ROOT>`，对应 `assigned-clock-rates` 为 **`<702000000>`**。
   - 在 `clk-rk3588.c` 中 `aclk_center_root` 是 `COMPOSITE_NODIV`，父选择表为 `mux_700m_400m_200m_24m_p = { "clk_700m_src", "clk_400m_src", "clk_200m_src", "xin24m" }` —— **`clk_700m_src`（GPLL 分频得到的 702 MHz）已经是这个 mux 的最高档选项**。没有其他更高时钟可以选到这个根上。
2. **`aclkm_dsu = 594 MHz` 是硬件只读固定二分频**：
   - `clk-rk3588.c` 中 `sclk_dsu` 当前为 `1188000000` Hz（来自 `gpll` 1188 MHz，这是官方 `cru` 设 PLL 的常用频率）。
   - `aclkm_dsu` 定义为 `COMPOSITE_NOMUX(0, "aclkm_dsu", "sclk_dsu", CLK_IS_CRITICAL, RK3588_DSU_CLKSEL_CON(1), 1, 5, DFLAGS | CLK_DIVIDER_READ_ONLY, ...)` —— **带 `CLK_DIVIDER_READ_ONLY` 标志**，Linux 时钟驱动设计上就不允许改它的分频器，BSP 同样如此。
3. 7.3 与 BSP 的 `cru` `assigned-clocks` 总体一致，甚至 7.3 的 `ACLK_TOP_ROOT` 设的是 `800000000`（实际锁定 786.43 MHz），比 BSP 的 `750000000` 还高一点。
4. **结论（更正早期判断）**：`aclk_center_root=702 MHz` 和 `aclkm_dsu=594 MHz` 是官方设定/硬件固定比，不是导致只有 20 GB/s 的可改异常。

### 3.3 “瑞芯微 SLC 系统级缓存驱动”在 RK3588 上并不存在

- 在瑞芯微官方 `orange-pi-6.1-rk35xx` 整棵源码包中按文件名与内容检索 `slc`（排除 NAND SLC 模式、CAN `slcan`、ARM `SLCR`、Zynq 等无关项），**没有任何缓存 SLC 驱动或 `rockchip,slc` 绑定**；TF-A v2.13.0 `plat/rockchip/rk3588` 中也没有 `slc` 字样。
- RK3588 的共享系统缓存就是 DSU **L3 cache**：
  - DT 节点 `l3_cache: l3-cache`：`compatible = "cache"`、`cache-size = <3145728>`（3 MB）、`cache-level = <3>`。
  - 板上实测：`/sys/devices/system/cpu/cpu0/cache/index3` → `3 Unified 3072K`，`shared_cpu_list = 0-7`（8 核共享），已经在生效。
- 对照：网络资料中“4MB SLC + 4MB L3”的规格属于更新的 RK3668，被误植到了 RK3588 上。
- 值得注意的相关线索：瑞芯微官方 BL31 v1.56 字符串里有 **`l3 cache partition cfg-%x`**（L3 缓存分区配置）和 `dsu_fw_rgn_config`，说明 L3 分区/相关 DSU 设置是在 **BL31 固件层**完成的，而不是 Linux 里的一个 SLC 驱动。

### 3.4 RK3588 在 BSP 里真正启用的 devfreq 驱动只有 `rockchip_dmc` 与 `dfi`

- 6.1 BSP 虽有 `drivers/devfreq/rockchip_bus.c`（`rockchip,rk3588-bus` compatible）和 `rockchip-nocp.c`：
  - 但在 BSP 全部 RK3588 `*.dts*` 中搜索 `rk3588-bus`：**0 个节点**。
  - `rockchip-nocp.c` 的 `of_device_id` 只支持 `rk3288/rk3368/rk3399/rk3568`，**不含 RK3588**。
- 真正在 BSP 生效的是 `rk3588-linux.dtsi`（Orange Pi 5 Max BSP `.dts` 直接 `#include "rk3588-linux.dtsi"`）中的：

```dts
&dfi { status = "okay"; };
&dmc {
    status = "okay";
    center-supply = <&vdd_ddr_s0>;
    mem-supply = <&vdd_log_s0>;
};
```

而 `orange-pi-7.3` 里**根本没有 `rockchip_dmc.c`**（只有 `rk3399_dmc.c` 和 `rockchip-dfi.c`），`rk3588-base.dtsi` 里也只有 `dfi@fe060000` 节点而没有 `dmc` 节点。这才是内核侧真实的“缺失”。

---

## 4. 内核源码分支与 WiFi（`bcmdhd`）精确对齐

- `orangepi-build` `next` 分支 `external/config/sources/families/rockchip-rk3588.conf` 明确指定 `next`：
  - `KERNELBRANCH='branch:orange-pi-7.3'`（`https://github.com/orangepi-xunlong/linux-orangepi.git`）
  - `LINUXCONFIG="linux-rockchip-rk3588-next"`
- 仓库中 `linux-rockchip-rk3588-next.config` 与原厂 `/boot/config-7.3.8-rockchip-rk3588` **逐行内容完全一致（0 行内容 diff）**，证明这个 config 就是原厂的构建配置。
- **一个坑**：按镜像构建时间（12 月 9 日 17:55 UTC）往前查 `orange-pi-7.3` 分支 commit，最近的是 12 月 6 日提交 `2719fa30c481...`（说明 `Linux 7.3.8`）。把该提交源码拉下来后发现 **`drivers/net/wireless/` 里没有 `rockchip_wlan`**，`git grep AP6XXX` 也找不到 Kconfig；但原厂 `.config` 里却有 `CONFIG_AP6XXX=m` 且编出了 `bcmdhd.ko`。
- 用 GitHub API 查询该路径的 commit 历史发现：
  - `19ce322a...` `2026-12-18T07:04:48Z` `arm64: dts: rockchip: enable SDIO Wi-Fi on the Orange Pi 5 Max`
  - `d55e2392...` `2026-12-18T07:04:41Z` `wifi: bcmdhd: enable AP6611S on the Orange Pi Zero 3W Pro`
  说明官方维护者在 **12 月 18 日对公开 `orange-pi-7.3` 分支做了提交整理/变基**；12 月 9 日镜像用的是当时构建者本地 `-dirty` 的内部补丁树（`e96361f-dirty`）。
- 拉取当前公开尖端 **`1859415fbd180a563a2b4b11e6a9247c2d25ebbf`** 验证：
  - `drivers/net/wireless/rockchip_wlan/`（含 `rkwifi/bcmdhd` 与 `config AP6XXX`）已在树内。
  - 套用原厂 `.config` 后 `make olddefconfig`，`CONFIG_AP6XXX=m`、`CONFIG_BCMDHD_SDIO=y` 原样保留。
  - `make` 编出的 `bcmdhd.ko` 位于与原厂完全相同的相对路径 `kernel/drivers/net/wireless/rockchip_wlan/rkwifi/bcmdhd/bcmdhd.ko`。
  - 未改动的编译 DTB 与原厂 DTB 用 Python 解析二进制 FDT 逐节点对比：**两边都是 1280 个节点，`only_stock=0`、`only_built=0`、所有节点 `status` 差异为 `0`**（SDIO `&sdio` 4-bit、`sdiom0_pins`、150 MHz、`mmc-pwrseq` 全部一致）。
  - `linux-rockchip-rk3588-next.config` 有 `CONFIG_PREEMPT=y`、`CONFIG_MODVERSIONS` 未开、`CONFIG_MODULE_SIG` 未开、`CONFIG_LOCALVERSION=""`、`# CONFIG_LOCALVERSION_AUTO is not set`，因此命令行传 `LOCALVERSION=-rockchip-rk3588` 编出的模块 vermagic 与原厂完全一致：

```
7.3.8-rockchip-rk3588 SMP preempt mod_unload aarch64
```

这也保证了**原厂 `uInitrd`（initramfs 内含 `7.3.8-rockchip-rk3588` 的 `.ko` 模块）无需重打包也能继续加载**。

---

## 5. 为什么必须动 BL31：TF-A v2.13.0 vs Rockchip BL31 v1.56 的直接证据

### 5.1 U-Boot 与 BL31 在镜像中的打包方式

- `rockchip-rk3588.conf` / `rockchip64_common.inc`：
  - 所有分支 `BOOTBRANCH='branch:v2017.09-rk3588'`（瑞芯微自家 U-Boot 2017.09，不是主线 U-Boot），`BOOT_SCENARIO="spl-blobs"`，`BOOTCONFIG="orangepi_5_max_defconfig"`。
  - `DDR_BLOB` = `rk35/rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v1.24_...bin`，`BL31_BLOB` = `rk35/rk3588_bl31_v1.56.elf`，但 `next` 分支单独把 `BL31_PATH` 指向了 **`$EXTER/packages/blobs/rockchip/rk35/rk3588_bl31_tfa_v2.13.0.elf`**（其他分支用 rkbin 闭源 BL31）。
  - 该目录的 `README.bl31` 明确写了原因与格式（`BL31` 在 U-Boot 编译时通过 `decode_bl31.py` 拆段 + `fit_nodes.sh` 生成 `u-boot.its` 打包进 FIT，按文件大小降序命名 `atf-1`、`atf-2`...，最大段作为 `firmware`）。
- 在 `.img` 中实测：
  - 扇区 64（`0x8000`）：`RKNS` 开头的 `idbloader`（SPL + DDR blob），完整长度 319488 字节。
  - 扇区 16384（`0x800000`）：`uboot.img` FIT，包含 `uboot`、`atf-1`、`atf-2`、`atf-3`、`fdt` 五个节点。没有 OP-TEE（无 `atf-32`/`optee` 镜像节点）。
  - 每个镜像节点用 `data-offset` + `data-size` 指向外部数据区（相对偏移起点 `base = align512(fdt_header_totalsize)`，`IMAGE_ALIGN_SIZE=512`）。按此公式提取 5 段后，**SHA256 与 FIT 内嵌 `hash` 节点值 5 个全部精确吻合**。
  - `conf` 节点里有 `signature { algo = "sha256,rsa2048"; key-name-hint = "dev"; sign-images = ... }`，但 **`signature` 节点里没有 `value` 属性**（未签名），U-Boot 控制 DTB 中也没有 `/signature` 公钥或 `required` 节点 → **U-Boot/SPL 只校验各段 SHA256 hash，不做 RSA 验签**。用官方 `mkimage` 重算 `hash.value` 即可被正常接受。
  - 预分区非零扇区测绘：`0x800000` 的 FIT 占约 `0x800000..0x955000`，之后一直到 ext4 分区起点 `0x1e00000`（30 MB）全部为 0，没有单独的 `trust.bin` 或 env 区，重打包替换空间非常充足。

### 5.2 mainline TF-A v2.13.0 为什么不支持 DMC

从 Arm 官方 `arm-trusted-firmware` `v2.13.0` 源码直接核对：

- `plat/rockchip/rk3588/plat_sip_calls.c` 的 `rockchip_plat_sip_handler()`：

```c
switch (smc_fid) {
case RK_SIP_SCMI_AGENT0:      /* 0x82000010 */
    scmi_smt_fastcall_smc_entry(0);
    SMC_RET1(handle, 0);
default:
    SMC_RET1(handle, SMC_UNK);
}
```

  也就是说除了 SCMI 代理 SMC `0x82000010`，**所有 Rockchip 私有 SIP SMC（包括 DDR 配置 `SIP_DRAM_CONFIG = 0x82000008`）一律返回 `SMC_UNK`（`res.a0` 非 0）**。
- `plat/rockchip/rk3588/drivers/scmi/rk3588_clk.c` 的 `clock_table` 中：
  `RK3588_SCMI_CLOCK(SCMI_CLK_DDR, "scmi_clk_ddr", NULL, NULL, 0, false)` —— `clk_ops` 为 `NULL`。板子上 `scmi_clk_ddr` 在 `clk_summary` 中显示的 rate 也是 `0`。因此即便驱动写 `clk_set_rate(dmc_clk, ...)` 也无法通过 SCMI 改变 DDR 频率。
- TF-A ELF 的 3 个 `PT_LOAD` 段是 `0x40000`（`0x1e000`）、`0x5e000`（`0x233e`）、`0xff100000`（`0x2000`），**没有 DDR CM0 固件段**（`.ddr_m0_bin`）。

### 5.3 Rockchip 官方 BL31 v1.56 原生匹配现有启动链

- 下载自 `https://github.com/rockchip-linux/rkbin`（最后改动该文件的 commit `036a35afd684...`），文件 SHA256 `2864c2fc36333e03e7e3fe6459225d320d310850b4ac7620d1f3601efb7d4a9b`，365344 字节。
- 静态 ELF 信息（仅用 `readelf -h -l` 读取标准 ELF 段表头，不反汇编代码）：
  - 入口点 **`e_entry = 0x60000`**。
  - 3 个非空 `PT_LOAD` 段：
    - `0x60000`：FileSiz `0x246cc`（最大段，也是入口所在段）
    - `0xf0000`：FileSiz `0x6000`（段映射名 `.ddr_m0_bin` —— DDR 子系统 CM0 协处理器固件）
    - `0xff100000`：FileSiz `0x9000`（`.text_pmusram` —— 放在 PMU SRAM 执行的下电/休眠相关代码）
- 字符串表中的官方版本兼容性约束（只读字符串查看）：
  - `current trust bl31 need match with loader ddr bin V1.13 or newer` → 我们 DDR blob 是 **`v1.24` ≥ `V1.13`** ✅
  - `current loader need match with trust bl31 V1.41 or newer` → BL31 **`v1.56`** 满足 `V1.41 or newer` ✅
- 与我们的 SPL/DDR/U-Boot 属于同一官方 `rkbin` 体系，而且本来 `legacy/current` 分支就是这么配的。差异只在 `next` 换掉了 BL31 文件。

### 5.4 我们重打包 FIT 的正确性与验证

按官方 `fit_nodes.sh` 规则（按段文件大小降序）：
- `atf-1` = `0x60000`（149196 B，`type="firmware"`，`firmware="atf-1"`，`load=0x60000` = ELF `e_entry`）
- `atf-2` = `0xff100000`（36864 B，`load=0xff100000`）
- `atf-3` = `0xf0000`（24576 B，`load=0xf0000`）
- `loadables = "uboot", "atf-2", "atf-3"`（`atf-2`/`atf-3` 编号顺序虽然按大小排与段顺序不同，但每个节点自带 `load` 物理地址，`loadables` 两个都会按各自 `load` 加载到正确地址）
- `uboot` 与 `fdt`（U-Boot 自身 DTB）**直接取自原厂 FIT 中已验证的原二进制字节，一个 bit 都不改**（load 地址保持原 `0x200000`）。
- 用瑞芯微 U-Boot 源码编译的 `tools/mkimage`（与主线 `mkimage` 的区别是它会写根节点 `totalsize` 属性，与原厂 FIT 格式完全一致）执行 `mkimage -f u-boot.its -E uboot_new.itb` 打包。
- 写进镜像前执行硬自检：每段 SHA256 匹配、3 个 BL31 段字节与 ELF 的 3 个 `PT_LOAD` 完全一致、`atf-1` 加载地址 = ELF 入口、`uboot`/`fdt` 与原厂字节完全一致、`base = align512(fdt_totalsize)` 的 SPL 外部数据偏移公式吻合、按 512 字节对齐零填充，并检查镜像预分区没有非 FIT 的其他非零数据会被误写。

---

## 6. BSP `rockchip_dmc` 协议与精简驱动的设计取舍

### 6.1 为什么不直接拷贝 BSP 的 `rockchip_dmc.c`

BSP 的 `rockchip_dmc.c` 有 3526 行，直接 `#include` 了 12 个 `orange-pi-7.3`（以及主线 7.3）不存在的瑞芯微私有头/子系统：

- `<soc/rockchip/rockchip_opp_select.h>` / `opp_info`（漏电分档 `opp-microvolt-L1/L2/L3` 电压选择、`nvmem-cells` `dmc_opp_info`/`specification_serial_number`）
- `<soc/rockchip/rockchip-system-status.h>`（`system-status-level` 系统状态通知链，支持 VOP/ISP/HDMI 场景提频）
- `<soc/rockchip/rockchip_system_monitor.h>`（`rockchip_opp_dvfs_lock` 等电压频率监视子系统）
- `<soc/rockchip/rkfb_dmc.h>`、`<soc/rockchip/pm_domains.h>`（BSP 内部 PM 域接口）
- `../opp/opp.h`（直接访问内核内部 `opp->supplies`、`opp_table->lock`）
- `../gpu/drm/rockchip/rockchip_drm_drv.h`（`rk_drm_get_lcdc_type()`、`rockchip_drm_get_scan_line_time_ns()` 显示行时间计算，用于 VOP 在 VBlank 内安全切频防撕裂）

把这一整套子系统搬进 7.3 需要修改 `drivers/opp/`、DRM、PM domains、输入子系统等核心代码，爆炸半径太大、回归风险极高，而且**与提升带宽无关的部分占了 80% 以上**。

### 6.2 精简驱动（`drivers/devfreq/rockchip_dmc.c`）只依赖标准 7.3 API

- OPP 管理：直接从 DT `dmc_opp_table` 读取官方 4 个 OPP 的 `opp-hz` 与 `opp-microvolt`（标准主线多路 `<target min max>` 三元组格式，每路 3 个 u32，共 6 个 u32），再用标准 `dev_pm_opp_add(dev, freq, center_uv)` 注册动态 OPP，配合 `profile->freq_table` / `max_state` 提供标准 devfreq sysfs（`available_frequencies`、`trans_stat`、`cur_freq` 等）。
- 电压控制：直接持有 `devm_regulator_get(dev, "center")`（→ `vdd_ddr_s0`）和 `devm_regulator_get(dev, "mem")`（→ `vdd_log_s0`），调用标准 `regulator_set_voltage_triplet(reg, min, target, max)`。
  - 顺序严格照 BSP：**升频先升 `mem` 电压、再升 `center` 电压、最后切频率；降频先切频率、再降 `center`、再降 `mem` 电压**。失败回滚旧电压/频率。
- 固件变频调用（与 BSP 完全一致的 SMC 参数约定）：
  - `SIP_DRAM_CONFIG` SMC function ID = `0x82000008`；`arm_smccc_smc` 的寄存器参数为 `x0=0x82000008`、`x1=arg0`、`x2=arg1`、`x3=subcmd`。
  - 普通 DDR 操作 `arg0 = SHARE_PAGE_TYPE_DDR = 2`、`arg1 = 0`。
  - 子命令号（来自 BSP `include/soc/rockchip/rockchip_sip.h`）：`DRAM_INIT=0x00`、`DRAM_SET_RATE=0x01`、`DRAM_SET_AT_SR=0x03`、`DRAM_GET_RATE=0x05`、`DRAM_GET_VERSION=0x08`、`DRAM_POST_SET_RATE=0x09`、`MCU_START=0x0c`、`DRAM_GET_FREQ_INFO=0x0e`、`DRAM_GET_STALL_TIME=0x11`。
  - 共享内存申请：`SIP_SHARE_MEM = 0x82000009`，`x1 = page_num = 2`（两页 8 KB），`x2 = SHARE_PAGE_TYPE_DDR = 2`；返回 `res.a0==0` 时物理地址在 `res.a1`。
  - 映射方式照抄 BSP `sip_map`：物理页为正常 RAM（`pfn_valid`）时用 `vmap` + `pgprot_noncached(PAGE_KERNEL)`，否则 `ioremap`；映射后清零 8 KB。
  - `struct share_params` 字段顺序与字节偏移严格照搬 BSP（含 `freq_info_mhz[6]`、`wait_mode`、`vop_scan_line_time_ns` 等，共 20 个 `u32` 字段，大小 80 字节）。
- 初始化流程照 BSP `rk3588_dmc_init` 的关键步骤：
  1. `DRAM_GET_VERSION` 探测固件支持（若返回非 0，例如运行在 mainline TF-A 上，`dev_err_probe` 打印原因并返回 **`-ENXIO` 安全退出**——绝不影响系统启动！）。
  2. 申请 2 页共享内存并清零。
  3. 请求 `interrupt-names = "complete"`（`GIC_SPI 73`）中断，注册 ISR 后先 `disable_irq`（ISR 中调用 `DRAM_POST_SET_RATE` 并 `wake_up` 等待队列）。
  4. 调用 `DRAM_INIT` 让 BL31 完成 DCF/CM0 初始化并填充共享页。
  5. 调用 `DRAM_GET_FREQ_INFO`（`0x0e`）读取固件回报的 `freq_count` 和 `freq_info_mhz[]`（例如 DDR bin 实际 FSP 频率，2750 在 PLL 上对应实际频率），按 BSP `adjust_opp_table` 的思路把电压三元组与固件实际频率一一匹配，生成最终有效 OPP 表。**避免硬拿请求值 2750000000 去写 `ddr_psci_param->hz` 导致固件找不到 FSP 或 `clk_get_rate` 校验失败**（`dmc_clk` 是 SCMI 时钟，`clk_get_rate` 读数不一定可靠，我们直接维护已成功的 `dmcfreq->rate` 状态）。
  6. 写入 `wait_mode`（DT 可选 `wait-mode`，默认 0）。
  7. 在注册 devfreq 前先把当前最高档 OPP 电压应用到位（DDR 本来就已在最高频率运行，升压到官方配对的 `center=875 mV`、`mem=750 mV` 是安全的电压匹配）。
- 变频 `set_rate` 时填写 `ddr_psci_param->hz`（Hz）、`wait_flag1=1`、`wait_flag0=1`（`lcdc_type`/`vop_scan_line_time_ns` 在无 VOP 耦合时取 0），发 `DRAM_SET_RATE` SMC；若 `res.a1`（int 解释）等于 `SIP_RET_SET_RATE_TIMEOUT`（`-6`），进入超时等待流程：`enable_irq` → CPU latency QoS 限制 0 → 发 `MCU_START`（`x1=0, x2=0, x3=0x0c`）→ `wait_event_timeout` 等完成中断（85 ms，与 BSP `17*5` 一致）→ 超时则调用 `DRAM_POST_SET_RATE` 恢复 → 恢复 QoS 默认并 `disable_irq`。
- **DFI 并发保护**：BSP 源码注释明确警告“RK3588 platform may crash if the CPU and MCU access the DFI/DMC registers at same time”，BSP 用 `rockchip_opp_dvfs_lock` 保护。我们在精简驱动中用同一把 `dmcfreq->lock` 互斥锁同时包住 `.target`（变频全过程）和 `.get_dev_status`（读 `rockchip-dfi` 事件计数器），从软件上彻底杜绝 CPU 读 DFI 与固件/MCU 切频并发。默认 `performance` governor 本身也不启动周期轮询读 DFI。
- **并发与休眠安全**：变频全程 `mutex_lock` + `cpus_read_lock` 防止 CPU 热插拔并发；PM suspend/resume 调用标准 `devfreq_suspend_device` / `devfreq_resume_device` 与 `devfreq_event_disable/enable_edev`（仿照主线 `rk3399_dmc.c`）。默认 `governor = "performance"` 锁最高 OPP；若用户手动切 `simple_ondemand`，驱动也已按 `upthreshold=40`、`downdifferential=20`（官方 DTS 默认）和 DFI 统计做好支持。

### 6.3 模块与 initramfs 兼容策略

- 原厂 `uInitrd` 里有约 1600 个文件、包含 `/usr/lib/modules/7.3.8-rockchip-rk3588/kernel/...` 下的 `.ko` 模块。
- 因为新内核 `KVER`（通过自动推导 `LOCALVERSION`）与原厂完全相同（`7.3.8-rockchip-rk3588`），且 `PREEMPT`、`SMP`、`mod_unload`、`MODVERSIONS=n`、`MODULE_SIG=n` 完全一致，`vermagic` 字符串完全相同（`7.3.8-rockchip-rk3588 SMP preempt mod_unload aarch64`），且 eMMC/mmc/PCIe/NVMe 等启动关键驱动在 `.config` 中保持与原厂相同的 `=y` 内建状态，因此**原厂 `uInitrd` 不需要改动即可继续挂载根分区**。
- `/lib/modules/7.3.8-rockchip-rk3588/` 在 rootfs 中通过覆盖我们编译的 `modules_install` 文件 + 重新运行 `depmod` 更新，未覆盖到的原有多余 `.ko` 也保留（vermagic 一致均可加载），并删除指向编译机路径的 `build`/`source` 软链接保持整洁。

---

## 7. 排查过程中走过的弯路与工程教训（诚实记录，防止重犯）

这一部分是本项目的宝贵经验库，后续维护者请注意：

1. **曾怀疑 32-bit 总线，后用硬数据证伪**：
   早期因单核 `ldnp`（非临时读绕过 L1 预取）带宽低或换算系数理解偏差，怀疑总线只有 32-bit。后来用 DFI 4 通道硬件计数器确认 4 个通道流量精确各占 25%，且 DDR blob `channel mask=15`，证实是 **64-bit（4×16-bit）**。
2. **曾把 `aclk_center_root=702MHz` 与 `aclkm_dsu=594MHz` 说成“异常低档”**：
   查 BSP `rk3588s.dtsi` `cru assigned-clock-rates` 和 `clk-rk3588.c` 的 mux 表/`CLK_DIVIDER_READ_ONLY` 标志后确认二者是官方设计值。已在 README 与本文件中明确纠正，避免后人走改时钟分频的弯路。
3. **曾以为缺“瑞芯微 SLC 驱动”**：
   在 BSP 整棵源码与 TF-A 中都没有该驱动；RK3588 的 3MB 共享缓存是 DSU L3（已在工作）。不要再去写不存在的 SLC 驱动。
4. **曾以为开 `CONFIG_INTERCONNECT=y` 就能解决 NoC 带宽**：
   核实 `drivers/interconnect/` 没有 Rockchip 后端后确认这只是空框架。真正有效的是官方固件初始化 + 官方 `rockchip_dmc` 变频/初始化路径。
5. **`/dev/mem` 直接读取 `DSUCRU`（`0xfd818000`）导致整板硬挂死（严重教训）**：
   - 为了看 `aclkm_dsu` 的分频寄存器原始值，曾在板子上用 Python `mmap` `/dev/mem` 读 `0xfd818000`。
   - 该区域属于安全侧/受防火墙保护的时钟寄存器，非安全世界（Normal World）访问后 AXI 事务得不到响应，直接把 CPU/总线卡死：WiFi SSH 中断、有线网口 PHY 链路虽然保持 2.5Gbps Up 但 CPU 不再发出任何 DHCP/ARP 响应（监听 UDP 67 收不到板子报文），ping 全超时。
   - **只能由用户物理硬断电重启恢复**。重启后内核、文件系统和 eMMC 数据完好无损。
   - **规则**：本项目所有脚本与测试工具**严禁通过 `/dev/mem` 读写 CRU/DSUCRU/安全 GRF 等寄存器**。所有频率/时钟信息一律从标准 Linux 接口读取（`/sys/kernel/debug/clk/clk_summary`、`/sys/class/devfreq`、`modinfo`、内核 `rockchip-dfi` 驱动或用户态内存压测软件），绝不裸摸未知权限的 MMIO 寄存器。
6. **内核编译构建参数必须精确对齐，否则模块加载失败或 WiFi 丢失**：
   - `orange-pi-7.3` 的 `CONFIG_LOCALVERSION=""`，`KVER` 的后缀 `-rockchip-rk3588` 是 Makefile 命令行 `LOCALVERSION=` 传入的。如果忘了传，`kernelrelease` 会变成 `7.3.8`，导致 `/lib/modules/7.3.8-rockchip-rk3588` 找不到模块。项目脚本自动从原厂 `KVER` 反推 `LOCALVERSION` 并断言 `kernelrelease` 相等。
   - `CONFIG_PREEMPT=y`（非 `PREEMPT_DYNAMIC`）、`SMP`、`MODVERSIONS=n`、`MODULE_SIG=n` 保持与原厂一致，否则 vermagic 不匹配。
   - 公开源码 `orange-pi-7.3` 的 12 月 6 日提交缺 `rockchip_wlan` 源码，必须选 12 月 18 日之后包含 WiFi 驱动的公开提交（本项目固定 `1859415f`）。
7. **`git grep` 不加 `-E` 时的正则假阴性**：
   `git grep "a\|b"`（BRE 写法）在 `git grep` 自带的正则实现里 `\|` 被当成字面字符，导致搜索 `dmc\|slc` 返回“没有匹配”的假阴性。统一改用 `git grep -E` 或 `grep -E`。
8. **`git fetch` 短 SHA 与管道退出码**：
   GitHub 默认不允许 `git fetch origin <7位短SHA>`（报 `couldn't find remote ref`），必须用完整 40 位 SHA（`git fetch --depth 1 origin <full40sha>`）或 fetch 分支；管道 `cmd | tail` 在 Bash 里不加 `set -o pipefail` 时退出码取 `tail` 的 0，会把 `cmd` 的失败吃掉。下载大源码用 `curl --retry-all-errors` 从 codeload 拉 tarball 比 git smart HTTP 在代理下更稳。
9. **WSL 中文路径与 `LANG=C` 编码坑**：
   WSL 里 `export LANG=C` 时，访问 `/mnt/d/软件/...` 会把 UTF-8 中文名按其他编码解释（出现 `Invalid or incomplete multibyte`、loop 设备挂载失败，甚至在 D 盘根目录创建出乱码名目录 `D:\<乱码>`，我们已核实内容后清理）。规则：
   - WSL 脚本统一 `export LANG=C.UTF-8`。
   - **绝不把中文路径写进 bash 脚本字符串里**；跨 WSL 挂载/交换的文件一律通过纯 ASCII 暂存目录（NTFS 上硬链接或拷贝）进出，Windows 中文路径只交给 Windows Python 原生文件 API 处理。
10. **`set -o pipefail` 下 `find ... | head -n N` 的 SIGPIPE（退出码 141）**：
    `head` 提前关闭管道导致上游 `find` 收 SIGPIPE，`pipefail` 令整个脚本中止。改用 `find ... -print -quit`（单文件）或 `sed -n '1,Np'`（会读完整输入不关管道）。
11.5. **`devfreq_event_get_edev_by_phandle` 在驱动未就绪时返回 `-ENODEV`，必须转成 `-EPROBE_DEFER`（实机验证）**：
    - 首次完整刷机后 DMC 在 `0.169s` 探测，日志报 `rk3588-dmc-freq dmc: error -ENODEV: cannot get devfreq-event device`。原因：`devfreq-event.c:255` 在 `devfreq_event_list` 里还找不到已注册的 `edev` 时返回的是 **`ERR_PTR(-ENODEV)`**（不是 `-EPROBE_DEFER`），而 `rockchip-dfi` 是之后才完成 probe 的。内核只对返回 `-EPROBE_DEFER` 的设备做延后重试，返回 `-ENODEV` 就再也不重试了。
    - 修正（与主线 `rk3399_dmc.c` 一致）：先检查 DT 是否缺 `devfreq-events` 属性（缺则返回 `-ENODEV` 表示永久配置错误），否则只要 `edev` 获取返回 `IS_ERR` 就统一返回 **`-EPROBE_DEFER`**。
    - 修正后实机重启日志完整验证通过：`Rockchip BL31 DDR SMC version 0x100`，`DMC OPP 0..3`（`528000000 / 1068000000 / 1560000000 / 2736000000 Hz`，电压 `center=875000 uV, mem=750000 uV`），`RK3588 DMC devfreq ready: governor=performance cur_freq=2736000000 Hz`；`/sys/class/devfreq/dmc` 正常生成，`vdd_ddr_s0` 电压被驱动成功设为官方配对的 `875000 uV`，`dmesg` 无任何 Oops/WARNING。
12. **不能对跨进程/跨工具测的数字直接混比**：第一次用 `gcc 11.2 -march=armv8.5-a` 交叉编译的静态 `tinymembench` 跑出的 `C copy backwards` 与之前板子原生编译的 `tinymembench`（9526 MB/s）数值不同，说明编译器与指令集参数会影响 C 循环代码生成，做严格 A/B 对比必须使用**同一个静态二进制**在前后两个状态下各跑一遍。此外 `tinymembench` 完整测试后面的随机延迟阶段耗时很长，长时间独占 `exec_command` 同步读取容易超时残留后台进程；应使用板子本地后台脚本输出到文件、完成后再读取，或跑完带宽段后清理精确进程名。
11. **Python `try ... return` 中的 `finally: umount`**：
    `find_rootfs` 第一版在 `try` 块里 `return p, mnt` 并写 `finally: unmount_loop(mnt)`，结果 Python 语义在返回前先执行 `finally` 把根文件系统卸载了，调用方拿到一个已卸载的空挂载点。改为：仅在失败候选上 `umount`，命中后直接返回，由调用方的 `try/finally` 负责卸载。

---

## 8. 上机实测结果与验证闭环（2026-12-23 实机验证完成）

### 8.1 离线/编译期硬验证（全部通过）

- 纯净出厂镜像 SHA256 与官方 `.img.sha`（`73a01fa4...`）完全一致。
- `kernel/patches` 的补丁在干净内核源码文件上通过 `git apply --check` 与 `git apply`，打补丁后文件与编译树逐字节一致（包含 `-EPROBE_DEFER` 修复版 `0002` 补丁）。
- 内核 `Image` + `modules` + `dtbs` 全量编译成功：3541 个 `.ko`（含树内 `bcmdhd.ko`），`bcmdhd.ko` vermagic 为 `7.3.8-rockchip-rk3588 SMP preempt mod_unload aarch64`；`.config` 与原厂相比只有 5 行预期差异。
- `uboot.img` BL31 FIT 重打包与 DDR 2750 官方 `ddrbin_tool.py` 参数回读验证、RKNS SHA256 自校验全部通过。

### 8.2 官方手册 RKDevTool 整片刷机（MaskROM → eMMC）

- 按手册 2.5.1 节配置（`rk3588_linux_emmc.cfg` 导入后的两行：`Loader` = `MiniLoaderAll.bin`、`EMMC/linux` 地址 `0x0` = 镜像、勾选 `强制按地址写`），在 MaskROM 模式下整片写入 eMMC。
- 日志完整走完 `下载Boot成功` → `下载IDB成功` → `开始切换存储到EMMC` → `正在下载 orangepi...(100%)` → **`下载完成`**（用时 258.5 秒），随后 USB 断开，板子按手册描述自动启动。

### 8.3 首次刷机后上电验证与 `-EPROBE_DEFER` 修复闭环

- 第一次刷入的内核（`#1`）正常启动进 eMMC 根分区（`/dev/mmcblk0p1`），`bcmdhd` WiFi 正常加载，注入的私有 netplan WiFi 配置在开机时自动连上 `<REDACTED_WIFI_CREDENTIAL>`（`<LAN_IP>`），root 密码 `orangepi` 正常 SSH。
- 但 `#1` 内核 DMC 驱动因 `edev` 未就绪时透传了 `-ENODEV` 而未重试（见踩坑 11.5）。改为 `-EPROBE_DEFER` 后增量重编 `Image`（17 秒完成），通过 `/boot/vmlinuz-...` 原子替换并重启，DMC 成功 probe 并注册全部官方 OPP。
- 随后用 `build.py` 重新生成最终交付 `.img`，并独立验证 **交付 `.img` 内的 `idbloader`、`vmlinuz`、板级 `DTB` 与正在运行的板子 eMMC 中的对应文件逐字节 SHA256 一致**：
  - `idbloader` SHA256：`9c55e3913a340094b5e37de39d31b50147c58df1af9393b6c994b03da4d38497`（板子 eMMC 扇区 64 直接 `dd` 读取比对一致）
  - 内核 `Image` SHA256：`e93df12b9c41975e3b579a300fae41abc609d1dd33f913096a8af158eeecb9a2`
  - 板级 `DTB` SHA256：`597485a307375b9f307c19c0f6b53cfd9ce7ee5e1feadd6b2368e0174ac7b9e3`

### 8.4 官方 BL31 v1.56 运行状态与 DMC 真实变频验证

- DMC probe 日志完整出现：`Rockchip BL31 DDR SMC version 0x100`、四档 OPP（`528 / 1068 / 1560 / 2736 MHz`，最高档 `center=875000 uV`、`mem=750000 uV`）、`RK3588 DMC devfreq ready: governor=performance cur_freq=2736000000 Hz`。`dmesg` 中无 `BUG/Oops/WARNING/Call trace`。
- 与 mainline TF-A 相比，换官方 BL31 后 `scmi_clk_ddr` 能正确读出 `2736000000` Hz（TF-A 下该 SCMI 时钟显示为 0）。
- **DMC 动态变频实测**（板子本地飞行记录脚本逐步 `sync` 记录）：
  - `performance`（`2736 MHz`）→ 写 `simple_ondemand`（`rc=0`，25 ms 返回）→ 空闲 6 秒实测 `cur_freq` 和硬件 `scmi_clk_ddr` **均为 `528000000` Hz**；
  - 启动内存负载后 1 秒内自动拉回 **`2736000000` Hz**（负载后 4 次采样全部稳定在 2736 MHz）；
  - 再切回 `performance` 稳定锁在 `2736000000` Hz；全程电压随档正常调节、WiFi/SSH 稳定在线、无任何错误日志；
  - `trans_stat` 精确记录 `528 MHz` 驻留 `6248 ms`、`2736 MHz → 528 MHz` 1 次、`528 MHz → 2736 MHz` 1 次（`Total transition : 2`）。

### 8.5 内存带宽与压测实测数据

**同二进制 `bw_stress` 前后对比（CPU governor `performance`，DDR 均为官方 2736 MHz 实锁频率）**：

| 测试项 | BL31+DDR2736、DMC 驱动未加载 | DMC 激活 `performance`（含 875 mV 电压配对） | 提升 |
|---|---|---|---|
| `libc-memcpy` 1×A76 | 19.69 GB/s | 26.57 GB/s | +35.0% |
| `libc-memcpy` 2×A76 | 20.68 GB/s | 28.44 GB/s | +37.5% |
| `libc-memcpy` 4×A76 | 19.93 GB/s | 24.48 GB/s | +22.8% |
| `Write-stnp` 4×A76 非临时写 | 20.73 GB/s | 26.47 GB/s | +27.7% |
| `NT-Copy` 4×A76 | 20.36 GB/s | 25.32 GB/s | +24.4% |
| 60s 写读校验完成轮数（4×A76） | 4,224 轮（0 误码） | **5,433 轮（0 误码）** | **+28.7%** |

**原生 GCC 15.2 `-O2`（Makefile 默认参数）编译的 `tinymembench` 同口径对比**：

| 指标 | 原厂 TF-A + 原厂 7.3.8（DDR 2736） | 完整修补（BL31 v1.56 + DDR2750 + DMC `performance`） | 提升 |
|---|---|---|---|
| `C copy backwards` | 9,526.3 MB/s | **12,422.2 MB/s** | **+30.4%** |
| `standard memcpy` | 10,160.2 MB/s | **13,140.5 MB/s** | **+29.3%** |
| `standard memset` | 23,328.9 MB/s | **29,948.9 MB/s** | **+28.4%** |
| `C copy prefetched (64 bytes step)` | 10,171.7 MB/s | **13,670.5 MB/s** | **+34.4%** |

压测后温度约 61–62°C（远低于 NPU 85°C 被动降频阈值），CPU governor 恢复 `ondemand`，DMC 保持 `performance` 2736 MHz。

### 8.6 NPU 官方最高频率（板子运行时配置，不进开源项目逻辑）

- 原镜像与修补镜像均已验证 NPU `rocket` 驱动 + `/sys/class/devfreq/fdab0000.npu` 支持 `performance` governor 和 `userspace/set_freq`。
- 官方最高 OPP 为 **`1000 MHz`（1.0 GHz）**，电压 **`850000` µV（850 mV）**。
- 用户板子上已通过 `npu-max-freq.service`（systemd `enabled` + `active`）设为每次开机自动切 `performance` 锁 1.0 GHz，实测 `cur_freq=1000000000` Hz、`scmi_clk_npu=1000000000` Hz、`vdd_npu_s0=850000` uV，`npu-thermal`（85°C 被动温控）正常 `enabled`。
