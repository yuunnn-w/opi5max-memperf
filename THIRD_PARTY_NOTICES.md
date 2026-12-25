# 第三方与官方资源来历、许可证及上游拉取说明（THIRD_PARTY_NOTICES）

`opi5max-memperf` 是一个**上游补丁/叠加（overlay）项目**：**git 仓库内不存放任何第三方源码压缩包、预编译工具链或固件二进制 blob**。所有第三方和官方资源在构建/测试时由脚本从各自的**官方或原厂上游仓库**实时拉取到本地 `.cache/upstream/`（已在 `.gitignore` 中忽略），并按 `manifest.json` 中的固定 commit 与 SHA256 做严格校验。

机器可读的完整清单位于仓库根目录的 **`manifest.json`**（`manifest_version: 2`）。

---

## 1. 一键拉取与校验命令

```bash
# 拉取默认必需资源（瑞芯微官方 BL31、ddrbin_tool.py、LICENSE，以及瑞芯微官方内核 develop-6.1 参考源码）
# 已存在且 SHA256 匹配的文件自动命中缓存，不会重复下载
python3 scripts/fetch_upstreams.py

# 如需通过代理下载：
python3 scripts/fetch_upstreams.py --proxy <proxy_url>

# 同时下载 Orange Pi linux-orangepi 内核源码 tarball（仅用于快速补丁/编译冒烟，整机镜像构建不需要它）
python3 scripts/fetch_upstreams.py --with-kernel-tarball

# 从 CI/网络拉取 orange-pi-7.3 分支当前最新 commit 的 tarball（不修改仓库里的 manifest.json）
python3 scripts/fetch_upstreams.py --with-kernel-tarball --kernel-ref <commit_sha>

# 校验所有缓存资源 SHA256 / 大小 / 版本是否与 manifest 一致
python3 scripts/verify_resources.py

# 解析所有上游仓库分支最新 HEAD，拉取并自动更新 manifest.json 与 LICENSES/LICENSE.rkbin
python3 scripts/fetch_upstreams.py --latest --with-kernel-tarball
```

`fetch_upstreams.py` 解析分支最新 commit 使用 `git ls-remote`（不消耗 GitHub REST API 配额）。所有 `raw_file` 资源从 `raw.githubusercontent.com/<owner>/<repo>/<commit>/<path>` 按 **不可变 commit SHA** 下载并核对 SHA256。

---

## 2. 上游仓库与固定版本清单

### 2.1 Orange Pi 构建框架与内核（镜像构建主力上游）

| 项目 | 上游地址 | 分支 | 参考固定 commit（manifest `pinned_ref`） | 许可证 | 用途与拉取方式 |
|---|---|---|---|---|---|
| **orangepi-build** | <https://github.com/orangepi-xunlong/orangepi-build> | `next` | `ac0392d903a0a0fefd4efbb86435535e8e2a47bb` | GPL-2.0 | 上游整机镜像构建系统。由 `scripts/build_upstream.sh` 或 CI 通过 `git fetch --depth 1` 拉取到工作目录（**不放进本仓库**）。我们通过原生 `userpatches/` 机制叠加补丁，**不修改其任何 git tracked 文件**。 |
| **linux-orangepi** | <https://github.com/orangepi-xunlong/linux-orangepi> | `orange-pi-7.3` | `1859415fbd180a563a2b4b11e6a9247c2d25ebbf`（Makefile 版本 `7.3.8`） | GPL-2.0 WITH Linux-syscall-note | **内核源码由上游 `orangepi-build` 自己拉取**（其 `arm64.conf` 中 `KERNELSOURCE` 指向该仓库，`rockchip-rk3588.conf` 在 `next` 分支设定 `KERNELBRANCH='branch:orange-pi-7.3'`），支持通过 `lib.config` 设 `KERNELBRANCH=commit:<sha>` 固定版本。可选的 tarball（`https://codeload.github.com/orangepi-xunlong/linux-orangepi/tar.gz/<ref>`）仅供快速补丁/编译检查。 |
| **u-boot-orangepi** | <https://github.com/orangepi-xunlong/u-boot-orangepi> | `v2017.09-rk3588` | 由上游 `orangepi-build` 在构建时解析拉取 | GPL-2.0+ | U-Boot 源码同样由上游 `orangepi-build` 拉取编译；`u-boot.itb` 由上游 Makefile 调用 `decode_bl31.py` 把我们指定的 BL31 ELF 段拆包打进 FIT。 |
| **Orange Pi rkbin-tools 分支**（说明） | <https://github.com/orangepi-xunlong/rk-rootfs-build/tree/rkbin> | `rkbin` | 构建时由上游 `rkbin-tools.sh` 扩展拉取 | 含瑞芯微工具许可 | 上游 `orangepi-build` 的 `rkbin-tools.sh` 拉取的是 Orange Pi 维护的该分支（提供 `loaderimage`/`trust_merger` 等打包工具与 `DDR_BLOB`）。本项目所需的官方 BL31 ELF 与 `ddrbin_tool.py` 则从瑞芯微官方 `rockchip-linux/rkbin` 仓库单独拉取（见 2.2 节）。 |

### 2.2 瑞芯微官方上游资源（本项目的核心外部输入，全部来自 Rockchip 官方仓库）

来源仓库：**`https://github.com/rockchip-linux/rkbin`**，分支 `master`，manifest 固定 commit `3e288fe814e059dd06833495f845cab04ac20a5c`。

| 资源 | 上游仓库内路径与原始下载 URL | 本地缓存路径（gitignored） | 大小（字节） | SHA256 |
|---|---|---|---|---|
| **官方 BL31 v1.56 ELF**（集成 Rockchip ATF/OP-TEE 与 DDR SMC 服务） | `bin/rk35/rk3588_bl31_v1.56.elf`<br><https://raw.githubusercontent.com/rockchip-linux/rkbin/3e288fe814e059dd06833495f845cab04ac20a5c/bin/rk35/rk3588_bl31_v1.56.elf> | `.cache/upstream/rkbin/rk3588_bl31_v1.56.elf` | 365,344 | `2864c2fc36333e03e7e3fe6459225d320d310850b4ac7620d1f3601efb7d4a9b` |
| **官方 `ddrbin_tool.py` v1.35** | `tools/ddrbin_tool.py`<br><https://raw.githubusercontent.com/rockchip-linux/rkbin/3e288fe814e059dd06833495f845cab04ac20a5c/tools/ddrbin_tool.py> | `.cache/upstream/rkbin-tools/ddrbin_tool.py` | 214,935 | `1edfd0cbfed0f7650523d03881822015ba1301bb412629d54b2fca892eea86a7` |
| **rkbin 官方 LICENSE** | `LICENSE`<br><https://raw.githubusercontent.com/rockchip-linux/rkbin/3e288fe814e059dd06833495f845cab04ac20a5c/LICENSE> | `.cache/upstream/rkbin/LICENSE`（仓库内同步副本 `LICENSES/LICENSE.rkbin`） | 1,359 | `1b3cfbd212ef0e645b34aa6beee07343ce954a4f512338f12317ab297a9c9829` |

- **许可证**：瑞芯微专有许可（`LICENSES/LICENSE.rkbin`，原文随 `rkbin` 仓库分发）。允许为在瑞芯微芯片上使用而复制、分发及修改其提供的内容；**禁止反汇编/逆向工程、禁止去除或修改版权/许可声明**。本项目严格遵守：
  - 对 BL31 ELF **从不反汇编、不逆向、不修改字节**，原封不动作为链接输入交给上游 U-Boot 构建；
  - 对 `ddrbin_tool.py` **只按其公开 CLI 接口正常调用**（`-g` 导出参数文本、写入参数键后由官方工具自行完成重打包），不改动该工具代码；RKNS 容器的 SHA256 哈希重算由我们自己的 `scripts/ddr_rkns.py` 按瑞芯微公开启动头结构计算。
- **使用官方 BL31 v1.56 的原因**：
  上游家族配置 `external/config/sources/families/include/rockchip64_common.inc:70-79` 中，只有 `BRANCH == "next"` 会把 `BL31_PATH` 指到预编译的 mainline TF-A `rk3588_bl31_tfa_v2.13.0.elf`（`current` 分支仍使用瑞芯微 `rk3588_bl31_v1.56.elf`）。mainline TF-A 的 RK3588 平台代码没有实现瑞芯微私有的 DDR SMC 服务（`SIP_DRAM_CONFIG = 0x82000008` / `SIP_SHARE_MEM = 0x82000009` 及 DDR CM0 邮箱频率切换协议），这些是 RK3588 进行 DDR 动态调频（DVFS）与电压配对所需的固件接口。改用官方 BL31 v1.56 后，内核 DMC 驱动可通过 SMC 正常完成探测与切频。

### 2.3a 官方 NPU 内核驱动与 RKNN 运行时（`--npu-driver official`，默认模式）

- **厂商 NPU 内核驱动源码**（对应 `patches/npu-official/0003`）：
  - 主来源：`https://github.com/rockchip-linux/kernel` 分支 `develop-6.12`，解析分支 commit `470f9dccbdc42e7b8a824d0a5c5640a10e9457d2` 下的 `drivers/rknpu`（驱动版本 `0.9.8`），许可证 **GPL-2.0**（见 `manifest.json` 中 `rockchip_rknpu_driver_kernel`）。
  - 主线兼容参考：`https://github.com/w568w/rknpu-module` commit `d54da0ea6c2e9fe86b1fef9472a3943dc65edd89`（**GPL-2.0**，仅作部分文件与主线 DRM/dma-buf 兼容改动的参考来源，`manifest.json` `reference_only` 记录）。补丁已按目标 `orange-pi-7.3` 内核做电源域、共享中断与 IOMMU 映射适配。
- **官方 RKNN 闭源运行时**（构建时从 `airockchip/rknn-toolkit2` 拉取，**不提交进 git**；`fetch_upstreams.py` 默认在 `official` 模式下载并核对 SHA256）：
  - 仓库：<https://github.com/airockchip/rknn-toolkit2>，固定 commit `2c723177a94fac65cbc036d722907ddbc91980cf`（提交说明 `Update RKNN SDK to V2.5.0`，SDK 版本 `V2.5.0`）。

| 文件 | 上游仓库内路径 | 本地缓存（gitignored） | 大小（字节） | SHA256 |
|---|---|---|---|---|
| `librknnrt.so` | `rknpu2/runtime/Linux/librknn_api/aarch64/librknnrt.so` | `.cache/upstream/rknn-runtime/librknnrt.so` | 8,189,368 | `4b6cc575bedf8952b13db4b1190fa3b3d2ac213f00be774ff6ccd19d651970c0` |
| `LICENSE` | `LICENSE` | `.cache/upstream/rknn-runtime/LICENSE`（仓库内许可副本 `LICENSES/LICENSE.rknn-toolkit2`） | 7,639 | `d005b4a9a787ac1023fc7d353d9f263047e892b4edb9207303915e4a29b93c8e` |

  - 下载 URL 形式：`https://raw.githubusercontent.com/airockchip/rknn-toolkit2/<commit>/<上游路径>`。
  - **许可证**：随仓库分发的瑞芯微专有许可（原文保存在 `LICENSES/LICENSE.rknn-toolkit2`，并随镜像安装到 `/usr/share/licenses/librknnrt/LICENSE`）。本二进制不修改、不打补丁，原样由 `apply_overlay.py` 复制进 `userpatches/overlay/usr/lib/librknnrt.so` 安装到镜像 `/usr/lib/librknnrt.so`；`--npu-driver mainline` 时不拉取、不安装该二进制。

### 2.3 瑞芯微官方内核源码（用于协议与 ABI 交叉核对）

- 仓库：**`https://github.com/rockchip-linux/kernel.git`**（瑞芯微官方 Linux 内核仓库，**不是** Orange Pi fork）
- 分支：`develop-6.1`，固定 commit：`77168c8d5ab82399f65a80e9f807b50ba37cf483`
- 许可证：GPL-2.0（全文见 `LICENSES/LICENSE.GPL-2.0`）
- 拉取方式：`scripts/fetch_upstreams.py` 执行 `git fetch --depth 1 --filter=blob:none` 只取 commit/tree 元数据，再对清单中的 7 个文件逐个执行 `git show <commit>:<path>` 按字节提取（**不做整树 checkout**，因此不会触发 Windows NTFS 对 `aux.c`/`aux.h` 等保留文件名的报错），存放到 `.cache/upstream/rockchip-kernel-develop-6.1/`，并在 `.upstream-meta.json` 中记录每个文件的 SHA256。
- 提取的文件清单：
  - `include/linux/rockchip/rockchip_sip.h`（`SIP_DRAM_CONFIG`、`SIP_SHARE_MEM`、`SIP_RET_SET_RATE_TIMEOUT`、`SHARE_PAGE_TYPE_DDR` 枚举）
  - `include/soc/rockchip/rockchip_sip.h`（`ROCKCHIP_SIP_CONFIG_DRAM_*` 子命令号）
  - `drivers/devfreq/rockchip_dmc.c`（`struct share_params` 内存布局、`MAX_FREQ_COUNT`）
  - `drivers/devfreq/rockchip_dmc_common.c`
  - `drivers/devfreq/Kconfig`、`drivers/devfreq/Makefile`
  - `arch/arm64/boot/dts/rockchip/rk3588s.dtsi`
- 用途：**只读核对**。`scripts/check_protocol_against_rockchip.py` 在每次构建和 CI 中，将我们 `0002` 补丁里的 SMC 命令号、超时返回码和 `share_params` 字段顺序/类型/数组维度/总字节数（80 字节）与这份瑞芯微官方源码逐一比对，防止上游 ABI 漂移导致刷机后内核调用 SMC 出错。这些参考文件**不会**被打进镜像或补丁。

---

## 3. 其他参考与测试工具

| 资源 | 上游地址与版本 | 许可证 | 说明 |
|---|---|---|---|
| **ARM Trusted Firmware (mainline TF-A)** | <https://github.com/ARM-software/arm-trusted-firmware>，标签 `v2.13.0` | BSD-3-Clause | 仅用于核对上游 `next` 默认 BL31 缺少瑞芯微 DDR SMC 接口的原因；本项目不编译也不分发 TF-A。 |
| **tinymembench** | <https://github.com/ssvb/tinymembench>，commit `a2cf6d7e382e3aea1eb39173174d9fa28cad15f3` | MIT 风格许可（`LICENSES/LICENSE.tinymembench`） | 板端跑分工具。`bench/run_bench.sh` 优先用系统包（`sudo apt install tinymembench`），没有时从上述 commit 的 codeload URL 下载源码在板端编译，仓库不存放源码包。 |
| **Arm GNU Toolchain（交叉编译器）** | Arm 官方 `gcc-arm-11.2-2022.02` `aarch64-none-linux-gnu`（<https://developer.arm.com/-/media/Files/downloads/gnu/11.2-2022.02/binrel/gcc-arm-11.2-2022.02-x86_64-aarch64-none-linux-gnu.tar.xz>） | GPL-3.0 + GCC Runtime Library Exception | 正常整机镜像构建中工具链由上游 `orangepi-build` 自动下载和管理（见上游 `external/config/toolchains/`）；`check-patches` CI 使用 Ubuntu 仓库的 `gcc-aarch64-linux-gnu`。此处仅记录参考工具链版本信息，仓库不分发工具链。 |

---

## 4. 补丁与驱动代码本身的许可证来源说明

- `patches/kernel/0002-devfreq-add-rk3588-dmc-devfreq-driver.patch` 中的 DMC 驱动，参考并精简自瑞芯微/Orange Pi GPL-2.0 BSP 驱动（SMC 接口、`share_params` 布局、OPP 电压配对逻辑），针对 Orange Pi `linux-orangepi` `orange-pi-7.3` 内核的 devfreq / OPP / interconnect API 适配编写，采用 **GPL-2.0**。与瑞芯微 BSP 原版驱动的主要差异：
  - 去除 7.3 内核不具备的 BSP 私有子系统依赖，仅使用标准 devfreq/OPP/regulator API，保留通过 BL31 DDR SMC 切频的路径（含 CM0 交互与完成中断）；
  - 加入对 SCMI DDR 时钟实际锁频（如请求 2750 MHz、PLL 实锁 2736 MHz）与 devfreq OPP 对齐的处理；
  - 将 `devfreq-event`（DFI）尚未注册时返回的 `-ENODEV` 转换为 `-EPROBE_DEFER`，避免 DMC 先于 DFI 探测时驱动永久放弃加载；在不支持瑞芯微 DDR SMC 的固件上返回 `-ENXIO` 安全退出。支持 `performance` 与 `simple_ondemand` 调频策略。
- `patches/kernel/0001-arm64-dts-rockchip-5max-add-rk3588-dmc-opp-and-dfi.patch` 修改上游 GPL-2.0 设备树文件，同样为 GPL-2.0。四档 OPP 的电压值取自 Orange Pi 官方 BSP 配置（`center-supply` = `vdd_ddr_s0`、`mem-supply` = `vdd_log_s0`；最高档 2750 MHz 对应 `875000/875000/875000` 与 `750000/750000/800000`）。
- 项目自身的 Python/Bash 构建与校验脚本、overlay 模板、跑分脚本与文档采用 **MITNC-1.0（MIT + NO CLAUDE，`LicenseRef-MITNC-1.0`）**（见 `LICENSE`、`LICENSES/LICENSE.MITNC-1.0` 与 `LICENSES/LICENSE-NOTES.md`）；内核补丁（`patches/kernel/*.patch`）属于 GPL-2.0 内核/BSP 衍生代码，依法保持 **GPL-2.0** 许可证。
