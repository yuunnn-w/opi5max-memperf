# opi5max-memperf

**Orange Pi 5 Max（RK3588）内存带宽释放补丁项目 —— 基于上游 `orangepi-build` 的原生补丁叠加仓库（附完整 CI）**

本项目直接从上游 **Orange Pi 官方构建系统 [`orangepi-xunlong/orangepi-build`](https://github.com/orangepi-xunlong/orangepi-build)（`next` 分支）** 构建最新系统镜像，通过上游原生的 **`userpatches/` 机制**叠加本项目的内核补丁、配置与 BL31 固件替换，并在构建完成后用**瑞芯微官方工具**写入官方最高 LPDDR5 参数档（`lp5_freq=2750`，PLL 实锁 **2736 MHz**）。

> **仓库里没有任何第三方源码压缩包、交叉编译工具链压缩包或固件二进制 blob。** 内核源码、U-Boot、构建框架由上游 `orangepi-build` 从各自上游拉取；BL31 与 DDR 参数工具由我们的脚本直接从**瑞芯微官方 `rockchip-linux/rkbin`** 拉取并校验 SHA256；瑞芯微官方内核源码参考从**瑞芯微官方 `rockchip-linux/kernel`（`develop-6.1`）**拉取用于协议交叉核对。

---

## 1. 解决什么问题？原理是什么？

Orange Pi 官方 `linux7.3.8`（上游 `next` 分支体系）镜像上内存带宽跑不满，原因不在 DDR 颗粒本身，而在三层软件/固件配置：

1. **固件缺瑞芯微私有 DDR SMC 接口**：上游 `next` 分支把 BL31 换成了 mainline TF-A `v2.13.0`（见上游 `rockchip64_common.inc`：`BRANCH == next` 时 `BL31_PATH` 指向 `rk3588_bl31_tfa_v2.13.0.elf`，而 `current` 分支仍用 `rk3588_bl31_v1.56.elf`）。mainline TF-A 的 RK3588 实现没有瑞芯微私有的 `SIP_DRAM_CONFIG` / `SIP_SHARE_MEM` DDR SMC 服务和 CM0 DDR 固件变频接口。
2. **内核缺 RK3588 DMC devfreq 驱动与 DTB 节点**：7.3 分支配置未启用 `CONFIG_ARM_ROCKCHIP_DMC_DEVFREQ`，板级 `rk3588-orangepi-5-max.dts` 也未挂载 DMC OPP 表，DDR 频率停留在启动默认状态，无法与电压配对联动。
3. **DDR 初始化 blob 参数档位保守**：上游 `next` 默认 DDR blob 参数为 `lp5_freq=2400`（`f1/f2/f3` 也非官方 2750 配套档位），而用户手上的 LPDDR5 颗粒（Micron `MT62F2G64D8CL-023` 系列，16GB）官方支持的最高档参数为 `lp5_freq=2750`（PLL 实锁 **2736 MHz**）及配套的 `f1=528 / f2=1068 / f3=1560` 和 `center 875 mV / log 750 mV` 电压组合。

**本项目的修补组合（全部用官方参数，不超官方规格）：**

| 组件 | 做法 | 是否改上游 tracked 文件 |
|---|---|---|
| **BL31 固件** | 从 `rockchip-linux/rkbin` 拉取官方 `rk3588_bl31_v1.56.elf`（SHA256 `2864c2fc...`），通过 `userpatches/lib.config` 改写 `BL31_PATH` 和 `UBOOT_TARGET_MAP` 的 `BL31=` 参数，交给上游 U-Boot `make BL31=...` 原生打包进 `u-boot.itb` | 否（`userpatches` 原生机制） |
| **内核驱动** | 两个内核补丁放 `patches/kernel/`：① `0001` 给 5 Max 板级 DTS 添加 `&dfi` 与 `dmc` 节点及 4 档 OPP（528/1068/1560/2750 MHz，官方推荐电压三元组）；② `0002` 添加适配 7.3 内核 API 的 `rockchip_dmc.c` 驱动（含 BL31 DDR SMC 通信、CM0 变频握手、`-EPROBE_DEFER` 依赖延后探测修复）。放入 `userpatches/kernel/rockchip-rk3588-next/`，由上游 `advanced_patch` 原生应用 | 否（`userpatches` 原生机制） |
| **内核配置** | 读取上游 `external/config/kernel/linux-rockchip-rk3588-next.config` 全文，仅合并 `config/kernel.fragment` 的 **4 个键**（`CONFIG_ARM_ROCKCHIP_DMC_DEVFREQ=y`、`CONFIG_DEVFREQ_GOV_PERFORMANCE=y`、`CONFIG_DEVFREQ_GOV_SIMPLE_ONDEMAND=y`、`CONFIG_INTERCONNECT=y`），其余全部跟随上游更新，写成 `userpatches/linux-rockchip-rk3588-next.config` | 否（上游内核合并机制） |
| **LPDDR5 DDR 参数** | 上游构建出完整 `.img` 后，调用瑞芯微官方 `ddrbin_tool.py` 修改 `idbloader`（扇区 64，`0x8000`）内 DDR blob 的 `lp5_freq=2750`、`lp5_f1_freq_mhz=528`、`lp5_f2_freq_mhz=1068`、`lp5_f3_freq_mhz=1560` 四项参数，然后重算 RKNS 各段 SHA256 与头部签名哈希并写回 | 不动 U-Boot/DDR 源码，纯后处理（`scripts/ddr_rkns.py`） |
| **NPU 频率** | **不包含在补丁项目里**。原镜像内核本来就带 NPU devfreq 驱动（`rocket`，设备 `/sys/class/devfreq/fdab0000.npu`），官方最高档 **1.0 GHz / 850 mV** 开机后一行命令即可锁定（见第 7 节） | 不加 NPU 逻辑 |

驱动选的是 `performance` governor（DTS 默认 `governor = "performance"`），保证上电即最高 DDR 频率；用户也可在系统中切 `simple_ondemand`（真机已验证：空闲约 6 秒降到 **528 MHz**，内存负载 1 秒内拉回 **2736 MHz**）。

---

## 2. 仓库目录结构

```text
opi5max-memperf/
├── .github/workflows/
│   ├── check-patches.yml         # 快速 CI：拉上游最新源码、协议核对、打补丁、编译驱动与 DTB 冒烟
│   └── build-image.yml           # 完整镜像 CI：手动/每日定时从上游构建最新镜像，上传 Artifact / Release
├── patches/
│   ├── kernel/                   # 内核补丁（0001 DTS DMC OPP、0002 rockchip_dmc 驱动）+ series
│   └── orangepi-build/           # 说明文档（默认零修改上游 tracked 文件，无需源码补丁）
├── overlay/
│   ├── lib.config.template       # 生成 userpatches/lib.config 的模板（替换 BL31、可选固定内核 commit）
│   └── config-default.conf.template # 非交互默认构建参数模板（CLI KEY=VALUE 仍可覆盖）
├── config/
│   ├── kernel.fragment           # 4 个内核配置键覆盖片段
│   └── ddr-2750.params           # 官方 DDR 2750 档四项 LPDDR5 参数
├── scripts/
│   ├── fetch_upstreams.py        # 从瑞芯微/Orange Pi 官方上游拉取资源到 .cache/upstream/（--latest 更新 manifest）
│   ├── verify_resources.py       # 按 manifest.json 校验缓存 SHA256 / 大小 / commit
│   ├── check_protocol_against_rockchip.py # 与瑞芯微官方 develop-6.1 源码核对 SMC 常量与结构体布局
│   ├── apply_overlay.py          # 把补丁/配置/lib.config 安装到 orangepi-build 的 userpatches（带 bash 自测）
│   ├── ddr_rkns.py               # RKNS idbloader 解析、DDR blob 提取与 RKNS SHA256 重算（含官方工具调用）
│   ├── patch_ddr_image.py        # 对构建出的 .img 后处理写入 DDR 参数并生成 .sha256
│   ├── fit_rk.py                 # 纯 Python FIT / DTB / ELF 解析（校验用，不依赖外部 mkimage）
│   ├── verify_built_image.py     # 只读校验成品镜像（RKNS、DDR、FIT 哈希、BL31 段、rootfs config/DTB/模块）
│   ├── prepare_release_assets.py # CI 中压缩镜像并按 GitHub 2 GiB 限制自动分卷、生成校验单与 Release Notes
│   ├── build_upstream.sh         # Linux/root 规范构建入口（本地 Linux 与 GitHub Actions 共用）
│   └── build.py                  # 跨平台入口（Windows 自动走 WSL 原生 ext4 + ASCII 路径暂存构建）
├── bench/                        # 我们自己的跑分/校验压测源码（bw_stress.c、bw_clean.c、run_bench.sh）
├── examples/                     # 示例配置（仅 .example 占位符，绝不提交真实 WiFi 密码）
├── docs/                         # 深度文档（架构推理、跑分口径、逼近极限分析、复用与上游同步）
├── LICENSES/                     # 项目与各上游许可证文本
├── manifest.json                 # 上游仓库、固定 commit、资源 URL/SHA256 的唯一权威清单
└── THIRD_PARTY_NOTICES.md        # 所有第三方/官方资源来历与许可证说明
```

---

## 3. CI 使用说明（GitHub Actions）

### 3.1 `check-patches`（快速检查，通常 5–15 分钟）

触发方式（**已按用户要求去掉所有 `schedule` 定时触发和 `pull_request` 触发**）：
- 本仓库 **`main` 主分支有 `push`** 时触发；
- 收到 **`repository_dispatch`** 事件（`event_type = orangepi-build-updated`，即“上游 `orangepi-build` 有变动”通知）时触发；
- 保留手动 **`workflow_dispatch`** 入口备用（只在你手动点击时运行，不占自动资源）。

每一步做什么：
1. 安装 `patchutils`（`lsdiff`）、`gcc-aarch64-linux-gnu`、`device-tree-compiler` 等；
2. 从瑞芯微官方仓库拉 BL31/`ddrbin_tool.py`/`LICENSE` 与 `develop-6.1` 参考源码，并拉 Orange Pi `linux-orangepi` 内核 tarball；
3. 运行 `verify_resources.py`（SHA256 严格校验）和 `check_protocol_against_rockchip.py`（对比 11 个 SMC 常量与 80 字节 `share_params` 结构体布局）；
4. 拉上游 `orangepi-build` 到 `ob-src`，运行 `apply_overlay.py`，断言 `git diff --name-only` 为空（零 tracked 修改）；
5. 用上游 `compilation.sh` 原样的 `lsdiff` 清理 + `patch --batch -p1 -N` 流程打内核补丁（严格判错，等价于 `EXIT_PATCHING_ERROR=yes`）；
6. 拷入合并后的 `.config` 跑 `make olddefconfig` 并断言 4 个配置键保持 `=y`，交叉编译 `drivers/devfreq/rockchip_dmc.o` 与 `rockchip/rk3588-orangepi-5-max.dtb`，用 `dtc` 验证 DTB 含 `rockchip,rk3588-dmc`。

### 3.2 `build-image`（完整最新镜像构建，默认产出 Ubuntu 桌面版压缩镜像并自动维护 Release）

**默认策略（按用户要求配置）**：
- 默认构建变体是 **Ubuntu 桌面版（`desktop`）**，默认 DDR 档位为官方最高档 **`2750`**（PLL 实锁 2736 MHz）。
- **每次构建成功后自动新建并发布一份 Release**，附件只包含**压缩后的镜像**（`xz -T0 -2` 压缩的 `.img.xz`；若超过 GitHub Release 单资产 **2 GiB** 硬上限，自动切成 **1.9 GB** 大小的 `*.part-0001` 等分卷，**每个分卷都小于 2 GiB 可直接下载**）以及校验与溯源文本文件（`SHA256SUMS.txt`、`raw_image_sha256.txt`、`provenance.json`、含重组/解压/烧录步骤的 `RELEASE_NOTES.md`）。**Release 里绝不放未压缩的 9 GB `.img`**。发布流程采用“先建草稿 → 传完所有压缩附件 → 转为正式发布并设为 `--latest`”，下载者不会碰到只传了一半的 Release。
- **自动清理只保留最近两份已发布 Release**：发布成功后立即运行 `scripts/prune_releases.py`，按创建时间只保留最新 **2** 份已发布的 `memperf-` 前缀 Release，删除更老 Release 及其大附件以节约 GitHub 存储空间（只删 Release 资产，不删除 git tag/commit 引用；**不会动草稿 Release 或任何非 `memperf-` 前缀的手动 Release**，且本次刚发布的 tag 强制保护必留）。

触发方式（**已去掉每日定时 `schedule`**）：
- **本仓库 `main` 主分支 `push`**：主分支有推送时触发（新推送会取消正在跑的旧构建，见下方并发省资源规则）。
- **`repository_dispatch`（上游 `orangepi-build` 变动通知）**：收到 `event_type=orangepi-build-updated` 时触发。
- **手动 `workflow_dispatch`**：Actions → `build-image` → `Run workflow`（备用入口），可选参数：
  - `image_variant`：`desktop`（**默认**）/ `server` / `minimal`
  - `release`：`resolute`（默认）或 `trixie`
  - `ddr`：`2750`（默认官方最高档）或 `stock`
  - `pin_upstream`：`false`（默认跟踪上游最新分支）；`true` 锁定 `manifest.json` 固定 commit
  - `publish_release`：`true`（默认）；手动设为 `false` 则只构建不发 Release（`push` 和 `repository_dispatch` 自动触发在构建成功后默认都会发 Release）

**并发省资源规则**：`build-image` 设置了 `concurrency: group: build-image, cancel-in-progress: true`——**同一时刻最多只有一份镜像构建在运行，绝不排队堆积多份几小时的过期构建**。如果上一次构建还没跑完就又来了新的 `main` 推送或上游变动通知，会自动取消正在跑的旧构建、立即开始最新触发的构建。

**上游 `orangepi-build` 变动如何在不设 GitHub 定时的前提下触发？**
GitHub Actions 平台**不能原生直接监听另一个独立仓库（`orangepi-xunlong/orangepi-build`）的 push 事件**；而且在 GitHub 端完全不用 `schedule` 定时器时，必须由外部发一个通知事件给本仓库。因此本项目采用官方标准的 **`repository_dispatch`** 机制，并提供脚本 `scripts/check_upstream_dispatch.py` 来发通知：
1. 脚本执行一次 `git ls-remote` 查询上游 `next` 分支最新 commit（几百毫秒完成，自动兼容系统代理），与存在 GitHub Actions 仓库变量 `ORANGEPI_BUILD_LAST_SHA` 中的上次 commit 对比（存变量而不是提交回 git，避免“提交状态又触发 push”的死循环）。
2. **上游没变**：直接退出，**0 次 GitHub CI 触发、0 资源消耗**。
3. **上游变了**：发一次 `repository_dispatch`（`event_type=orangepi-build-updated`）给本仓库，触发上面的 `build-image`（和 `check-patches`）开始构建，成功后再更新变量里的基线 commit。
4. **首次运行**（变量不存在）：只把当前上游 commit 记为基线，**不会误触发构建**。

用法：
```bash
# 只读检查（不写远端变量、不触发任何构建），用于先测试：
python3 scripts/check_upstream_dispatch.py --dry-run

# 手动查一次上游变了没（变了才触发 CI）：
python3 scripts/check_upstream_dispatch.py

# 想自动盯着上游变动、又完全不占用 GitHub Actions 定时 runner 资源：
# 把上面第二条命令加到你“自己电脑或服务器”的定时任务里（例如 Windows 任务计划程序或 Linux cron 每 30–60 分钟跑一次）。
# 每次运行只是做一次 git ls-remote 查询（不占任何 GitHub runner），只有上游真的更新时才唤醒 GitHub CI。
```
Windows 任务计划程序动作示例：`程序 = python`，`参数 = "D:\...\opi5max-memperf\scripts\check_upstream_dispatch.py"`（注意本机 `git`/`gh` 需要已登录；脚本会自动使用系统代理，也可用 `--proxy` 指定）。
如果自己有公网 webhook 转发服务（如 Hookdeck / 自建网关订阅上游 GitHub webhook），也可以直接向 `POST https://api.github.com/repos/<owner>/<repo>/dispatches` 发送 `{"event_type": "orangepi-build-updated"}` 来触发，无需跑轮询脚本。

**产物与存储占用控制：**
- **GitHub Release（唯一的镜像下载入口，最多 2 份压缩镜像）**：`*.img.xz`（或 `*.part-0001` 等分卷）+ 校验/溯源文件。下载多个分卷时在 Linux 下执行 `LC_ALL=C cat 文件名.img.xz.part-* > 镜像.img.xz && xz -d 镜像.img.xz`，再按 `raw_image_sha256.txt` 校验原始镜像 SHA256（Release Notes 里也附了现成命令）。
- **Actions Artifacts（只放几 KB–几 MB 的轻量报告，不再传 9 GB 原始 `.img`）**：`provenance.json`、`verify_report.json`、`ddr_patch_report.json`、`protocol_check.json`、`.img.sha256`（保留 7 天）。这样 GitHub 存储里不会同时堆积多份未压缩大镜像。

**GitHub 托管 runner 的现实限制（已做针对性处理）：**
- **磁盘**：GitHub `ubuntu-24.04` runner 默认只剩约 19 GB 空闲，完整 `orangepi-build` 桌面版构建需要约 40–60 GB。workflow 第一步清理预装的 Android SDK、dotnet、GHC、CodeQL 缓存等非构建必需软件腾出空间。
- **时长**：单 job 超时上限设为 GitHub 最大值 `360` 分钟（6 小时）。在 4 核 runner 上从头编译 7.3 内核 + U-Boot + debootstrap + 安装 GNOME 桌面组，通常需要 1.5–3 小时（桌面版比 `server` 多一些软件包安装时间）。若想要更快的测试构建可手动选 `server`/`minimal`（手动选 `server` 且开启 `publish_release` 时其压缩镜像也会同样纳入“只保留最新两份”管理）。

---

## 4. 本地构建方法

### 4.1 Windows + WSL2（推荐本机用户使用）

前置条件：
- 已安装 WSL2 及 Ubuntu 发行版（默认发行版名 `Ubuntu`），磁盘建议预留 60 GB 以上。
- `build.py` 会自动处理以下细节，用户**不需要手动处理中文路径问题**：
  - 把仓库里 `scripts/`、`patches/`、`overlay/`、`config/`、`manifest.json` 等纯文本文件复制到纯 ASCII 暂存目录（默认 `D:\opi5memperf_stage`），并将本地 `.cache/upstream` 通过硬链接带入缓存；
  - 通过 Windows 原生 Python 调 `wsl.exe -d <发行版> -u root -- bash ...`（无 MSYS `/` 参数转换问题）；
  - 把构建 repo 拷进 **WSL 原生 ext4**（默认 `/root/opi5memperf-src`）和 WSL 原生 ext4 工作目录（默认 `/root/opi5memperf-work`）中编译——避免在 `/mnt/d/...`（DrvFS）上跑 `chroot`/`mknod`/内核编译导致的极慢和权限/设备节点失败；
  - 最终镜像通过 `/mnt/...` 直接写到 Windows 输出目录（默认 `D:\opi5memperf_stage\dist`），省去最后额外搬 9 GB 文件的拷贝。

运行命令（PowerShell / CMD / Python 均可）：

```powershell
# 默认：跟踪最新上游 next + orange-pi-7.3，官方 DDR 2750 档，resolute desktop（Ubuntu 桌面版）镜像
C:/ProgramData/anaconda3/python scripts/build.py

# 指定代理（例如本机代理 127.0.0.1:7890）构建桌面版
C:/ProgramData/anaconda3/python scripts/build.py --proxy http://127.0.0.1:7890 --image-variant desktop

# 锁定 manifest.json 中固定 commit（复现基线）
C:/ProgramData/anaconda3/python scripts/build.py --pin-upstream yes --clean yes
```

常用参数：`--release resolute|trixie`、`--image-variant server|minimal|desktop`、`--ddr 2750|stock`、`--pin-upstream yes|no`、`--proxy <url>`、`--wsl-distro <名字>`、`--stage-dir <纯ASCII路径>`、`--output-dir <Windows输出目录>`。

### 4.2 纯 Linux（原生或已进入 WSL shell 内）

```bash
sudo bash scripts/build_upstream.sh --release resolute --image-variant desktop --ddr 2750
# 如需代理可加 --proxy http://127.0.0.1:7890；构建目录必须在 Linux 原生文件系统且不含空格：
sudo bash scripts/build_upstream.sh --work-dir /var/tmp/opi5max-memperf-work --dist-dir "$PWD/dist"
```

### 4.3 只想手动给一份已有的 `orangepi-build` 安装补丁

```bash
python3 scripts/fetch_upstreams.py            # 拉取 BL31 等到 .cache/upstream/
python3 scripts/apply_overlay.py --orangepi-build-dir /path/to/orangepi-build
cd /path/to/orangepi-build
sudo ./build.sh                                # userpatches/config-default.conf 已写好非交互默认参数
python3 /path/to/本仓库/scripts/patch_ddr_image.py /path/to/output/images/xxx.img
python3 /path/to/本仓库/scripts/verify_built_image.py /path/to/output/images/xxx.img
```

---

## 5. 镜像校验与溯源

`verify_built_image.py` 是**纯只读**校验（root 下挂载 rootfs 使用 `mount -o ro,noload,loop`，`finally` 保证卸载，绝不写镜像、不 replay 日志），检查：
- MBR 分区表有效，rootfs 偏移正确；
- `0x8000` 处 `idbloader` 是合法 **RKNS** 容器，**所有内嵌 SHA256 和头部签名哈希全部通过**，且 DDR `lp5_freq` / `f1` / `f2` / `f3` 与 `config/ddr-2750.params` 完全一致；
- 扇区 `16384` 处 U-Boot **FIT 所有镜像的 sha256 哈希通过**，且 FIT 中 `atf-*` 节点的**加载地址和字节内容**与瑞芯微官方 `rk3588_bl31_v1.56.elf` 的 ELF `PT_LOAD` 段**逐一完全相同**（证明打进镜像的确实是官方 BL31 v1.56，而不是 mainline TF-A）；
- 在 root Linux 下额外挂载 rootfs 检查：`/boot/config-*` 含全部 4 个 `=y` 配置、板级 DTB 含 `rockchip,rk3588-dmc`、`/lib/modules` 中存在 `rockchip_dmc`（内置或模块），并报告 WiFi 驱动模块线索。

`provenance.json` 把上游 `orangepi-build` commit、内核源码 commit/分支模式、瑞芯微 `rkbin` commit、BL31 与 `ddrbin_tool.py` 的 SHA256、每个内核补丁文件的 SHA256 以及 DDR 参数前后值全部落盘，任何一份产出的镜像都能精确追溯“它是拿什么上游代码和补丁构建出来的”。

---

## 6. 刷机与开机后验证

1. 按 Orange Pi 5 Max 官方用户手册用 **RKDevTool** 烧录 eMMC：板子按住 `BOOT` 键上电（或短接 MaskROM 点）进入 Loader/MaskROM 模式，在 RKDevTool 中选择**完整镜像烧录（Upgrade / 升级固件）**，不要只勾某个单独分区（BL31 和 DDR blob 在前 30 MB，必须整片写入）。
2. 首次开机登录（官方默认 `root` / `orangepi` 或用户手册给定账号），先核对没有登错局域网其它板子：`cat /sys/firmware/devicetree/base/model` 应为 `Orange Pi 5 Max`（或 Xunlong 对应型号字符串）。
3. 联网配 WiFi（在板子上执行，密码只存在板子的 `/etc/NetworkManager` 或 netplan 里，不会进本仓库）：
   ```bash
   nmcli device wifi connect '<你的WiFi名称>' password '<你的WiFi密码>' ifname wlan0
   ```
4. 检查 DMC 与 DDR 频率（需要 root）：
   ```bash
   uname -a
   ls /sys/class/devfreq/                          # 应能看到 dmc 和 fdab0000.npu
   cat /sys/class/devfreq/dmc/governor             # 默认 performance
   cat /sys/class/devfreq/dmc/cur_freq              # 2736000000
   cat /sys/class/devfreq/dmc/available_frequencies
   grep scmi_clk_ddr /sys/kernel/debug/clk/clk_summary   # 2736000000（performance 档下）
   dmesg | grep -iE "bl31|dmc|ddr" | head -n 30      # 应有 Rockchip BL31 DDR SMC version 与 rockchip_dmc probe 成功日志
   ```

---

## 7. NPU 频率调节（为什么项目里不加 NPU 逻辑）

用户的要求是：**如果原镜像本来就能调 NPU 频率，就不必做进镜像补丁项目里，因为它属于开机后随时能调的东西。** 实测结论正是如此：

- 原镜像（包括未打补丁的官方 7.3.8 内核）已经内置了瑞芯微 NPU 驱动（`rocket`）和完整的 NPU devfreq 框架（`/sys/class/devfreq/fdab0000.npu`），不需要重编内核、不需要改 DTB 补丁。
- NPU 官方最高 OPP 为 **`1000000000` Hz（1.0 GHz），电压 `850000` µV（850 mV）**，已在原镜像 DTB 的 `opp-table` 中定义好。
- 开机后临时锁最高频率（立即生效）：
  ```bash
  echo performance | sudo tee /sys/class/devfreq/fdab0000.npu/governor
  ```
  验证：`cat /sys/class/devfreq/fdab0000.npu/cur_freq` 输出 `1000000000`，`cat /sys/kernel/debug/regulator/vdd_npu_s0/voltage`（或 regulator_summary）为 `850000`。
- 如果希望**每次开机自动锁定 1 GHz**（可选，仅在板子上配置一次）：
  ```bash
  sudo tee /etc/systemd/system/npu-max-freq.service >/dev/null <<'EOF'
  [Unit]
  Description=Lock RK3588 NPU devfreq to performance (1.0 GHz max OPP)
  After=multi-user.target

  [Service]
  Type=oneshot
  ExecStart=/bin/sh -c 'echo performance > /sys/class/devfreq/fdab0000.npu/governor'
  RemainAfterExit=yes

  [Install]
  WantedBy=multi-user.target
  EOF
  sudo systemctl daemon-reload
  sudo systemctl enable --now npu-max-freq.service
  ```
- 想恢复系统自动按需调频：`echo simple_ondemand | sudo tee /sys/class/devfreq/fdab0000.npu/governor`（或关闭上面那个 service）。
- 同样地，CPU governor 与 DMC governor 在系统中随时可用 sysfs 调整（本项目只是把 DDR DMC 默认设为官方最高档 `performance` 并配好 4 档可用频率表）。日常使用若要整机省电，可将 DMC 切为 `simple_ondemand`——已实测能真实在 528 MHz 和 2736 MHz 之间动态切换。

---

## 8. 实测效果与“能否更逼近理论极限”

### 8.1 已在真机上验证的完整方案效果（与构建出的镜像配置相同）

- DDR 实际 PLL 锁点：**2736 MHz**（`scmi_clk_ddr = 2736000000`），4 通道 64-bit LPDDR5，`center` 875 mV / `log` 750 mV。
- `tinymembench`（原生 GCC 同编译参数对比）：
  - `C copy backwards`：`9,526.3 → 12,422.2 MB/s`（**+30.4%**）
  - `standard memcpy`：`10,160.2 → 13,140.5 MB/s`（**+29.3%**）
  - `standard memset`：`23,328.9 → 29,948.9 MB/s`（**+28.4%**）
- 60 秒非临时写+逐字读回校验压测：**5,433 轮 / 0 误码**，全程稳定不卡死（同二进制压测有效吞吐 **+28.7%**）。
- DMC 硬件变频实测：`simple_ondemand` 空闲降到 **528 MHz**，负载自动拉回 **2736 MHz**，`trans_stat` 跳变计数精确，再切回 `performance` 稳定锁 2736 MHz。
- 比 SkatterBencher 6.1 BSP 2736 MHz 点的 `C copy backwards`（~15.7 GB/s）我们当前为 12.42 GB/s，说明**在固件/内存控制器调度层仍有可探余量**——但单线程拷贝本身受 A76 MSHR 限制，不可能到 43.78 GB/s。

### 8.2 想尽可能逼近理论极限（43.78 GB/s），有办法吗？

经过硬件性能计数器（内核自带 `rockchip_ddr` PMU，直接读取 DRAM 读/写精确字节数）交叉验证后的结论：在官方 DDR 2750 档（实锁 2736 MHz）和官方电压下，**DRAM 引脚上的持续纯读上限约 26 GB/s、纯写约 27.6 GB/s、混合拷贝双向总流量约 27.9 GB/s（对应拷贝速率 ~14.1 GB/s）**。这是内存控制器/DSU 通路的物理吞吐上限（约为 43.78 GB/s 引脚理论线的 ~60–64%），换指令流、软件预取或“攒批”都推不破，也不存在额外的 SLC 缓存驱动可补（RK3588 只有 DSU 3 MB L3）。

**但这轮实测找到了三个安全且收益很大的实际提升点（零硬件超频风险）：**
1. **CPU governor 对“突发内存负载”影响巨大（默认 `ondemand` 会拖慢 45%–60%）**：持续满载跑分下 `ondemand` 与 `performance` 完全一样（都升到 2.4 GHz，`C copy backwards` 都是 ~12.43 GB/s）；但对于**停顿后突发的内存访问**，默认 `ondemand` 下 4 个大核读带宽只有 **~16 GB/s**，设为 `performance` 后达到 **25.3 GB/s（+60%）**，单核突发从 13.2 提升到 **~19 GB/s（+45%）**。本板分三个 cpufreq policy（`policy0` CPU0–3、`policy4` CPU4–5、`policy6` CPU6–7）：**只把 `policy0` 设为 `performance`（大核保持 `ondemand`）就能拿到 4 核突发 24.7 GB/s**（指向 DSU 一致性互联电源状态耦合小核簇固件调频域）。`schedutil` 对内存突发基本无效。跑延迟敏感任务时临时设置、跑完恢复 `ondemand` 即可，零风险：
   ```bash
   for p in /sys/devices/system/cpu/cpufreq/policy*/scaling_governor; do echo performance | sudo tee "$p" >/dev/null; done
   ```
   仓库也附带了一个开箱即用的板端包装脚本 `bench/run_with_perf.sh`（运行命令时临时切 `performance`，命令退出或中断自动恢复原 governor，无需手动记恢复命令）：
   ```bash
   sudo bash bench/run_with_perf.sh --cpus 4-7 -- <你的内存敏感程序> [参数...]
   ```
2. **缓存分块（Tiling）能把有效带宽推到 40+ GB/s/核（比 DRAM 高得多）**：本板每个 A76 有 **512 KB 私有 L2**（共享 L3 为 3 MB）。实测工作集为 384 KB（装进私有 L2）时普通 `ldp` 读到 **42.11 GB/s**（而非临时 `ldnp` 只有 25.71 GB/s——**L2 能装下的数据不要用 `ldnp`**）；64 KB 在 L1 内更是 **>111 GB/s**。把算法分块到每核 **≤384 KB** 并用普通 `ldp`/`memcpy`，4 个 A76 并行处理各自 L2 数据的聚合有效带宽远超 DRAM 物理上限。
3. **纯 DRAM 流式读取加软件预取 `prfm`**：单核 `prfm pldl1keep`（提前 512–1024B）把硬件实测 DRAM 读流量从 **15.43 提升到 17.82 GB/s（+15.5%）**；纯读/拷贝只用 **2–4 个绑核在 CPU 4–7 的线程**即可吃满 DRAM 通路（2 线程 `libc memcpy` 就有 14.10 GB/s 拷贝速率，glibc 已内置非临时存储优化，与手搓 NT 汇编只差 0.4%）。NPU 满血按原镜像 devfreq 切 `performance`（1 GHz）即可。

**为什么不再推荐盲试 MSCH/NoC QoS/DSU 时钟写入（源码核查后修正早期假设）**：瑞芯微官方 BSP 里 `SET_MSCH_RL` 只挂在 rk3399/rk3528 上给显示 VOP 防欠载用，并非 RK3588 CPU 带宽参数；7.3 中 `qos@` 节点是 `syscon` 且无驱动绑定，`CONFIG_INTERCONNECT` 的 summary 表为空；而 `sclk_dsu` 下挂着 `tsclk_dsu`/`cntclk_dsu` 定时器时钟，盲改会引起总线死锁或系统时间漂移。为遵守安全前提，本镜像与实验均**不做这类底层寄存器盲写**。

完整数据表、Little's Law 单核 MSHR 解释和风险评估详见 **[`docs/PUSHING_LIMITS.md`](docs/PUSHING_LIMITS.md)**。

---

## 9. 验证边界（诚实说明哪些测过、哪些还没跑完）

本项目是研发验证后的工程化重构。为了不误导使用者，明确列出验证状态：

**已经在本地真实执行并通过：**
- `fetch_upstreams.py` 从瑞芯微官方 `rkbin` 与 `rockchip-linux/kernel` `develop-6.1` 拉取文件并核对 SHA256（同时支持 Windows NTFS 与 Linux，不在 Windows checkout `aux.c`）；`verify_resources.py` 全过。
- `check_protocol_against_rockchip.py` 用瑞芯微官方 `develop-6.1` 源码核对：11 个 SMC/子命令/枚举常量、`MAX_FREQ_COUNT` 及 `share_params` 15 个声明项（80 字节）全部逐项一致。
- `apply_overlay.py` 在干净克隆的上游 `orangepi-build`（`next`，`ac0392d9...`）上运行：零 tracked 文件修改，`userpatches` 被上游 `.gitignore` 忽略；内置 bash 自测与真实上游 `prepare_boot_configuration` 生成 `UBOOT_TARGET_MAP` 后的替换测试均通过（正确把 mainline TF-A 换成官方 BL31 且完整保留 `spl/... rkspi_loader.img` 后缀）。
- 在干净解包的上游 `orange-pi-7.3` 内核源码上：直接调用**上游 `advanced_patch()` 函数本体**（按上游 `lsdiff` + `patch -p1 -N` 命令）两个补丁一次成功；与手工循环打补丁结果逐字节一致；合并后的 `.config` 经 `make olddefconfig` 后 4 个配置项全部保持 `=y`；`rockchip_dmc.o` 与 `rk3588-orangepi-5-max.dtb` 用 Arm GCC 11.2 交叉编译通过，DTB 中验证含 DMC compatible 和全部 4 个 OPP 频率值；再用与 `check-patches.yml` 相同的 Ubuntu 24.04 `gcc-aarch64-linux-gnu`（**GCC 13.3.0**）编译 `rockchip_dmc.o` 同样通过且**零编译告警**。
- DDR 参数后处理与镜像校验：`patch_ddr_image.py` 在样本镜像上实测 `2400 ↔ 2750` 往返改写成功、参数回读一致、RKNS 哈希重算正确；`verify_built_image.py` 对本项目已在真机运行的 9 GB 完整镜像纯 Python 部分全过，并在合成磁盘镜像上完整跑通了 rootfs loop 挂载/自动卸载校验，且 3 个负例测试（篡改 BL31 `PT_LOAD` 加载段字节、传入错误 `--ddr-expected`、篡改 FIT 内嵌 SHA256）均被正确非零退出拦截。
- Release 打包分卷：`prepare_release_assets.py` 单文件 `.xz` 与强制拆成 **308 个分卷**两种场景均测试通过，模拟用户只拿 Release 下载目录里的文件，用 `RELEASE_NOTES.md` 中给出的原样命令完成 `sha256sum -c SHA256SUMS.txt` → `LC_ALL=C cat ...part-*` 重组 → `xz -d` → `sha256sum -c raw_image_sha256.txt`，解压后与原始镜像逐字节一致。
- 自测过程中抓出并修掉的实际 bug 包括：`UBOOT_TARGET_MAP` 替换里的贪婪 glob 吞后缀、`set -o pipefail` 下无新增文件补丁的 `lsdiff|grep` 空结果误退出、`--ddr-expected` 未参与比较、分卷两位补零在超过 99 卷时字典序乱序。这些修复现在都有自测或负例用例覆盖。
- 两个 GitHub Actions workflow 的 YAML 结构解析、所有 `run:` bash 片段 `bash -n`、内嵌 Python 编译检查全部通过；`build.py` 的 Windows → WSL 启动脚本生成与 `bash -n` 验证通过。

**GitHub Actions 实际运行状态：**
- **`check-patches.yml` 已在 GitHub 托管 `ubuntu-24.04` runner 上真实跑通（首次运行即 `success`）**：从上游拉取最新 `orangepi-build`（`ac0392d9`）与最新 `linux-orangepi` `orange-pi-7.3` 源码（commit `1859415f`，7.3.8），完成瑞芯微官方源码协议核对、零 tracked 修改 `apply_overlay`、上游 `lsdiff`/`patch` 管道打补丁、`olddefconfig` 四键断言、`rockchip_dmc.o` 与 `rk3588-orangepi-5-max.dtb` 交叉编译及 `dtc` 检查，全部通过。
- **`build-image.yml`（完整整机镜像长时全量编译流水线）**：`build_upstream.sh` 串起的各个核心步骤（同一套内核补丁、同一份官方 BL31 ELF、同一个 `ddr_rkns.py` DDR 2750 后处理逻辑）此前已在手工构建并真机刷写的镜像中全部验证过；完整 `./build.sh` 在 GitHub 免费 runner 上耗时长（也受 runner 磁盘与 6 小时上限约束），可在仓库 Actions 页面查看每次完整构建运行的状态与最终产物。

---

## 10. 第三方资源、许可证与更多文档

- 所有第三方与官方资源的精确出处、固定 commit、原始下载 URL、SHA256、许可证条款（尤其是瑞芯微 `rkbin` 专有许可合规使用说明）见 **[`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)** 与 **[`manifest.json`](manifest.json)**。
- 更多深度文档：
  - [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)：从原厂带宽瓶颈到最终方案的完整推理链、二进制与源码证据、踩坑记录。
  - [`docs/BENCHMARK.md`](docs/BENCHMARK.md)：测试口径换算、`bw_stress` / `tinymembench` 用法与 A/B 对照记录表。
  - [`docs/PUSHING_LIMITS.md`](docs/PUSHING_LIMITS.md)：逼近内存带宽理论极限的完整实测数据、物理原因与进阶方向风险评估。
  - [`docs/REUSE_NEW_IMAGES.md`](docs/REUSE_NEW_IMAGES.md)：上游新镜像/新内核版本发布后的复用指南、补丁冲突处理方法、`--latest` 同步上游方法。
- 许可证：项目原创脚本、模板、跑分工具与文档采用 **MITNC-1.0（MIT + NO CLAUDE，`LicenseRef-MITNC-1.0`）**；源自内核/BSP 的**内核补丁（`patches/kernel/`）因 GPL-2.0 衍生约束保持 GPL-2.0**（GPL-2.0 衍生代码不能改用 MITNC 重新授权）。详细边界见 [`LICENSE`](LICENSE) 与 [`LICENSES/LICENSE-NOTES.md`](LICENSES/LICENSE-NOTES.md)。
