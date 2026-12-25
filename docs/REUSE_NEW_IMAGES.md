# 上游版本更新后的复用与适配指南

本项目直接调用上游 `orangepi-xunlong/orangepi-build` 的完整构建流程（由其自行拉取配套的内核源码、U-Boot、根文件系统软件包并编译），再通过原生 `userpatches/` 叠加补丁并在产出 `.img` 后写入 DDR 参数。因此上游发布新版镜像或更新内核分支时，直接基于最新上游重新完整构建即可继承上游的系统更新与驱动修复，无需在旧 `.img` 上手工替换文件。

---

## 1. 标准构建方式

### 1.1 使用 GitHub Actions（推荐）

1. 打开 **Actions → `check-patches` → Run workflow**（默认测试上游最新 `next` 与 `orange-pi-7.3` HEAD）：
   - 通过：当前补丁与最新上游兼容，可继续构建镜像。
   - 失败：查看失败步骤日志，按第 3 节处理补丁冲突或 ABI 变化。
2. 打开 **Actions → `build-image` → Run workflow**：
   - `ob_ref`：上游 `orangepi-build` 分支或 commit（默认 `next`）；
   - `release`：`resolute`（默认）或 `trixie`；
   - `image_variant`：`desktop`（默认，Ubuntu GNOME 桌面版）、`server` 或 `minimal`；
   - `ddr`：`2750`（默认，写入官方最高 LPDDR5 参数）或 `stock`（保留上游 DDR 参数）；
   - `pin_upstream`：默认不勾选（跟踪上游最新分支）；勾选则固定到 `manifest.json` 中记录的 commit；
   - `publish_release`：默认勾选，构建成功后发布压缩镜像到 Release 并自动清理只保留最新 2 份 `memperf-` Release。

`main` 分支有新的 `push`、或收到上游变动通知 `repository_dispatch`（`orangepi-build-updated`）时也会自动执行完整构建并发布 Release。

### 1.2 Windows 本地构建（WSL2）

```powershell
python scripts/build.py --release resolute --image-variant desktop --ddr 2750

# 如需指定代理或固定 manifest 版本：
python scripts/build.py --proxy http://127.0.0.1:7890 --pin-upstream yes --clean yes
```

默认输出到纯 ASCII 暂存目录（默认 `D:\opi5memperf_stage\dist\`），也可用 `--output-dir <Windows目录>` 指定。产物包括 `*_memperf.img`、`.img.sha256`、`provenance.json`、`verify_report.json`、`ddr_patch_report.json` 和 `orangepi-build.log`。

### 1.3 Linux 本地或自建 runner 构建

```bash
sudo bash scripts/build_upstream.sh \
  --release resolute \
  --image-variant desktop \
  --ddr 2750 \
  --work-dir /var/tmp/opi5max-memperf-work \
  --dist-dir "$PWD/dist"
```

---

## 2. 上游版本固定与基线更新

| 组件 | 默认模式（`pin_upstream=no`） | 固定模式（`pin_upstream=yes`） |
|---|---|---|
| `orangepi-build` | 拉取 `--ob-ref` 指定分支最新 commit（默认 `next`） | 固定到 `manifest.json` → `upstream_repos.orangepi_build.pinned_ref` |
| 内核源码 `linux-orangepi` | 由上游 `orangepi-build` 按 `KERNELBRANCH='branch:orange-pi-7.3'` 拉取该分支最新 commit | `apply_overlay.py` 在 `userpatches/lib.config` 写入 `KERNELBRANCH="commit:<manifest pinned_ref>"`，固定到 `manifest.json` → `upstream_repos.orangepi_kernel.pinned_ref` |
| 瑞芯微 BL31、`ddrbin_tool.py`、`LICENSE` | 始终按 `manifest.json` 的 commit 与 SHA256 拉取 | 同左 |
| 协议核对用瑞芯微 `develop-6.1` 源码 | 始终按 `manifest.json` 的 commit 与文件 SHA256 拉取 | 同左 |

维护者更新 `manifest.json` 中的参考基线 commit 与哈希时执行：

```bash
python3 scripts/fetch_upstreams.py --latest --with-kernel-tarball
python3 scripts/verify_resources.py --require-tarball
python3 scripts/check_protocol_against_rockchip.py
git diff manifest.json   # 检查变更后提交
```

---

## 3. 上游变动时的适配处理

### 3.1 内核补丁上下文冲突

本项目对上游 `./build.sh` 传入 `EXIT_PATCHING_ERROR=yes`。上游默认行为在补丁失败时只打印警告继续编译（可能产出看似成功、实际漏打补丁的镜像），因此这里刻意改为**失败立即中止**。构建日志 `orangepi-build.log` 和上游 `output/debug/patching.log` 会指出失败的具体 `.patch` 文件与 hunk。

重新生成补丁的步骤：
1. 获取失败对应版本的 `orange-pi-7.3` 内核源码（可用 `python3 scripts/fetch_upstreams.py --with-kernel-tarball --kernel-ref <commit>` 拉取 tarball 后解压到无空格英文路径）。
2. 用 `patch -p1 --dry-run < patches/kernel/<失败补丁>` 确认冲突位置，对照新版源码手工合并 hunk。
   合并时必须保留的核心语义：
   - `0001`：使能 `&dfi`；`dmc` 节点的 `compatible = "rockchip,rk3588-dmc"`、`interrupts`（SPI 73）/`interrupt-names = "complete"`、`devfreq-events = <&dfi>`、`clocks`、`center-supply`/`mem-supply`、`governor = "performance"` 以及 4 档 `dmc_opp_table` OPP 频率和电压三元组。
   - `0002`：`drivers/devfreq/rockchip_dmc.c` 文件内容、`Kconfig` 中 `ARM_ROCKCHIP_DMC_DEVFREQ` 配置项、`Makefile` 中 `obj-$(CONFIG_ARM_ROCKCHIP_DMC_DEVFREQ) += rockchip_dmc.o`。
3. 在修改后的源码目录执行 `git diff` 生成 unified diff（保持 `diff --git a/... b/...`、`--- a/...`、`+++ b/...` 的标准 `-p1` 格式，兼容上游 `lsdiff -s --strip=1` 和 `patch --batch -p1 -N`），覆盖 `patches/kernel/` 对应文件；若冲突属于 `0003`（厂商 `rknpu` 驱动与设备树补丁，路径在 `patches/npu-official/` 下），请同样更新 `patches/npu-official/0003-*.patch`，或临时改用 `--npu-driver mainline` 构建（该模式不使用 `0003`）。
4. 先运行 `check-patches`（手动触发或本地按该 workflow 的命令执行），确认补丁干净应用、3 个配置键经 `olddefconfig` 后保持 `=y`、驱动 `.o` 与 DTB 编译通过，再触发完整镜像构建。

### 3.2 上游调整 `LINUXCONFIG` / `KERNELPATCHDIR` 或升级内核分支

- 上游 `configuration.sh` 默认 `LINUXCONFIG="linux-${LINUXFAMILY}-${BRANCH}"`、`KERNELPATCHDIR="${LINUXFAMILY}-${BRANCH}"`，也可在家族/板级配置中显式指定。上游编译时分别读取 `userpatches/<LINUXCONFIG>.config` 和 `userpatches/kernel/<KERNELPATCHDIR>/`。
- 如果上游修改了 `LINUXCONFIG` 或 `KERNELPATCHDIR`（或把内核分支从 `orange-pi-7.3` 升到新版本导致后缀变化），构建时给 `build_upstream.sh` / `apply_overlay.py` 传入匹配的新名称即可：
  ```bash
  sudo bash scripts/build_upstream.sh \
    --kernel-config <新的LINUXCONFIG> \
    --kernel-patch-dir <新的KERNELPATCHDIR> \
    ...其余参数不变
  ```
  （`build_upstream.sh` 会把这两个参数透传给 `apply_overlay.py`，而上游 `./build.sh` 仍使用其自身解析出的 `LINUXCONFIG`/`KERNELPATCHDIR` 查找对应 `userpatches` 文件。）
- 同时检查 `scripts/check_protocol_against_rockchip.py` 是否仍适用新内核 API。若新内核分支已原生提供支持 RK3588 BL31 DDR SMC 的 `rockchip_dmc` 驱动且板级 DTS 已包含 `dmc` OPP 节点，可逐步精简甚至移除对应补丁，仅保留仍缺失的部分（例如仅保留 BL31 替换或 DDR 参数后处理），改动前用 `check-patches` 与真机 `dmesg`、`/sys/class/devfreq/dmc` 验证。

### 3.3 BL31 与 DDR blob 版本更新

- **BL31**：默认使用 `manifest.json` 固定的瑞芯微 `bin/rk35/rk3588_bl31_v1.56.elf`。若需验证瑞芯微 `rkbin` 发布的新版本 BL31（如 `v1.57`），先在 `manifest.json` 中更新对应资源的 `upstream_path`、`local_cache`、`sha256`、`size_bytes`（注意 `verify_built_image.py` 默认 `--bl31-elf` 路径和 `build_upstream.sh` 中的引用路径需保持一致），并在真机上确认 `dmesg` 中 `Rockchip BL31 DDR SMC version` 正常打印、`/sys/class/devfreq/dmc` 频率与电压切换正常。BL31 与 DDR blob 存在版本配套要求（如 `v1.56` 要求 DDR bin ≥ `V1.13`），升级 BL31 时一并核对固件版本字符串要求。
- **DDR blob 与参数键**：DDR blob 由上游 `DDR_BLOB` 变量决定，`ddrbin_tool.py` 修改的是其公开参数表中的键。如果未来上游更换 DDR blob 导致 `lp5_freq`、`lp5_f1_freq_mhz`、`lp5_f2_freq_mhz`、`lp5_f3_freq_mhz` 参数键名改变，`patch_ddr_image.py` 会在参数写入或回读校验阶段直接报错退出，不会静默产出错误频率的镜像。此时运行 `python3 scripts/ddr_rkns.py <新镜像> --info` 查看当前参数，并用 `python3 .cache/upstream/rkbin-tools/ddrbin_tool.py rk3588 -g params.txt <提取出的ddr_blob>` 导出参数文本以检查新版参数键名，再更新 `config/ddr-2750.params`。

---

## 4. 参数与安全约束

- **仅使用官方规格参数**：`lp5_freq=2750`（PLL 实锁 2736 MHz）及配套 `f1=528 / f2=1068 / f3=1560`、电压三元组 `center` 最高 875 mV / `mem` 最高 750 mV 是官方工具与 BSP 支持的上限配置，请保持 `config/ddr-2750.params` 与 DTS OPP 电压匹配。超出官方范围的更高频率档位不属于本项目支持范围（实测更高频率在高负载下无法通过数据完整性校验）。
- **频率与时钟信息通过标准接口读取**：板端检查频率使用 `/sys/class/devfreq/dmc`、`/sys/kernel/debug/clk/clk_summary` 和 `dmesg` 即可，本项目所有脚本和测试工具均不通过 `/dev/mem` 访问任何时钟或内存控制器寄存器。
