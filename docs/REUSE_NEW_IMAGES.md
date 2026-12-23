# 新镜像 / 新内核版本复用与上游同步指南

本项目是**上游 `orangepi-build` 的补丁叠加项目**，不是“拆开旧 `.img` 替换几个文件再打包”的脚本。
因此当 Orange Pi 发布新版系统镜像、或者上游更新内核源码时，我们的复用方式是：

> **直接拿上游最新的 `orangepi-build`（及其自动拉取的最新 `linux-orangepi` 内核源码、U-Boot、根文件系统包）重新走一遍完整构建流程，自动叠加本项目的补丁与固件参数修补，产出全新 `.img`。**

这天然继承了上游新镜像的所有系统更新、驱动修复和软件包更新，不需要手工适配旧镜像的偏移或 vermagic。

---

## 1. 日常复用：三种推荐方式

### 方式 A：直接用 GitHub Actions（最省事，无需本地配置交叉编译环境）

1. 把仓库推到 GitHub（公开或私有均可）。
2. 打开 **Actions → `check-patches`**，手动 `Run workflow`（默认测最新 `next` + `orange-pi-7.3` HEAD）：
   - 若变绿：说明当前补丁仍与最新上游内核兼容，可以直接进第 3 步。
   - 若变红：看日志是补丁冲突还是编译报错，按本文第 3 节处理。
3. 打开 **Actions → `build-image`**，点击 `Run workflow`：
   - `release`: `resolute`（与官方 `ubuntu_resolute` 镜像对应）或 `trixie`
   - `image_variant`: `server`（默认，构建快、体积小）/ `minimal` / `desktop`
   - `ddr`: `2750`（默认，官方最高 LPDDR5 参数档）或 `stock`
   - `pin_upstream`: 不勾（跟踪最新分支 HEAD）；想复现固定基线时勾选
   - `publish_release`: 勾选则构建完成后自动发布到滚动 Release `memperf-latest`
4. 也可以在仓库设置里保持 **`build-image` 每天 03:37 UTC 定时构建**（已在 workflow 中配好 `schedule`），每日自动产出最新上游镜像，产物在 Actions 的 **Artifacts** 和 **Release `memperf-latest`** 中下载。

### 方式 B：本地 Windows + WSL2（Ubuntu）一键构建

前提：已安装 WSL2 发行版（默认名 `Ubuntu`，可在命令中用 `--wsl-distro` 改），WSL 内为 `root` 运行，主机有足够磁盘（建议预留 60 GB）。

```powershell
# 在工作区目录运行（仓库路径可以含中文，build.py 会自动用纯 ASCII 暂存目录和 WSL 原生 ext4 目录构建）
C:/ProgramData/anaconda3/python scripts/build.py --release resolute --image-variant server --ddr 2750
```

如需代理（例如本机 `7890` 端口代理）：

```powershell
C:/ProgramData/anaconda3/python scripts/build.py --proxy http://127.0.0.1:7890 --release resolute --image-variant server
```

输出位置：默认在纯 ASCII 暂存目录（默认 `D:\opi5memperf_stage\dist\`）下生成：
- `*_memperf.img`（最终可直接烧录的镜像）
- `*_memperf.img.sha256`
- `provenance.json`（完整记录本次构建的上游 commit、BL31/工具 SHA256、补丁哈希、DDR 参数前后对比）
- `verify_report.json`（镜像自动校验报告）
- `orangepi-build.log`（完整构建日志）

### 方式 C：纯 Linux 主机 / 自建 runner

```bash
sudo bash scripts/build_upstream.sh \
  --release resolute \
  --image-variant server \
  --ddr 2750 \
  --work-dir /var/tmp/opi5max-memperf-work \
  --dist-dir "$PWD/dist"
```

---

## 2. 上游更新时的版本固定与追踪策略

默认 `pin_upstream=no`（`build_upstream.sh` 默认）：

- `orangepi-build` 拉取 `next` 分支最新 commit（可用 `--ob-ref <branch_or_sha>` 指定其它分支/commit）。
- 内核源码由上游 `orangepi-build` 按家族配置 `KERNELBRANCH='branch:orange-pi-7.3'` **自动拉取该分支最新 commit**。

开启固定模式（`--pin-upstream yes` 或 CI `pin_upstream=true`）：

- `orangepi-build` 固定到 `manifest.json` → `upstream_repos.orangepi_build.pinned_ref`。
- 内核源码固定到 `manifest.json` → `upstream_repos.orangepi_kernel.pinned_ref`（`apply_overlay.py` 在 `userpatches/lib.config` 中写入 `KERNELBRANCH="commit:<sha>"`，上游 `fetch_from_repo` 原生支持 `commit:<sha>`）。
- 瑞芯微 BL31、`ddrbin_tool.py` 和用于协议核对的瑞芯微 `develop-6.1` 源码，无论哪种模式都按 `manifest.json` 中的 commit 与 SHA256 固定拉取，保证底层协议与固件基线可追溯。

同步瑞芯微/Orange Pi 上游最新版本到 `manifest.json`（由维护者执行）：

```bash
python3 scripts/fetch_upstreams.py --latest --with-kernel-tarball
python3 scripts/verify_resources.py --require-tarball
python3 scripts/check_protocol_against_rockchip.py
```

---

## 3. 上游变动时的常见情况与处理

### 3.1 内核补丁打不上（`EXIT_PATCHING_ERROR=yes` 主动中止构建）

我们**故意**给上游 `build.sh` 传了 `EXIT_PATCHING_ERROR=yes`（上游默认留空，补丁失败只打印警告继续编译，容易产出“以为打了补丁其实没打上”的镜像）。
因此一旦 Orange Pi 在 `orange-pi-7.3` 分支改动了 `rk3588-orangepi-5-max.dts` 相邻行、或重写了 `drivers/devfreq/Makefile` / `Kconfig` 导致上下文不匹配，构建会**立即报错中止**，日志（`output/debug/patching.log` 和终端输出）会显示具体哪个 `.patch` 失败。

处理步骤：
1. 在本地拉一份最新上游内核源码（或 `fetch_upstreams.py --with-kernel-tarball` 后解压到纯英文路径），用 `patch -p1 --dry-run < patches/kernel/<失败的补丁>` 查看失败 hunk。
2. 手工把 hunk 合并到新版文件对应位置（**保留核心语义**：DTS 里的 `&dfi` 使能、`dmc` 节点 `compatible = "rockchip,rk3588-dmc"`、四档 OPP 电压表；驱动文件 `rockchip_dmc.c` 全文新增、`Makefile`/`Kconfig` 追加条目）。
3. 用 `git diff` 重新生成 unified diff，文件头格式保持 `diff --git a/<path> b/<path>` / `--- a/<path>` / `+++ b/<path>`（标准 `-p1` 格式，兼容上游 `lsdiff -s --strip=1` 与 `patch -p1 -N`）。
4. 本地跑 `check-patches.yml` 中的同款冒烟命令（或推到 GitHub 触发 `check-patches` workflow），确认补丁干净应用且 `rockchip_dmc.o` 与 DTB 编译通过后再跑完整镜像。

### 3.2 上游改了内核分支名（例如从 `orange-pi-7.3` 升到 `orange-pi-7.4` 或新版本号）且 `LINUXCONFIG` 改名

- 上游 `next` 家族配置中的 `LINUXCONFIG` 默认是 `linux-rockchip-rk3588-next`。如果将来上游把 `KERNELPATCHDIR` 或 `LINUXCONFIG` 改掉（例如 `linux-rockchip-rk3588-next` 变成其它名字）：
  - 调用 `scripts/apply_overlay.py` 时传 `--kernel-config <新LINUXCONFIG> --kernel-patch-dir <新KERNELPATCHDIR>`；
  - 运行 `scripts/build_upstream.sh` 时直接传 `--kernel-config <新LINUXCONFIG> --kernel-patch-dir <新KERNELPATCHDIR>` 即可同步透传给上游构建与 `apply_overlay.py`。
- 如果上游新内核分支已经**原生合入并修复了 RK3588 DMC devfreq**（检查 `.config` 是否已有 `CONFIG_ARM_ROCKCHIP_DMC_DEVFREQ=y` 且 `drivers/devfreq/rockchip_dmc.c` 存在且支持本机 DDR SMC）：那么可以直接精简或停用 `0002` 驱动补丁，只保留 `0001` DTB 补丁（或连 `0001` 都已被上游合入时只保留 BL31 + DDR 参数修补）。届时用 `scripts/check_protocol_against_rockchip.py` 和真机 `dmesg`/`devfreq` 验证确认即可。

### 3.3 BL31 与 DDR blob 的版本更新

- BL31 默认固定使用瑞芯微 `rkbin` 中官方 `rk3588_bl31_v1.56.elf`（瑞芯微 DDR SMC 固件接口随 v1.56 稳定工作）。若瑞芯微 `rkbin` 出了新版本 BL31（例如 `v1.57`）想测试，执行 `fetch_upstreams.py --latest` 不会自动切换版本号文件名，需先在 `manifest.json` 中把 `upstream_path` 与 `local_cache` 文件名改为新版（或手动指定 `--bl31-elf <路径>` 给 `apply_overlay.py`），并在真机验证 `Rockchip BL31 DDR SMC version` 与 `simple_ondemand` 切频稳定。
- DDR blob（初始化固件二进制）来自上游 `DDR_BLOB`（`next` 当前为瑞芯微 `rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v1.24...`），我们在**构建完成后**用官方 `ddrbin_tool.py` 修改其中的 `lp5_freq`、`lp5_f1/f2/f3_freq_mhz` 四项参数（已实测 `v1.24` 参数表包含这四项且可安全改写为 `2750 / 528 / 1068 / 1560`）。若未来上游换 DDR blob 导致参数键名变化，`patch_ddr_image.py` 会因找不到键而**报错中止**（不会静默产出错误频率镜像）。届时用 `python3 scripts/ddr_rkns.py <新镜像> --info` 和 `ddrbin_tool.py` 的 `-g` 导出检查新参数名再更新 `config/ddr-2750.params`。

---

## 4. 安全边界提醒（复用时勿踩坑）

- **绝不超到非官方档位**：`lp5_freq=2750`（PLL 实锁 2736 MHz）是官方最高规格档；实测更高档位（如 3200 MHz）在该板 LPDDR5 颗粒上会重载死机。`config/ddr-2750.params` 请保持官方推荐电压/频率组合。
- **不要用 `/dev/mem` 读写时钟/CRU/安全寄存器**做所谓“解锁频率”：RK3588 的时钟/电源域跨安全世界（ATF/SCMI）管理，`/dev/mem` 乱读未映射或安全保护寄存器会直接触发同步外部 abort / 硬死机，只能断电硬重启。
- **仓库内绝不提交 WiFi 密码/真实 SSID**：`examples/rootfs-overlay` 只放 `.example` 占位模板。刷机后配网请在板端用 `nmtui` / `nmcli` 完成（见 `README.md`）。
