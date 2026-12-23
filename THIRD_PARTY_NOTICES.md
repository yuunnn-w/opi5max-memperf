# 第三方与官方资源来历、许可证及上游拉取说明（THIRD_PARTY_NOTICES）

`opi5max-memperf` 是一个**上游补丁/叠加（overlay）项目**：**git 仓库内不存放任何第三方源码压缩包、预编译工具链或固件二进制 blob**。所有第三方和官方资源在构建/测试时由脚本从各自的**官方或原厂上游仓库**实时拉取到本地 `.cache/upstream/`（已在 `.gitignore` 中忽略），并按 `manifest.json` 中的固定 commit 与 SHA256 做严格校验。

机器可读的完整清单位于仓库根目录的 **`manifest.json`**（`manifest_version: 2`）。

---

## 1. 一键拉取与校验命令

```bash
# 拉取默认必需资源（瑞芯微官方 BL31、ddrbin_tool.py、LICENSE，以及瑞芯微官方内核 develop-6.1 参考源码）
# 已存在且 SHA256 匹配的文件自动命中缓存，不会重复下载
python3 scripts/fetch_upstreams.py

# 如需代理（例如本机代理 http://127.0.0.1:7890）
python3 scripts/fetch_upstreams.py --proxy http://127.0.0.1:7890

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
| **linux-orangepi** | <https://github.com/orangepi-xunlong/linux-orangepi> | `orange-pi-7.3` | `1859415fbd180a563a2b4b11e6a9247c2d25ebbf`（实测 Makefile 版本 `7.3.8`） | GPL-2.0 WITH Linux-syscall-note | **内核源码由上游 `orangepi-build` 自己拉取**（其 `arm64.conf` 中 `KERNELSOURCE` 指向该仓库，`rockchip-rk3588.conf` 在 `next` 分支设定 `KERNELBRANCH='branch:orange-pi-7.3'`），支持通过 `lib.config` 设 `KERNELBRANCH=commit:<sha>` 固定版本。可选的 tarball（`https://codeload.github.com/orangepi-xunlong/linux-orangepi/tar.gz/<ref>`）仅供快速补丁/编译检查。 |
| **u-boot-orangepi** | <https://github.com/orangepi-xunlong/u-boot-orangepi> | `v2017.09-rk3588` | 由上游 `orangepi-build` 在构建时解析拉取 | GPL-2.0+ | U-Boot 源码同样由上游 `orangepi-build` 拉取编译；`u-boot.itb` 由上游 Makefile 调用 `decode_bl31.py` 把我们指定的 BL31 ELF 段拆包打进 FIT。 |
| **Orange Pi rkbin-tools 分支**（说明） | <https://github.com/orangepi-xunlong/rk-rootfs-build/tree/rkbin> | `rkbin` | 构建时由上游 `rkbin-tools.sh` 扩展拉取 | 含瑞芯微工具许可 | **注意区分**：上游 `orangepi-build` 的 `rkbin-tools.sh` 拉的是 **Orange Pi 自己的 fork/分支**（提供 `loaderimage`/`trust_merger` 等打包工具与 `DDR_BLOB`），**不是**瑞芯微官方 `rockchip-linux/rkbin` 仓库。这正是我们单独从瑞芯微官方 `rkbin` 拉取 BL31 与 `ddrbin_tool.py` 的原因。 |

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
- **为什么不使用 `next` 默认的 mainline TF-A v2.13.0 BL31？**
  上游家族配置 `external/config/sources/families/include/rockchip64_common.inc:70-79` 中，只有 `BRANCH == "next"` 会把 `BL31_PATH` 指到预编译的 mainline TF-A `rk3588_bl31_tfa_v2.13.0.elf`（`current` 分支仍使用瑞芯微 `rk3588_bl31_v1.56.elf`）。mainline TF-A 的 RK3588 平台代码没有实现瑞芯微私有的 DDR SMC 服务（`SIP_DRAM_CONFIG = 0x82000008` / `SIP_SHARE_MEM = 0x82000009` 及 DDR CM0 邮箱频率切换协议），而这正是 RK3588 在 7.3 内核上进行可靠 DDR DVFS、L3/DSU/内存控制器协同和电压配对的基础。改用官方 BL31 v1.56 后，`dmesg` 中出现 `Rockchip BL31 DDR SMC version 0x100`，DMC 驱动得以正常探测和工作。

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
| **ARM Trusted Firmware (mainline TF-A)** | <https://github.com/ARM-software/arm-trusted-firmware>，标签 `v2.13.0` | BSD-3-Clause | 仅作为分析参考（确认 `next` 默认 BL31 缺少瑞芯微 DDR SMC 接口的原因）；我们不编译也不分发它。 |
| **tinymembench** | <https://github.com/ssvb/tinymembench>，commit `a2cf6d7e382e3aea1eb39173174d9fa28cad15f3` | MIT 风格许可（`LICENSES/LICENSE.tinymembench`） | 板端跑分工具。`bench/run_bench.sh` 优先用系统包（`sudo apt install tinymembench`），没有时从上述 commit 的 codeload URL 下载源码在板端编译，仓库不存放源码包。 |
| **Arm GNU Toolchain（交叉编译器）** | Arm 官方 `gcc-arm-11.2-2022.02` `aarch64-none-linux-gnu`（<https://developer.arm.com/-/media/Files/downloads/gnu/11.2-2022.02/binrel/gcc-arm-11.2-2022.02-x86_64-aarch64-none-linux-gnu.tar.xz>） | GPL-3.0 + GCC Runtime Library Exception | 我们最初手工验证驱动编译时使用 GCC 11.2.1。正常整机镜像构建中**工具链由上游 `orangepi-build` 自己下载和管理**（见上游 `external/config/toolchains/`）；快速冒烟 CI 使用 Ubuntu `gcc-aarch64-linux-gnu`。仓库不分发工具链。 |

---

## 4. 补丁与驱动代码本身的许可证来源说明

- `patches/kernel/0002-devfreq-add-rk3588-dmc-devfreq-driver.patch` 中的 DMC 驱动，参考并精简自瑞芯微/Orange Pi GPL-2.0 BSP 驱动（SMC 接口、`share_params` 布局、OPP 电压配对逻辑），针对 Orange Pi `linux-orangepi` `orange-pi-7.3` 内核的 devfreq / OPP / interconnect API 适配编写，采用 **GPL-2.0**。与瑞芯微原版相比的关键差异：
  - 去掉了对 7.3 主线驱动框架不兼容的私有依赖，保留通过 BL31 DDR SMC 进行真实硬件切频的路径（含 CM0/DDR FW 交互与 DCF 完成中断）；
  - 加入对 SCMI DDR 时钟实际锁频（如请求 2750 MHz、PLL 实锁 2736 MHz）与 devfreq OPP 对齐的处理；
  - 修复了在 regulator/clock 依赖未就绪时返回 `-EPROBE_DEFER` 导致驱动 probe 永久失败的问题（真机已验证 `probe` 成功并支持 `performance` / `simple_ondemand` 切频）。
- `patches/kernel/0001-arm64-dts-rockchip-5max-add-rk3588-dmc-opp-and-dfi.patch` 修改上游 GPL-2.0 设备树文件，同样为 GPL-2.0。四档 OPP 的电压值取自 Orange Pi 官方 BSP 配置（`center-supply` = `vdd_ddr_s0`、`mem-supply` = `vdd_log_s0`；最高档 2750 MHz 对应 `875000/875000/875000` 与 `750000/750000/800000`）。
- 项目自身的 Python/Bash 构建与校验脚本、overlay 模板、跑分脚本与文档采用 **MITNC-1.0（MIT + NO CLAUDE，`LicenseRef-MITNC-1.0`）**（见 `LICENSE`、`LICENSES/LICENSE.MITNC-1.0` 与 `LICENSES/LICENSE-NOTES.md`）；内核补丁（`patches/kernel/*.patch`）属于 GPL-2.0 内核/BSP 衍生代码，依法保持 **GPL-2.0** 许可证。
