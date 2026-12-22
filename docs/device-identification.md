# TPAC 0.2.0 本地设备识别

`tpac-device-identification` 由[独立仓库](https://github.com/ChristianSwift/tpac-device-identification)维护，是可选的 OpenWrt 软件包，包含识别引擎、设备规则、AP 能力档案、IEEE MA-L 索引、DHCP 热插拔脚本、九种类别图标和十种品牌字母徽标。它由 `tpacd` 按需加载，无需单独运行守护进程。控制器、LuCI 和 Vantage 均可在未安装识别包时使用。

## 安装与卸载

适用于 OpenWrt 24.10 的 opkg 环境。先备份 `/etc/config/tpac` 和 `/etc/tpac/`，备份含接入密码和密钥，应限制访问。将同一构建的五个 IPK、完整 ZIP 和 SHA256SUMS 放到测试机的同一目录中，预先安装依赖，执行以下命令。离线安装时需事先准备好 Python 运行环境、cryptography、dnsmasq、LuCI、rpcd、curl 和 ca-bundle。使用简体中文包时还需 luci-i18n-base-zh-cn。

```sh
sha256sum -c SHA256SUMS || exit 1
opkg install ./tpac_*.ipk ./luci-app-tpac_*.ipk ./luci-i18n-tpac-zh-cn_*.ipk
opkg install ./luci-app-tpac-vantage-dashboard_*.ipk   # 仅使用 Vantage 时需要
ubus call tpac status
opkg install ./tpac-device-identification_*.ipk
sleep 4
ubus call tpac identification_status
```

如果只下载识别 IPK，请从同一次构建的校验清单中取出对应行，先验证文件，再安装。以下示例适用于已经安装 `tpac` 0.2.0-1 或更新版本的设备。单独下载的 CI 制品可能还有一层外部 ZIP，先解压得到 IPK。

```sh
grep '  tpac-device-identification_0\.2\.0-4_all\.ipk$' SHA256SUMS | sha256sum -c - &&
    opkg install ./tpac-device-identification_0.2.0-4_all.ipk
```

旧版控制器需要先升级，期间 AP 可能短暂重连。识别包 0.2.0-4 安装完成后自动通知控制器重载模块，可通过 engine_version 字段核对运行版本。单装或卸载识别包无需重启控制器，等待几秒再读状态。加载过程中可见 `starting`。升级旧版界面后刷新 LuCI，保留已有无线网络、收养关系和旧版名称表。如果 opkg 报告 `resolve_conffiles`，会保留本机已修改的 `/etc/config/tpac`，将新模板另存为 `/etc/config/tpac-opkg`。请对比差异并按需补齐选项，避免覆盖原有设置。控制器未运行时先检查 `/etc/init.d/tpac status` 和 `logread -e tpac`。

```sh
opkg remove tpac-device-identification
sleep 4
ubus call tpac identification_status
ubus call tpac clients
```

卸载后刷新浏览器，客户端页保留基础信息和别名编辑，AP 页不再显示能力档案，Vantage 保留无线图表。识别数据保留在 `/etc/tpac/identification/` 以便重装。停用或卸载不会删除手动修正。永久移除识别数据时，先卸载此包，确认目录中没有需要保留的备份，再单独清理该目录。不要删除控制器状态目录。

### 升级前的备份与回退

先准备与现有安装对应的旧版 IPK 和校验清单。下列命令在路由器上创建临时备份，适用于已经初始化的控制器。操作时暂停在其他窗口修改配置。把归档和校验文件安全地复制到另一台受信任设备，路由器重启会清空 `/tmp`。

```sh
umask 077
backup="$(mktemp -d /tmp/tpac-backup.XXXXXX)" || exit 1
opkg list-installed | grep -E '^(tpac|luci-.*tpac)' > "$backup/packages.txt"
tar -czf "$backup/config.tgz" -C / etc/config/tpac etc/tpac || exit 1
(cd "$backup" && sha256sum config.tgz packages.txt > SHA256SUMS)
echo "$backup"
```

如果只需停用识别，关闭开关或单独卸载即可。需要回退整个控制器时，安排维护窗口并核对旧包和备份。停止 TPAC 后先移除扩展、语言包和界面，再移除控制器。另存升级后的状态目录及配置文件，在原位置恢复备份中的两个路径，按备份的包版本列表重装。检查控制器状态、无线配置、客户端别名和 AP 重连结果。不要用恢复出厂设置代替回退。备份含密码和密钥，请勿附到工单或构建产物中。

## 识别和纠错

在 **服务 → TPAC → 客户端** 中选择在线、离线或全部，点击设备查看详情。展开「识别依据」查看每一项的来源、规则和冲突。只填写希望覆盖的字段并保存，留空可撤销该项覆盖。「恢复自动识别」清除该 MAC 上的所有识别修正。已有旧版别名保留原优先级，新的手工名称优先于旧别名。点击「查看设备日志」按 MAC 打开日志，修改名称不改变检索键。

[![深色主题下的合成终端列表](screenshots/identification-dark.png)](screenshots/identification-dark.png)

| 数据源 | 默认行为 | 证据边界 |
| --- | --- | --- |
| MAC 注册信息 | 开启，按需二分查询磁盘索引 | 只显示网卡注册厂商。本地管理地址跳过 OUI 并提示可能使用私有地址。随机 MAC 各自建档 |
| DHCP 主机名 | 开启，从有效的 IPv4 租约匹配 MAC 和 IP | 手机和电脑命名规则提供线索，名称可被终端自行修改 |
| DHCP 60 与 55 | 开启，有对应字段才使用 | 60 读取厂商类，55 只提供弱系统证据。单一 Android 线索不会推断品牌。未收到时显示暂无数据 |
| mDNS / Bonjour | 关闭，手动选择监听接口 | 被动读取 IPv4 5353 的本地服务与 TXT 线索 |
| SSDP / UPnP | 关闭，手动选择监听接口 | 被动读取 IPv4 1900 的通告，不访问 LOCATION 或终端提供的网址 |
| 人工修正 | 管理员按字段设置 | 覆盖名称、品牌、型号或类型。操作系统及 AP 兼容性不能手工指定 |

主机名、厂商类、服务描述之间可以互相印证。不同字段各自评分，同一来源的相同值只计一次。中等可信标为「推测」。相互冲突时保留各方证据并降级，低可信结果不作为字段结论。无依据时显示未知设备。高可信品牌可显示本地原创字母徽标，覆盖 Apple、华为、小米、三星、联想、TP-LINK、Synology、QNAP、Aqara 和 Tuya，未使用第三方商标图案。其他情况显示通用类别图标。

## 数据、性能与隐私

识别在本机完成，默认不下载数据库。可选的组播监听只处理所选接口上能唯一对应到在线客户端 IPv4 的通告。关闭相应开关会停止监听。DHCP 输入来自 [OpenWrt 的 dnsmasq 热插拔脚本](https://raw.githubusercontent.com/openwrt/openwrt/openwrt-24.10/package/network/services/dnsmasq/files/dhcp-script.sh)，依赖本机 dnsmasq 暴露 `DNSMASQ_VENDOR_CLASS` 和 `DNSMASQ_REQUESTED_OPTIONS`。外置 DHCP、旧租约和不同发行版都可能没有这些字段。识别包不替换 DHCP 服务，不主动向终端发探测包。

- 控制器每秒检查可选模块。后台线程通常每 15 秒生成一次快照。LuCI 轮询复用识别结果。快照过期 60 秒或模块异常时回到基础功能，写操作使用独立的有限队列。
- 热插拔线索保存在 `/var/run/tpac-identification/`，最多 512 条，超过 24 小时清理。组播缓存只保留近期线索。离线快照可包含最后识别线索、SSID、IP、MAC、信号和 AP 信息。
- `/etc/tpac/identification/` 内的 `settings.json`、`overrides.json` 和 `history.json` 分开保存。默认保留 30 天，范围 1 至 365 天。最多保存 512 台终端、1,024 个连接事件和 1,024 份手工修正。每个详情页最多返回 64 个事件。达到容量上限时优先保留在线设备和最近记录。超过 512 台同时在线时，已在跟踪的设备优先。其余终端仍显示基本信息，设备分布将缺少识别结果的终端计入未知。
- 有变化才写历史，常规写入至少间隔 15 分钟。仅在线时间或信号变化不会触发定时写入。修改设置、清理缓存和正常退出可提前写入，正常退出会保存最近一次采样的在线时间。异常掉电可能丢失尚未保存的记录。TPAC 的基础事件日志独立轮转，其保留策略不受识别设置影响。
- 重新识别会合并 10 秒内的重复请求。清理缓存保留历史和手动修正。仍存在的租约和注册信息可被立即再次识别。下载库或导入文件会额外占用存储空间。

## AP 能力档案

第一份档案对应 TL-AP1308GI-PoE，硬件 2.0，固件 `1.0.2 Build 20180831 Rel.15`。2026-12-21 在 OpenWrt 24.10.8 和 TPAC 0.1.0-18 上记录了 VLAN 208 的无线与 LAN 1 连通验证。档案中的 LAN 1–4 整体能力和两个射频的信道、带宽与模式仍属实验记录。每频段 7 个 SSID 是控制器上限。频段导航和漫游能力尚未确认。

**有线 VLAN 的验证范围仅限连接稳定后。** 样机重新加入控制器时，LAN 1 的流量曾短暂出现在默认网络，约 4 秒后重新经过 VLAN 208。不能依靠该端口在重新入网期间维持持续隔离。

匹配依据为控制器记录的型号、硬件、完整固件字符串和射频编号。JOIN 声明、控制器默认值和历史实测分开展示。固件变更、射频数量冲突、AP 上报的终端射频编号与档案不符或型号未知时，不沿用原有验证结论。没有连接终端的射频仍可匹配档案。0.2.0 的能力档案始终只读。客户端名称、分类和手动指定的型号都不会影响 AP 收养、网口或无线配置的兼容检查。射频写入留待后续版本。

[![合成 AP 上报与能力档案的验证范围](screenshots/identification-ap.png)](screenshots/identification-ap.png)

## 更新和回退

在 **服务 → TPAC → 设置 → 设备识别** 中选择渠道并保存。从识别包 0.2.0-2 起，下载地址迁至独立仓库。旧包需先升级。稳定版读 GitHub 的 main，开发版读 codex/0.2.0。开发分支验证期间，稳定分支可能还没有数据库，可选择开发版或使用离线文件。每周自动更新默认关闭。启用后会记录上次在线尝试时间，重启后最早等 5 分钟再尝试。在线更新只从固定的 GitHub 原始文件地址通过 HTTPS 获取数据库，不附带客户端或 AP 数据。

断网时将可信的 `devices.db` 复制到 `/etc/tpac/identification/incoming.db`，选择「应用本地数据库」。操作前校验文件来源，成功后可移走导入文件。数据库内的 SHA-256 用于检出损坏，不提供独立的发布者签名。

候选库最多 4 MiB。加载器检查文件头、摘要、规则结构、前缀排序、字符串边界和 UTF-8 编码。相同内容不重复安装，替换时要求更高版本。新文件通过校验后原子切换索引指针，保留上一份有效库。失败不替换当前库。「恢复上一版数据库」可切回保留版本。损坏时先尝试之前的库，再尝试随包库。全部无效时停用增强功能，仍可修复或重装识别包。

## 构建离线库

日常 CI 直接使用已提交的 `devices.db`，构建时无需下载 IEEE 列表。库版本为 `2026.12.22.2`，包含 131 条设备规则、4 种 DHCP 指纹和 40,194 个可用的 24 位前缀，文件为 777,522 字节。原始 [IEEE MA-L CSV](https://standards-oui.ieee.org/oui/oui.csv) 的 SHA-256 为 `1b65f6ac86316ccf7901830c105231785071218ea45c6a7cf2ccc45aebe7d29f`。仅编入前缀和注册机构名称，过滤本地管理、组播、保留及有歧义的条目。来源和再分发说明见 [NOTICE](https://github.com/ChristianSwift/tpac-device-identification/blob/codex/0.2.0/tpac-device-identification/files/usr/lib/tpac_identification/NOTICE) 与 [ieee-data 版权记录](https://metadata.ftp-master.debian.org/changelogs/main/i/ieee-data/unstable_copyright)。

更新时保存 CSV 快照及校验值，修改 [规则及版本号](https://github.com/ChristianSwift/tpac-device-identification/blob/codex/0.2.0/tpac-device-identification/data/rules.json)，然后在识别包独立仓库根目录执行以下命令。直接使用最新 CSV 可能得到不同的索引和摘要。

```sh
python3 -B scripts/build-identification-db.py /path/to/oui.csv
sh ci/build.sh
```

详细请求、错误码和权限见 [ISAPI V1](isapi.md#本地设备识别)。

## 资源实测

在隔离的 OpenWrt 24.10.8 x86_64 虚拟机中实装了五个 IPK。实测使用拆仓前的 0.2.0-1。单装识别包时，`opkg` 元数据记录 823,073 字节，ext4 根分区同步后增加 872 KiB，控制器 PID 未变。单独卸载、重装、停用、损坏库恢复、本地更新及回退均已验证。库文件和图标计入安装体积，依赖已预装，后续历史及更新文件另计。

以下测试使用 2 台合成 AP、32 台固定终端。每种状态独立启动 Python 进程，预热 300 秒，空闲采样 600 秒，每 10 秒读取并序列化客户端和 AP 接口，共 60 次。RSS 来自 `/proc/self/status`，CPU 为进程 CPU 时间除以实际时长，以一个逻辑核为 100%。监听组加入两个组播组，未持续注入报文。单独验证了回环接口上的 mDNS 和 SSDP 模拟通告。

### 192 MiB，开发阶段

| 模式 | RSS 中位数 KiB | 增量 KiB | 采样峰值 KiB | 平均 CPU | 历史文件变化 |
| --- | ---: | ---: | ---: | ---: | --- |
| 未安装 | 23,852 | +0 | 23,860 | 0.2135% | 无 |
| 安装后停用 | 24,888 | +1,036 | 24,900 | 0.3889% | 无 |
| 默认开启 | 24,936 | +1,084 | 25,004 | 0.5718% | 无 |
| 开启 mDNS 与 SSDP | 25,016 | +1,164 | 25,084 | 0.7117% | 无 |

### 128 MiB，安装包复测

| 模式 | RSS 中位数 KiB | 增量 KiB | 采样峰值 KiB | 平均 CPU | 历史文件变化 |
| --- | ---: | ---: | ---: | ---: | --- |
| 未安装 | 17,920 | +0 | 17,932 | 0.2131% | 无 |
| 安装后停用 | 24,728 | +6,808 | 24,744 | 0.3979% | 无 |
| 默认开启 | 18,272 | +352 | 18,336 | 0.6936% | 无 |
| 开启 mDNS 与 SSDP | 18,440 | +520 | 18,504 | 0.9745% | 无 |

128 MiB 复测使用四台隔离虚拟机，每台只运行一种模式。四组采样窗口内历史写入计数都是 0。停用组比未安装组高出 6,808 KiB。各机在预热阶段停止后台控制器的时点不同，不能将该差值全部归因于识别包。

为排查差异，另取四份相同镜像，等各自的控制器就绪并停止后再启动采样进程。保持 32 台终端、10 秒轮询间隔，预热 30 秒后采样 60 秒。未安装、停用、默认、开启两项监听的 RSS 中位数依次为 24,640、24,800、24,848 和 24,882 KiB。与未安装相比，停用增加 160 KiB，默认增加 208 KiB。此短测只用于复核启动条件带来的差异。

记录针对识别模块和 ISAPI 进程，不包含浏览器、真实无线流量、持续设备进出或整机 Flash 擦写计数。虚拟机结果不能替代低内存实体路由器复测。

可在隔离的 Linux 测试环境按以下方式复现。请先确认测试接口可用，加入指定组播组可能需要相应本机权限。测试使用临时目录和模拟终端。

```sh
for mode in absent disabled default passive; do
    python3 -B tests/measure_identification.py "$mode" --clients 32 --interface br-lan
done
```

### 大列表与升级复核

在 192 MiB 虚拟机内另外测试了 512 台固定终端，每组预热 12 秒、采样 28 秒，每 4 秒轮询一次。未安装、停用、默认、开启两项监听时 RSS 中位数分别为 25,556、26,112、30,016 和 29,964 KiB。默认增量 4,460 KiB，开启两项监听增量 4,408 KiB。对应进程 CPU 依次为 1.8567%、2.1726%、4.5635%、4.2870%。四组均记录到 0 次历史写入。此项短测使用更高轮询频率，不能直接与前面的 10 分钟稳态结果比较。

为检查容量上限，另在 192 MiB 环境默认开启识别，接入 513 台模拟终端。预热 300 秒后每 10 秒轮询一次，共采样 660 秒。跨过 15 分钟的历史保存间隔后，在线列表仍返回 513 条，识别快照保留 512 条，历史写入次数为 0。进程 RSS 中位数为 30,568 KiB，平均 CPU 为 2.7816%。用模拟时钟再跨过两个保存间隔，验证 AP 排序变化不会触发重复写入，正常退出后可读取最新采样时间。

- 512 台通过 ubus 返回全部数据，LuCI 分为 13 页，末页 32 台。测试了末行详情、按品牌筛选、按 MAC 搜索、中文改名、恢复自动识别和进程重启。另用 513 台的单元测试验证超出缓存容量后在线列表和分布总数仍完整。
- 两块隔离虚拟网卡间通过 BusyBox udhcpc 与 OpenWrt dnsmasq 2.93 完成租约交换。Option 12、55、60 均可由识别引擎读取。主机名使用 Test-Phone，厂商类为 android-dhcp-14，系统提示推测 Android，品牌和型号保持未知。测试终端由软件模拟，未据此评估实际终端识别准确率。
- 分别下载两个平台的开发分支构建，核对五个 IPK、完整 ZIP、语言仓库的独立中文包和单独下载的识别包。分别从 0.1.0-34 升级，核对 UCI 配置、无线配置、旧版别名、证书和密钥，校验值均保持一致。另在隔离机上从控制器 0.1.0-33、LuCI 与仪表盘 0.1.0-34、语言包 0.1.0-21 的混合版本升级，再恢复备份与旧包，确认服务和原有配置可用。
- 通过真实 AP 上报快照只读核对了第一个型号档案。收养和配置下发的回归测试使用模拟控制会话。未在运行中的 AP 上重复收养、改无线配置或做射频写入。
