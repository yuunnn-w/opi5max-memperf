# opi5max-memperf

[English](README.en.md) | 简体中文

面向 **Orange Pi 5 Max（RK3588）`linux7.3.8` 系统** 的内存子系统补丁项目。基于 Orange Pi 官方构建框架 [`orangepi-xunlong/orangepi-build`](https://github.com/orangepi-xunlong/orangepi-build)（`next` 分支），通过上游原生 **`userpatches/` 机制**叠加内核补丁、配置与 BL31 固件，并在构建完成后用瑞芯微官方工具写入官方最高 LPDDR5 参数档（`lp5_freq=2750`，PLL 实锁 **2736 MHz**）。

所有改动均使用官方规格内的参数与电压，不超频。仓库不存放第三方源码压缩包、交叉编译工具链或固件二进制，全部在构建时从上游拉取并按 `manifest.json` 校验 SHA256。

---

## 1. 修复内容与实现方式

原版 `1.0.6`（`BRANCH=next`）镜像存在三处导致 LPDDR5 无法按官方最高档运行的问题：

1. **BL31 缺少瑞芯微 DDR SMC 服务**：上游 `rockchip64_common.inc` 在 `BRANCH == next` 时将 `BL31_PATH` 设为 mainline TF-A `v2.13.0`。该版本未实现瑞芯微 `SIP_DRAM_CONFIG`（`0x82000008`）/ `SIP_SHARE_MEM`（`0x82000009`）DDR SMC 接口和 DDR CM0 变频固件。
2. **内核缺少 RK3588 DMC devfreq 驱动与设备树配置**：`orange-pi-7.3` 内核未包含 `rockchip_dmc.c`，板级 DTS 无 `dmc` 节点和 OPP 表，相关 Kconfig 未启用，DDR 频率与电压无法由系统管理或联动调节。
3. **DDR 初始化参数档位偏低**：上游 DDR blob（`v1.24`）默认 `lp5_freq=2400`（4800 MT/s），`f1/f2/f3` 为 `534 / 1320 / 1968` MHz；官方工具 `ddrbin_tool.py` 支持的 RK3588 LPDDR5 最高档位为 `lp5_freq=2750`（5472 MT/s 标称，PLL 实锁 2736 MHz）。

对应改动如下：

| 组件 | 实现 | 是否修改上游 tracked 文件 |
|---|---|---|
| **BL31** | 从 `rockchip-linux/rkbin` 拉取 `rk3588_bl31_v1.56.elf`（固定 commit + SHA256 校验），`userpatches/lib.config` 同时导出 `BL31_PATH`、`BL31` 环境变量并替换 `UBOOT_TARGET_MAP` 中的 `BL31=` 参数；构建出 `.img` 后，再由纯 Python 脚本 `scripts/patch_bl31_image.py` 在扇区 16384 的 FIT 中确定性写入官方 BL31 的全部 `PT_LOAD` 段（保留原 FIT 中 `uboot`/`fdt` 字节与加载地址不变，重算各节点 SHA256 与配置项），不依赖上游 U-Boot 自带的 `python2` 拆段脚本 | 否 |
| **内核补丁** | `patches/kernel/0001`：板级 DTS 使能 `&dfi`、新增 `dmc` 节点与 4 档 OPP（528 / 1068 / 1560 / 2750 MHz，官方电压三元组）。`0002`：新增 `drivers/devfreq/rockchip_dmc.c`（BL31 DDR SMC 通信、CM0 变频、电压联动、`devfreq-event` 未就绪时的 `-EPROBE_DEFER` 处理）及 Kconfig/Makefile 条目。由 `apply_overlay.py` 安装到 `userpatches/kernel/<KERNELPATCHDIR>/`，上游 `advanced_patch` 原生应用 | 否 |
| **内核配置** | 读取上游 `linux-rockchip-rk3588-next.config`，合并 `config/kernel.fragment` 中的 3 项（`CONFIG_ARM_ROCKCHIP_DMC_DEVFREQ=y`、`CONFIG_DEVFREQ_GOV_PERFORMANCE=y`、`CONFIG_DEVFREQ_GOV_SIMPLE_ONDEMAND=y`）与所选 NPU 驱动片段 `config/npu-official.fragment` 或 `config/npu-mainline.fragment`，写入 `userpatches/<LINUXCONFIG>.config` | 否 |
| **DDR 参数** | 构建出 `.img` 后，`scripts/patch_ddr_image.py` 调用官方 `ddrbin_tool.py` 修改 `idbloader` 内 DDR blob 的 `lp5_freq=2750`、`lp5_f1_freq_mhz=528`、`lp5_f2_freq_mhz=1068`、`lp5_f3_freq_mhz=1560`，其余参数保持不变；随后重算 RKNS 各段 SHA256 与头部哈希并写回扇区 64（`0x8000`） | 纯后处理，不修改 blob 代码 |

默认 DMC governor 为 `performance`（锁定 2736 MHz，配套 `center` = 875 mV / `mem` = 750 mV）。也可在系统中切换为 `simple_ondemand`（`upthreshold=40`、`downdifferential=20`），实测空闲约 6 秒降至 528 MHz，内存负载下 1 秒内回升至 2736 MHz。

### 1.1 NPU 驱动选项（`--npu-driver official|mainline`，默认 `official`）

| 模式 | 说明 |
|---|---|
| `official`（默认） | 使用瑞芯微官方厂商 NPU 驱动 `drivers/rknpu`（v0.9.8，源自 `rockchip-linux/kernel` `develop-6.12` 并适配到 `orange-pi-7.3`，补丁位于 `patches/npu-official/0003`）。驱动支持 16 个独立 IOMMU 域（`iommu_domain_id` 0–15，每域独立页表与 4 GiB IOVA 空间）。关闭开源 Rocket（`CONFIG_DRM_ACCEL_ROCKET` 未设置），启用 `CONFIG_ROCKCHIP_RKNPU=m`，将板级 NPU 设备树切换为厂商绑定，并开机自动加载 `rknpu`。同时通过上游原生 `userpatches/customize-image.sh` 与 `userpatches/overlay/` 安装官方 RKNN 闭源运行时 `librknnrt.so`（RKNN SDK V2.5.0，构建时从 `airockchip/rknn-toolkit2` 固定 commit 拉取并校验 SHA256，**仓库内不存放二进制**）及许可证文本。默认 devfreq governor 为 `performance`（锁定 OPP 最高档），可通过 `/sys/class/devfreq/fdab0000.npu/governor` 切换。 |
| `mainline` | 使用 Linux 主线/上游内核自带的开源 Rocket NPU 驱动（`CONFIG_DRM_ACCEL_ROCKET=m`），只应用 DMC 补丁 `0001`、`0002` 与 `config/kernel.fragment`，保持上游原生 `rknn_core_*` 设备树与 `rocket.ko` 模块，不安装 `rknpu` 补丁、`librknnrt.so` 或相关配置。 |

切换方式：
- 本地构建：`sudo bash scripts/build_upstream.sh --npu-driver mainline ...` 或 `python scripts/build.py --npu-driver mainline`；
- 手动叠加：`python3 scripts/apply_overlay.py --orangepi-build-dir ... --npu-driver mainline`（同一 `orangepi-build` 目录下切换模式会自动清理上一模式写入的补丁与 overlay 文件）；
- CI：`build-image` 手动触发可选输入 `npu_driver`（`official` / `mainline`）。`push` 与 `repository_dispatch` 自动触发默认构建 `official`。

两种模式均保留本项目的全部内存修复（BL31 v1.56、DMC 驱动与 OPP、DDR `lp5_freq=2750`），且 `build-image` 的 rootfs `.tar.lz4` 缓存可在两种模式间共享（NPU 用户态文件在缓存解包后的 `customize-image.sh` 阶段安装）。

---

## 2. 仓库结构

```text
opi5max-memperf/
├── .github/workflows/
│   ├── check-patches.yml         # 快速检查：协议核对、补丁应用、驱动与 DTB 交叉编译
│   └── build-image.yml           # 完整镜像构建、压缩、发布 Release 并保留最新 2 份
├── patches/
│   ├── kernel/                   # 0001 DTS/OPP 补丁、0002 DMC 驱动补丁、series
│   ├── npu-official/             # official 模式的 0003 厂商 rknpu 驱动移植与 DT 补丁（GPL-2.0）
│   └── orangepi-build/           # userpatches 集成说明
├── overlay/                      # lib.config / config-default 模板与 official 模式 rootfs overlay
├── config/
│   ├── kernel.fragment           # 3 个共享 DMC 内核配置覆盖项
│   ├── npu-official.fragment     # official NPU 驱动内核配置片段
│   ├── npu-mainline.fragment     # mainline NPU 驱动内核配置片段
│   └── ddr-2750.params           # 官方 DDR 2750 档四项 LPDDR5 参数
├── bench/                        # 板端带宽与数据完整性压测工具
│   ├── bw_stress.c               # 非临时访存/libc memcpy 带宽 + 60 秒写读校验压测
│   ├── run_bench.sh              # 板端一键测试入口（自动编译并恢复 CPU governor）
│   └── run_with_perf.sh          # 临时设置 CPU governor 并在退出时恢复的命令包装器
├── scripts/                      # 上游拉取、overlay 安装、BL31 FIT / DDR 后处理、镜像校验、构建与 Release 工具
├── docs/
│   ├── ARCHITECTURE.md           # 固件布局、BL31 差异、DMC 驱动协议与集成设计
│   ├── BENCHMARK.md              # 测试口径、测试方法与实测数据
│   └── REUSE_NEW_IMAGES.md       # 上游版本更新后的复用与适配指南
├── LICENSES/                     # 各组件许可证文本与适用范围说明
├── manifest.json                 # 上游仓库、固定 commit、下载 URL、SHA256 清单
├── THIRD_PARTY_NOTICES.md        # 第三方与官方资源来源及许可说明
└── LICENSE                       # MITNC-1.0（内核补丁为 GPL-2.0，见 LICENSES/LICENSE-NOTES.md）
```

---

## 3. 本地构建

### 3.1 Linux 主机（原生或 WSL2 shell 内）

需要 root 权限（loop 挂载、chroot、debootstrap），工作目录须位于 Linux 原生文件系统且路径不含空白字符，建议预留 60 GB 以上磁盘空间。

```bash
sudo bash scripts/build_upstream.sh \
  --release resolute \
  --image-variant desktop \
  --ddr 2750 \
  --work-dir /var/tmp/opi5max-memperf-work \
  --dist-dir "$PWD/dist"
```

常用参数：`--release resolute|trixie`、`--image-variant desktop|server|minimal`、`--ddr 2750|stock`、`--npu-driver official|mainline`（默认 `official`）、`--pin-upstream yes|no`、`--proxy <url>`、`--clean yes`、`--kernel-config <LINUXCONFIG>`、`--kernel-patch-dir <KERNELPATCHDIR>`。完整列表见 `sudo bash scripts/build_upstream.sh --help`。

输出目录（`--dist-dir`）包含：
- `*_memperf.img` 与 `.img.sha256`：最终镜像及校验和；
- `provenance.json`：构建溯源（上游 commit、BL31/工具 SHA256、补丁哈希、DDR 参数前后值、校验结果）；
- `verify_report.json`、`ddr_patch_report.json`、`protocol_check.json`、`orangepi-build.log`。

### 3.2 Windows + WSL2（从 Windows 命令行一键构建）

前置条件：已安装 WSL2 及 Ubuntu 发行版（默认名 `Ubuntu`，可用 `--wsl-distro` 指定），WSL 内以 root 执行，建议预留 60 GB 以上磁盘。

```powershell
# 默认：跟踪最新上游 next + orange-pi-7.3，DDR 2750 档，resolute desktop 镜像
python scripts/build.py

# 指定代理与镜像变体
python scripts/build.py --proxy http://127.0.0.1:7890 --image-variant desktop

# 固定到 manifest.json 中的 commit 并清理工作目录
python scripts/build.py --pin-upstream yes --clean yes
```

`build.py` 会将仓库构建所需文件复制到纯 ASCII 暂存目录（默认 `D:\opi5memperf_stage`），在 WSL 原生 ext4 目录（`/root/opi5memperf-src`、`/root/opi5memperf-work`）内编译，避免在 `/mnt/...`（DrvFS）上执行 chroot/mknod 导致的性能与权限问题；成品镜像写入 Windows 侧输出目录（默认 `<stage-dir>\dist`）。因此仓库本身位于中文路径下也可以正常构建。

### 3.3 在已有的 `orangepi-build` 检出上手动叠加

```bash
python3 scripts/fetch_upstreams.py
python3 scripts/apply_overlay.py --orangepi-build-dir /path/to/orangepi-build --image-variant desktop
cd /path/to/orangepi-build
sudo ./build.sh
python3 /path/to/opi5max-memperf/scripts/patch_ddr_image.py /path/to/output/images/<built>.img
python3 /path/to/opi5max-memperf/scripts/verify_built_image.py /path/to/output/images/<built>.img
```

---

## 4. CI 与 Release 策略

### 4.1 触发规则与并发控制

两个 workflow 均**不使用 `schedule` 定时触发和 `pull_request` 触发**，自动触发条件仅为：
- 本仓库 `main` 分支有 `push`；
- 收到 `repository_dispatch` 事件且 `event_type` 为 `orangepi-build-updated`（上游 `orangepi-build` 变动通知）。

此外保留手动 `workflow_dispatch` 入口，仅在手动触发时运行。`build-image` 设置 `concurrency: group: build-image, cancel-in-progress: true`，同一时刻最多运行一份镜像构建，新触发会取消尚未完成的旧构建。

### 4.2 `check-patches`（快速兼容性检查）

在 `ubuntu-24.04` 上执行，约 3–5 分钟：
1. 以 `official` 与 `mainline` 两个矩阵任务分别拉取所需资源（`official` 额外拉取并校验官方 `librknnrt.so` 与许可证）、瑞芯微参考源码及 Orange Pi 内核 tarball；
2. 运行 `check_protocol_against_rockchip.py`，逐项核对 11 个 SMC 宏常量与 80 字节 `share_params` 结构体布局；
3. 在上游 `orangepi-build` 检出上执行 `apply_overlay.py`，断言 `git diff --name-only` 为空（零 tracked 文件修改）；
4. 按上游 `advanced_patch` 相同的 `lsdiff` + `patch --batch -p1 -N` 流程打内核补丁，执行 `make olddefconfig` 并断言 3 个配置键为 `=y`；
5. 交叉编译 `drivers/devfreq/rockchip_dmc.o` 与 `rockchip/rk3588-orangepi-5-max.dtb`；`official` 额外编译全部 `drivers/rknpu/*.o` 并确认 DTB 含 `rockchip,rk3588-rknpu` 与运行时 overlay，`mainline` 额外编译 `drivers/accel/rocket/*.o` 并确认 DTB 含 `rockchip,rk3588-rknn-core`。

手动触发可选输入：`pin_upstream`（固定到 `manifest.json` commit）、`ob_ref`（`orangepi-build` 分支或 commit）。

### 4.3 `build-image`（完整镜像构建与发布）

默认参数：`image_variant=desktop`（Ubuntu GNOME 桌面版）、`release=resolute`、`ddr=2750`、`npu_driver=official`（手动 `workflow_dispatch` 可选 `mainline`）。`push` 与 `repository_dispatch` 触发在构建成功后自动发布 Release；手动 `workflow_dispatch` 可通过 `publish_release` 选择是否发布，也可将 `ddr` 设为 `stock`（保留上游 DDR 参数，仅应用 BL31 与内核补丁）。

- **只发布压缩镜像**：`scripts/prepare_release_assets.py` 使用 `xz -T0 -2` 压缩 `.img`；若 `.xz` 超过 1.9 GB（GitHub Release 单资产上限为 2 GiB），自动切分为 `*.part-0001` 等分卷。Release 附件包含压缩镜像（或全部分卷）、`SHA256SUMS.txt`、`raw_image_sha256.txt`、`provenance.json` 和 `RELEASE_NOTES.md`（含重组、解压、校验命令），不包含未压缩的 `.img`。
- **发布流程**：先创建 draft Release（tag 格式 `memperf-<UTC时间>-r<run_number>`），上传全部附件后再转为正式发布并设为 `--latest`，避免下载到上传未完成的 Release。
- **只保留最新 2 份 Release**：发布成功后运行 `scripts/prune_releases.py --keep 2 --keep-tag <本次tag>`，按创建时间仅保留最新 2 份已发布且 tag 以 `memperf-` 开头的 Release，删除更旧的 Release 及其附件以释放存储空间。删除时不加 `--cleanup-tag`（保留 git tag 与提交历史），不触碰 draft Release 或非 `memperf-` 前缀的 Release，且强制保留本次刚发布的 Release。
- **Actions Artifacts 不占大空间**：只上传 `provenance.json`、各校验 JSON 报告与 `.img.sha256`（保留 7 天），不上传原始大镜像。
- **默认语言环境配置**：`config-default.conf` 显式设置 `DEST_LANG="en_US.UTF-8"`（上游 resolute GNOME 桌面会在此基础上自动生成 `en_US.UTF-8` 与 `zh_CN.UTF-8` 两种语言环境）。上游 `configuration.sh` 未给 `DEST_LANG` 设兜底默认值，若使用自定义 `config-default.conf` 时留空，会导致 `locale-gen` 在 QEMU 下生成全部系统语言环境、构建耗时激增。
- **两阶段构建与显式缓存**：CI 先执行 Stage 1（`build_upstream.sh --build-opt rootfs`，对应上游 `BUILD_OPT=rootfs` + `ROOT_FS_CREATE_ONLY=yes`），只构建根文件系统并生成上游原生 `.tar.lz4` 缓存包（含 GNOME 桌面包与 Snap seed）；成功后修正缓存文件读取权限并**立即通过 `actions/cache/save@v4` 显式写入 GitHub Actions Cache**（不依赖 job 成功后的 post 步骤，后续任何步骤失败也不会丢失这份已生成的根文件系统缓存）。随后 Stage 2（`--build-opt image`）重新编译内核与 U-Boot（配合 `/var/tmp/opi5max-memperf-ccache` 的 ccache），并通过 `actions/cache/restore@v4` 命中的 `.tar.lz4` 直接解包根文件系统跳过整套 QEMU 桌面安装，完成本地 deb 安装、镜像组装、DDR 参数写入和只读校验。Stage 2 成功后显式保存 ccache（上限 3 GB）。
- **Runner 资源约束**：workflow 前置步骤会清理 runner 预装的 Android SDK、dotnet、GHC、CodeQL 等非构建必需组件以腾出磁盘；job 超时设为 360 分钟（GitHub 托管 runner 的 `timeout-minutes` 上限即为 360 分钟）。x86_64 runner 通过 QEMU 交叉构建 arm64 GNOME 桌面根文件系统，首次无 rootfs 缓存的完整构建通常在约 4.5 小时内；命中 rootfs 缓存后后续构建只需约 1.5–2.5 小时。

### 4.4 上游 `orangepi-build` 变动时自动触发（不使用 GitHub 定时器）

GitHub Actions 无法直接订阅外部独立仓库（`orangepi-xunlong/orangepi-build`）的 `push` 事件，因此在不使用 GitHub `schedule` 的前提下，外部检测通过 `repository_dispatch` 通知本仓库。

`scripts/check_upstream_dispatch.py` 的逻辑：
1. 执行 `git ls-remote` 查询上游 `next` 分支最新 commit，与 GitHub Actions 仓库变量 `ORANGEPI_BUILD_LAST_SHA` 中保存的上次 commit 对比（结果存仓库变量而不写回 git，避免提交循环触发）。
2. 上游未变化：直接退出，不触发任何 CI。
3. 上游已变化：通过 `gh api` 发送一次 `repository_dispatch`（`event_type=orangepi-build-updated`），成功后更新变量中的 commit。首次运行（变量不存在）只记录基线，不触发构建。

用法（需要本机已安装并登录 `gh`，具备仓库 `repo`/`workflow` 权限）：

```bash
# 只读检查：不写变量、不发 dispatch
python3 scripts/check_upstream_dispatch.py --dry-run

# 检查一次，仅在上游变化时发送 dispatch
python3 scripts/check_upstream_dispatch.py
```

如需持续自动跟踪上游，可将第二条命令放入本地电脑或服务器的定时任务（如 Linux cron 每 30–60 分钟运行一次，或 Windows 任务计划程序），也可通过 `--proxy <url>` 指定代理。每次检查只做一次轻量 `git ls-remote`，不占用 GitHub Actions 运行时长；只有上游确实更新时才会触发 CI。若已有 webhook 转发服务，也可直接调用 GitHub API `POST /repos/<owner>/<repo>/dispatches` 发送 `{"event_type": "orangepi-build-updated"}`。

---

## 5. 镜像校验与溯源

`scripts/verify_built_image.py` 以只读方式检查成品镜像：
- MBR 分区表有效，rootfs 分区偏移正确；
- 扇区 64（`0x8000`）`idbloader` 为合法 RKNS 容器，所有内嵌 SHA256 与头部哈希通过，且 LPDDR5 `lp5_freq` / `f1` / `f2` / `f3` 与预期档位（`config/ddr-2750.params`）一致；
- 扇区 16384（`0x800000`）U-Boot FIT 所有内嵌 SHA256 通过，且其中所有 `atf-*` 节点的加载地址与字节内容与官方 `rk3588_bl31_v1.56.elf` 的 `PT_LOAD` 段完全一致（确认打包的是官方 BL31 而非 mainline TF-A）；
- 在 Linux root 下以 `mount -o ro,noload,loop` 挂载 rootfs（`finally` 中卸载），检查 `/boot/config-*` 包含 3 个 DMC 配置项 `=y`、板级 DTB 含 `rockchip,rk3588-dmc`、`/lib/modules` 中存在内置或模块形式的 `rockchip_dmc`，并按 `--npu-driver official|mainline` 检查对应 NPU 配置、DTB compatible、模块文件（`rknpu.ko` 或 `rocket.ko`）及 `librknnrt.so`。

`provenance.json` 记录本次构建使用的 `orangepi-build` commit、内核源码跟踪模式与固定 commit、瑞芯微 `rkbin` commit、BL31 与 `ddrbin_tool.py` 的 SHA256、各补丁与配置文件哈希，以及 DDR 参数修改前后的值和校验结论。

---

## 6. 烧录与开机验证

1. 参考 Orange Pi 5 Max 官方用户手册使用 **RKDevTool** 烧录 eMMC：板子进入 Loader 或 MaskROM 模式，选择完整镜像整片升级烧录（DDR blob 与 BL31 位于镜像前 30 MB，必须整片写入，不能只替换 `/boot`）。
2. 开机后登录系统，确认 DMC 设备与频率状态（需 root 读取 debugfs）：

```bash
cat /sys/firmware/devicetree/base/model; echo
cat /sys/class/devfreq/dmc/governor                 # performance
cat /sys/class/devfreq/dmc/cur_freq                 # 2736000000
cat /sys/class/devfreq/dmc/available_frequencies    # 528000000 1068000000 1560000000 2736000000
grep scmi_clk_ddr /sys/kernel/debug/clk/clk_summary # 2736000000
dmesg | grep -iE "bl31|dmc|ddr" | head -n 30
```

`dmesg` 中的关键行示例：

```text
rk3588-dmc-freq dmc: Rockchip BL31 DDR SMC version 0x100
rk3588-dmc-freq dmc: DMC OPP 3: 2736000000 Hz (center 875000 uV, mem 750000 uV)
rk3588-dmc-freq dmc: RK3588 DMC devfreq ready: governor=performance cur_freq=2736000000 Hz
```

3. 查看或切换 DMC 调频策略：

```bash
# 查看频率切换统计
cat /sys/class/devfreq/dmc/trans_stat

# 切换为按需动态调频（空闲降至 528 MHz，负载自动升回 2736 MHz）
echo simple_ondemand > /sys/class/devfreq/dmc/governor

# 恢复锁定最高档
echo performance > /sys/class/devfreq/dmc/governor
```

---

## 7. 实测结果摘要

测试平台：Orange Pi 5 Max（16 GB LPDDR5，64-bit 总线），整片刷入 eMMC。`tinymembench` 对比双方为同一原生编译二进制（GCC 15.2 `-O2`），基线组为 DDR 2750 参数（实锁 2736 MHz）但未启用 DMC 驱动与配套电压（`center` 保持默认 850 mV），完整方案组为官方 BL31 v1.56 + DMC `performance`（2736 MHz，`center` 875 mV / `mem` 750 mV）：

| `tinymembench` 指标 | 基线（未启用 DMC） | 完整方案 | 提升 |
|---|---|---|---|
| `C copy backwards` | 9,526.3 MB/s | 12,422.2 MB/s | +30.4% |
| `standard memcpy` | 10,160.2 MB/s | 13,140.5 MB/s | +29.3% |
| `standard memset` | 23,328.9 MB/s | 29,948.9 MB/s | +28.4% |
| `C copy prefetched (64 bytes step)` | 10,171.7 MB/s | 13,670.5 MB/s | +34.4% |

`bw_stress` 同二进制对比（基线已换 BL31 v1.56 和 DDR 2750 参数、未加载 DMC 驱动，双向流量口径）：2×A76 `libc-memcpy` 双向总流量从 20.68 GB/s 提升至 **28.44 GB/s（+37.5%）**；60 秒写后读回校验压测完成轮数从 4,224 轮提升至 **5,433 轮（+28.7%）**，两组均为 **0 误码**。

相比官方原版镜像默认的 `lp5_freq=2400`（4800 MT/s，引脚理论峰值 38.40 GB/s），官方 2750 档（PLL 2736 MHz，5472 MT/s）的引脚理论峰值提升至 **43.78 GB/s（+14.0%）**。

`tinymembench` 的 `copy` 类指标为每秒拷贝的字节数（对应 DRAM 读+写双向流量约为其 2 倍），与单向纯读/纯写带宽口径不同。完整测试方法、口径换算、多核与汇编访存测试数据见 [`docs/BENCHMARK.md`](docs/BENCHMARK.md)。

---

## 8. 上游版本更新与更多文档

- 上游发布新版本后的复用、固定版本（`pin_upstream`）与补丁冲突处理：[`docs/REUSE_NEW_IMAGES.md`](docs/REUSE_NEW_IMAGES.md)。
- 技术架构与驱动协议细节：[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)。
- 第三方/官方资源的来源、固定 commit、URL、SHA256 与许可证：[`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) 和 `manifest.json`。维护者可用 `python3 scripts/fetch_upstreams.py --latest --with-kernel-tarball` 解析上游最新版本并更新 `manifest.json`。

## 9. 许可证

- 项目原创脚本、模板、CI 配置、测试工具与文档：**MITNC-1.0（MIT + NO CLAUDE，`LicenseRef-MITNC-1.0`）**，见 `LICENSE` 与 `LICENSES/LICENSE.MITNC-1.0`。
- `patches/kernel/` 与 `patches/npu-official/` 下的内核补丁派生自 Linux / 瑞芯微 BSP GPL-2.0 代码，按 GPL-2.0 要求保持 **GPL-2.0** 许可证（`LICENSES/LICENSE.GPL-2.0`）。
- `official` 模式安装到镜像内的官方运行时 `librknnrt.so` 遵循瑞芯微专有许可（`LICENSES/LICENSE.rknn-toolkit2`），运行时文件不提交到 git，构建时从上游拉取并将许可证原文安装到目标系统。
- 详细适用范围见 [`LICENSES/LICENSE-NOTES.md`](LICENSES/LICENSE-NOTES.md)。
