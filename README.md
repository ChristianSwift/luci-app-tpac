# luci-app-tpac

[![GitHub Actions](https://github.com/ChristianSwift/luci-app-tpac/actions/workflows/ci.yml/badge.svg)](https://github.com/ChristianSwift/luci-app-tpac/actions/workflows/ci.yml) · [下载发布版](https://github.com/ChristianSwift/luci-app-tpac/releases) · [下载主分支构建（Actions）](https://github.com/ChristianSwift/luci-app-tpac/actions/workflows/ci.yml?query=branch%3Amain) · [ISAPI 开发指南](docs/isapi.md)

在 OpenWrt 上集中管理 **TP-LINK 无线接入点**。通过 LuCI 查看无线拓扑、分配双频 SSID 和 VLAN、管理 AP 分组，并根据测量数据调整信道与发射功率。协议核心移植自 [janlay/tpac](https://github.com/janlay/tpac)。

**main · 0.4 开发预览**　[选择安装包](#测试和发布) · [分组与调优指南](docs/operations.md) · [设备兼容性](docs/radio.md) · [开发计划](docs/0.4.0-plan.md)

[![TPAC 概览，显示无线拓扑、频段分布、信号质量、AP 负载和最近事件](docs/screenshots/overview.png)](docs/screenshots/overview.png)

| 无线配置与一键调优 | 无线规划与双频覆盖预测 |
| :---: | :---: |
| [![按 AP 分配网络、绑定 VLAN，在同页启动调优](docs/screenshots/wireless.png)](docs/screenshots/wireless.png) | [![Floorplan 示例住宅的 5 GHz 覆盖预测](docs/screenshots/floorplan.png)](docs/screenshots/floorplan.png) |

| Vantage 仪表盘 | 日志与任务记录 |
| :---: | :---: |
| [![Vantage 四列无线控制器卡片](docs/screenshots/dashboard.png)](docs/screenshots/dashboard.png) | [![在日志中筛选任务，按时间查看执行结果](docs/screenshots/tasks.png)](docs/screenshots/tasks.png) |

截图来自 OpenWrt 24.10.8 实机，使用 Vantage 主题，网络地址已脱敏。户型图采用扩展内置的示例住宅，颜色表示预测信号。点击图片可放大。

## 0.4 使用入口

在 **服务 → TPAC** 中打开以下页面。

| 页面 | 常用操作 |
| --- | --- |
| 概览 | 查看接入点、SSID 和在线终端的关系，按 AP 筛选信号与负载 |
| 无线配置 | 设置双频合一或独立 SSID、密码和 VLAN，指定使用该配置的 AP。在下方的「无线调优」启动一键调优或打开户型图 |
| 接入点 | 收养、设置别名、查看能力档案。进入「AP 分组」管理模板、继承和单台例外 |
| 客户端 | 查看关联会话、地址来源、信号和连接历史，固定 IPv4 或导出脱敏记录 |
| 日志 | 在「任务记录」中查看进度和结果，按任务状态确认、取消、重试或预览回退 |
| 设置 | 管理 DHCP 发现、指示灯计划、本地设备识别和 ISAPI |

**AP 自动选频**　在接入点的无线管理中按频段启用。支持的 AP 自行检查和选择信道，无需常驻无线终端。控制器显示实际信道。

**一键调优** 只处理确认空闲且具备有效依据的射频。控制器逐次计算并核对 AP 回报，保留手动锁定项。缺少测量或没有可用调整时保留当前设置。定时重算默认只给建议。配对双频探针后，可在维护时段开启[无人值守调优](docs/rf-survey.md)。控制器要等到三轮测量给出相同建议才会试用，双频连通性复核未通过时自动回退。

**无线观测与接入**　展开「无线调优 → 高级设置」可看邻居信号、信道占用率和采样来源。缺少原生上报时可用 [Linux 或 macOS 探针](tools/rf-probe/README.md)。另见[保活与离线接管](docs/ap-maintenance.md)、[按会话下线](docs/client-disconnect.md)和[编码、槽位与 MAC 准入](docs/wireless-services.md)。

**[无线规划](https://github.com/ChristianSwift/luci-app-tpac-floorplan/blob/main/docs/usage.md)** 随 Full 套装提供。导入 PNG、JPEG 或 PDF 后标定比例，绘制或修正墙体、选择材质、摆放 AP，再对比两个频段的覆盖。图纸默认保存在浏览器，只有明确同步后控制器才会收到所选规划数据。虚拟 AP 不会进入下发队列。

[简体中文包](https://github.com/ChristianSwift/luci-i18n-tpac-zh-cn) · [Vantage 扩展](https://github.com/ChristianSwift/luci-app-tpac-vantage-dashboard) · [无线高级设置](docs/wireless-advanced.md) · [开发文档](开发文档.md) · [致谢与许可](#致谢与许可)

## 射频管理

打开 **服务 → TPAC → 接入点 → 无线管理**。每个频段一张卡片，点 **AP 回报** 对照配置和运行值。支持射频试用的设备可在修改参数后预览差异、保存模板或开始试用。请从有线连接操作。进入确认阶段后，实测网络并在 **120 秒内** 保留设置，超时将自动恢复。

**找不到 2.4 GHz 网络时**，先检查同频段其他 SSID。刚下发配置后在一分钟内间隔复扫，分别核实关联、DHCP 和网关。若仍找不到且另一频段正常，点 **重建 SSID**，核对影响范围后再确认。目标频段会短暂断开。

[兼容范围、排查步骤与原厂协议依据](docs/radio.md) · [射频接口与事务状态](docs/isapi.md#单-ap-射频管理)

## 客户端在线状态

从控制器 0.2.0-2 开始，AP 长时间不再上报终端时，控制器可读取本机 Linux 网桥转发表，利用同一桥端口近期收到的源 MAC 流量辅助判断在线状态。仅延续 AP 已上报的会话，不创建新终端或覆盖明确断开事件。多个 VLAN 共用同一地址、非网桥接口或完全静默的设备仍可能无法确认。断开后存在宽限期，使用私有 MAC 切换网络时可能短暂显示两条记录。

## 在客户端页固定 IPv4

从 LuCI 和中文包 0.2.1-1 开始，在 **服务 → TPAC → 客户端** 打开终端详情。输入框默认填入当前 IP，点击右侧 **固定** 即可绑定，也可先填写同一子网内的可用 IPv4 地址。已固定时按钮显示 **取消固定**，修改地址后变为 **更新**。操作会立即提交 DHCP 配置。若当前会话已有待应用的 DHCP 修改，请先在 LuCI 中处理。

LuCI 0.2.2-1 起，客户端详情侧栏在页面可见时每 3 秒查询一次实际 IP 和地址来源。终端取得新地址后无需重新打开侧栏。已固定的地址和正在编辑的内容会保留。

悬停、聚焦或轻触 MAC 旁的圆圈感叹号可查看私有地址提示。固定 IP 依赖稳定的 MAC。可在可信网络使用固定私有地址或关闭该网络的地址随机化，重连后核对绑定。改绑后请让终端续租或重连 Wi-Fi。取消固定后设备可能继续获得原地址。

此功能直接使用 OpenWrt 的 DHCP 静态租约，与设备识别包无关。需要本机提供 DHCPv4 服务，账号同时具备 TPAC 和 DHCP 写权限。按 MAC 绑定，使用随机 MAC 的终端更换地址后需重新绑定。保存前检查本机静态租约和活动租约，无法检测所有手工配置地址的设备。共用多个 MAC 或带特殊匹配条件的记录请到 **网络 → DHCP/DNS** 管理。

## 本地设备识别

[识别包独立仓库](https://github.com/ChristianSwift/tpac-device-identification) 维护代码、规则和数据库。主项目按[组件清单](components.lock.json)固定源码并验证兼容性。

[查看主分支构建](https://github.com/ChristianSwift/luci-app-tpac/actions/workflows/ci.yml?query=branch%3Amain) · [识别依据、隐私与资源实测](docs/device-identification.md) · [ISAPI 接口](docs/isapi.md#本地设备识别)

在 **服务 → TPAC → 客户端** 中按名称、IP、MAC、品牌或型号搜索，按接入点、频段、SSID、VLAN、品牌和类型筛选。打开一行即可查看网络信息、逐字段识别依据和连接历史，可单独修正名称、品牌、型号和类型，或恢复自动识别。接入点页增加只读能力档案，显示型号和固件的匹配范围。

| 客户端列表与详情 | Vantage 设备分布 |
| :---: | :---: |
| [![查看客户端地址、关联的 AP 与信号](docs/screenshots/identity.png)](docs/screenshots/identity.png) | [![按品牌和类型统计在线终端](docs/screenshots/distribution.png)](docs/screenshots/distribution.png) |

左图为客户端详情，右图为 Vantage 满宽卡片中的设备分布。

识别引擎、数据库、采集脚本和图标都在 **独立可选包 `tpac-device-identification`** 中。安装新版控制器与 LuCI 后再按需加装。默认使用本地数据，mDNS、SSDP 和每周联网更新均默认关闭。未装、停用或识别失败时仍可查看基础客户端信息、收养 AP 和下发配置。

## 功能

- 按 AP 型号从官方规格书读取产品图，离线时显示本地示意图
- 每个无线配置都有「常规」与「高级」选项卡，支持按 SSID 设置隔离、最大客户端数、认证、组密钥更新及带宽控制
- 可选择自动绑定所有已收养及未来新收养的 AP
- 发现并收养 TP-LINK AP（伪装 AC：`TL-R470GP-AC`，UDP 5246）
- Wi-Fi profile CRUD、导入/导出、下发到 AP
- AP、SSID 和客户端状态
- **服务 → TPAC → 日志** 可按客户端、接入点、配置、任务记录或异常筛选日志，支持搜索 AP 别名、SSID 和 MAC。每页 25 条，首页每 15 秒刷新。概览显示最近 5 条，点击「查看全部」打开日志。
- LED、重启、恢复出厂、国家码
- 固件检查与实验性上传
- OpenWrt DHCP 深度集成：写入 `/etc/config/dhcp` 的 `dhcp_option` `138,<AC_IP>` 与 `60,TP-LINK`，支持按客户端标签筛选
- [ISAPI V1](docs/isapi.md) 提供 HTTP JSON 接口，默认监听 `127.0.0.1:8746`
- 本仓库**不包含** Home Assistant 集成本体（后期可直连 ISAPI）

## 仓库结构

```text
luci-app-tpac/          # 本地 feed / git root
├── 开发文档.md
├── LICENSE             # GPL-3.0
├── README.md
├── docs/isapi.md
├── tpac/               # 守护进程包
├── components.lock.json  # 独立组件版本、提交和源码摘要
└── luci-app-tpac/        # LuCI 包和共用拓扑组件
```

## 依赖

| 包 | 依赖 |
|----|------|
| `tpac` | `python3`, `python3-cryptography`, `dnsmasq` |
| `tpac-device-identification` | `tpac` 0.2.0-1 或更新版本、`ca-bundle` |
| `luci-app-tpac` | `luci-base`, `tpac`, `rpcd`, `curl` |

目标偏 x86_64 / 较新 ARM（`python3-cryptography` 体积较大）。勿与硬件 AC 并存；保证 UDP 5246 空闲。

## 编入 OpenWrt（feed）

在 OpenWrt 构建树中把本目录加为 feed（示例）：

```bash
# feeds.conf 或 feeds.conf.default
src-link tpac /path/to/luci-app-tpac
src-link tpacid /path/to/tpac-device-identification

src-link tpacdash /path/to/luci-app-tpac-vantage-dashboard
src-link tpacplan /path/to/luci-app-tpac-floorplan

./scripts/feeds update tpac tpacid tpacdash tpacplan
./scripts/feeds install tpac luci-app-tpac tpac-device-identification luci-app-tpac-vantage-dashboard luci-app-tpac-floorplan
make menuconfig   # Network -> tpac ; LuCI -> luci-app-tpac
make package/tpac/compile package/luci-app-tpac/compile V=s
# 选装
make package/tpac-device-identification/compile package/luci-app-tpac-vantage-dashboard/compile package/luci-app-tpac-floorplan/compile V=s
```

也可将本仓库放入 `package/` 下作为本地包源。

## 路由器上使用

```bash
opkg install tpac luci-app-tpac
uci set tpac.main.enabled=1
uci set tpac.main.interface=br-lan
uci set tpac.main.dhcp_assist=1
uci add_list tpac.main.dhcp_network=lan
uci commit tpac
/etc/init.d/tpac enable
/etc/init.d/tpac start
```

LuCI：`服务 → TPAC`（总览/收养、Profiles、AP、客户端、设置）。

在「设置 → DHCP 控制器发现」中打开「仅向 TP-LINK AP 下发」并保存应用，或设置 `dhcp_scope=tag`。默认关闭（`network`），保留原有整池下发行为。关闭「下发控制器地址」会撤销 TPAC 添加的规则。启用后在客户端下一次 DHCP 请求时生效。

标签模式仅对选定 DHCP 网络中同时满足以下条件的请求返回 138（控制器 IPv4 地址）和 60（TP-LINK），不改变地址分配或其他 DHCP 参数。

- 选项 60 的内容与 `TP-LINK` 完全一致。
- 选项 55 的请求列表包含 138。

识别规则来自已验证设备的 DHCP 报文。其他固件可能没有这些特征。客户端可自行声明这两个字段，不能据此鉴权。标签模式固定使用 TP-LINK，切回整池后恢复自定义厂商标识。

`/usr/libexec/tpac-dhcp-sync` 只维护记录在 `/etc/tpac/dhcp-managed.json` 的选项和匹配规则。与手动选项或同名标签冲突时停止同步并保留原配置，请检查同步状态。停服务时由 `dhcp_cleanup` 控制清理，手动清理只撤销已托管项。

状态与密钥目录：`/etc/tpac/`（权限 0700；含密码的 profile / state 为 0600）。

## 管理无线配置的接入点

「无线配置」页置顶默认配置。主网络和访客网络各有 2.4 GHz、5 GHz 两个频段。升级时仅将未改动的 `TPAC_Guest_2.4G` 模板移到访客配置，保留禁用状态和 VLAN 4084。已自定义的旧网络留在原处，已删除的访客配置不会重建。

卡片右上角的开关可以停用整组无线网络，再次打开时只恢复上次启用的部分。首次启用模板时选择需要的网络并设置密码。单独调整某个频段可用「高级 → 常规」。停用会断开相应的客户端，保留密码、VLAN 和 AP 分配。

在「无线配置」里选择自定义配置的「管理 AP」，勾选需要广播该配置的 AP，取消勾选可移除关联。点「保存并应用」只提交本次增删。配置卡显示关联数量和设备名称，默认配置始终保留。全部禁用的配置可以关联，但不会广播。离线 AP 会在下次接入时应用配置。修改 WiFi 后，保存会同步到使用该配置的 AP。

控制器在保存前检查所选 AP。TPAC 按频段分配 WLAN，最多 8 个，容量未知时沿用 7 个。禁用的网络不占槽位。一个频段里不能重复分配同名 SSID。若检查失败，本次批量选择不写入。保存成功表示接收了请求，各 AP 的实际下发结果请在「接入点」中查看。

新接口 `POST /ISAPI/TPAC/V1/profile_members` 对应 ubus 的 `tpac profile_members`。参数 `name` 为自定义配置名，`add` 和 `remove` 为 AP 标识数组。两者不可交叉，重复提交同一变更不会再次下发。返回的 `members` 为关联列表，`results` 为本轮有变化的 AP 状态。旧接口 `assign_profiles` 仍用于替换一台 AP 的完整配置列表。

## ISAPI

[ISAPI V1 开发指南](docs/isapi.md) 包含鉴权、接口参数、错误处理和调用示例。在路由器上运行以下命令可检查服务状态。

```bash
curl -s http://127.0.0.1:8746/ISAPI/TPAC/V1/status
```

非 loopback 绑定（例如 `0.0.0.0`）时必须配置 `tpac.main.isapi_token`，否则 `tpacd` 拒绝启动。

## 接入点与别名

在 **服务 → TPAC → 接入点** 点击设备名称旁的铅笔。别名最多 32 个可显示字符，留空保存可恢复默认名称。控制器按设备标识保存别名，重启、重连或 IP 变化时保留，忘记设备时移除。改名不下发无线配置。概览、客户端、事件和无线配置分配优先显示别名，产品图仍按真实型号匹配。

接入点卡片按频段归并 SSID，每行显示对应 VLAN 和终端数。通过卡片内的选项卡切换到有线网口、设备维护和固件。页面每 10 秒刷新已列出的 AP 状态，保留网口编辑草稿。

## 无线拓扑和 Vantage 仪表盘

**服务 → TPAC → 概览** 内置无线拓扑、频段分布、信号质量和 AP 负载，使用其他主题也能查看。拓扑按频段列出 SSID 和 VLAN。发现新 AP 时，页面会在拓扑上方显示收养入口。移除设备请进入 **接入点 → 设备维护**。旧的无线拓扑链接仍可打开概览。若升级前已安装仪表盘扩展，请同时升级两个 LuCI 包。

使用 Vantage 1.4.1 时，安装 `luci-app-tpac-vantage-dashboard` 后，在 **仪表盘 → 自定义 → 无线控制器** 中启用卡片。登录后的默认首页和「仪表盘」菜单均会自动显示图表。首次安装扩展后若原标签页只显示摘要，请在新标签页打开 LuCI，让它重新扫描预加载模块。

- 在 Vantage 中调整卡片宽度时，1 列仅显示无线拓扑，2 或 3 列增加信号质量，4 列再显示频段分布和 AP 负载。启用识别包后，满宽卡片可切换到设备分布，点击分类进入筛选后的在线客户端列表。点击「展开」返回 TPAC 概览。
- 拓扑按控制器、AP、频段展示。连线动画表示管理连接和频段分配状态，不代表实际流量或无线信号强度。点击「管理」定位对应 AP。无法取得产品图时使用本地图形。
- 频段环形图和信号条形图统计在线 AP 的客户端，按 MAC 去重。点击负载行或选择 AP 可筛选这两张图。没有上报的值单列，离线 AP 不计入客户端。
- 信号质量按 RSSI 分为优秀（≥ −55 dBm）、良好（−67 至 −56）、一般（−75 至 −68）和弱（< −75）。这是界面分档，实际吞吐量还受信道和终端影响。
- AP 负载按连接数降序排列，条长相对于当前客户端最多的 AP，颜色表示频段。它不测量 CPU 占用或信道利用率。

图表每 10 秒刷新一次。Vantage 内可切回原生八项摘要。图表使用现有 TPAC 读取权限，不修改主题文件，不扩展摘要 ACL。没有设备读取权限或插件接口不可用时保留原生卡片。卸载可选包并重新打开 LuCI 即可恢复。

## 测试和发布

[0.4.0 开发计划](docs/0.4.0-plan.md) 第 7 节说明组件升级及发布门槛。需要 Git、Python 3 及 cryptography、Node.js、GCC、gettext 和 sha256sum。运行 `sh ci/build.sh` 进行联合构建。构建仅从同平台拉取锁定提交，失败或校验不符立即停止。本地构建需使用本项目的 SSH 或 HTTPS origin，并具备组件读取权限。

| 整合包 | 组件 |
| --- | --- |
| Lite | TPAC 核心、主界面、简体中文 |
| Standard | Lite 加设备识别和 Vantage 仪表盘 |
| Full | Standard 加[无线规划](https://github.com/ChristianSwift/luci-app-tpac-floorplan) |

主分支 CI 输出三档 ZIP、六个独立 IPK、components.json 和 SHA256SUMS。完整发布须通过六包检查。各平台独立构建和托管附件。

解压所选套装后，在路由器上进入 IPK 所在目录执行以下命令。

```sh
opkg update
opkg install ./tpac_*.ipk ./luci-app-tpac_*.ipk ./luci-i18n-tpac-zh-cn_*.ipk
# 从旧扩展升级时，先移除旧包以免文件冲突
if opkg list-installed | grep -q '^luci-app-tpac-dashboard - '; then
    opkg remove luci-app-tpac-dashboard
fi
opkg install ./luci-app-tpac-vantage-dashboard_*.ipk  # 可选
opkg install ./tpac-device-identification_*.ipk       # 可选，支持单独安装
opkg install ./luci-app-tpac-floorplan_*.ipk          # Full 可选
ubus call tpac identification_status  # 安装设备识别包后检查
```

升级前备份 `/etc/config/tpac` 和 `/etc/tpac/`，妥善保管其中的密钥与密码。先校验下载包并确保依赖已安装。旧版已安装 Vantage 卡片时一并更新。执行 `opkg remove tpac-device-identification` 可单独卸载识别包，刷新页面后只显示基础功能。管理员修正、历史和已下载的库保留在 `/etc/tpac/identification/`，重装可恢复。

卸载前先结束正在进行的试用，确认回退或保留已经完成。按需卸载已安装的扩展和中文包，然后移除 `luci-app-tpac` 和 `tpac`。射频差异、模板和待恢复事务随控制器状态保存在 `/etc/tpac/tpac-state.json`。卸载控制器不会替 AP 恢复出厂设置。若准备返回 0.2.x，请先在 0.3 系列中恢复两个频段的默认设置并验证连接，旧控制器无法管理射频试用。

从早期手工测试包升级时，若旧进程仍在运行，执行一次 `/etc/init.d/tpac restart`。AP 会短暂重新连接控制器。

## 致谢与许可

感谢 [janlay](https://github.com/janlay) 和 [janlay/tpac](https://github.com/janlay/tpac) 的贡献者开源 TP-LINK AP 软件控制器。上游为 Home Assistant 实现了 AP 发现、CAPWAP/DTLS 会话、收养和无线配置下发，为本项目的 OpenWrt 移植提供了协议基础。

本项目沿用上游协议核心，在 OpenWrt 上通过 `tpacd`、UCI、rpcd 和 LuCI 提供管理界面及 ISAPI。移植所依据的[上游提交 `bd8bc5507`](https://github.com/janlay/tpac/commit/bd8bc55070f711c19e475862bbf3e75a522577d4) 记录在 [UPSTREAM_COMMIT](tpac/UPSTREAM_COMMIT) 中。上游代码版权归原作者及贡献者所有，本项目按 [GPL-3.0](LICENSE) 发布。

## 本地开发

参见[请求链路与本地验证](开发文档.md#4-isapi-v1-开发与调试)。

### 旧款 AP 的配置确认

部分旧款固件使用不同的射频格式。控制器只初始化每个射频一次。2.4 GHz 默认使用信道 1、802.11b/g/n、20 MHz，5 GHz 默认使用信道 36、802.11a/n/ac、80 MHz。5 GHz 开启 11ac 时额外下发相应的速率参数。已验证并保存的射频配置会覆盖这些默认值。实测吞吐量取决于信道干扰、客户端和距离。

在「无线配置」中新建或编辑配置。开启「双频合一」时两个频段共用 SSID、密码和 VLAN，终端自己选择频段。关闭后分别填写 SSID，可点击每行的编辑按钮独立修改名称或密码。编辑已有配置时留空保留原密码和 VLAN，合并两个设置不同的频段时须明确指定共同值。

控制器按 AP 型号、硬件和固件选择主网络的槽位。不同固件的主网络槽位可能不同，无需手动指定。其余网络在各自频段内分配空闲位置。已有双频配置可以直接编辑，不需要重新绑定 AP。内置配置和复杂的多网络配置不会被双频编辑器覆盖。

控制器重连时会核对 AP 上报的无线网络列表（厂商字段 30）和 16 字节配置标识（字段 65），在 AP 请求切换到活动控制器（字段 64）后应答。两个条件都匹配且没有待恢复的试用时复用现有配置，再核对开启频段的模式、信道和在用 WLAN 清单。现场回报周期约 30 秒。客户端可能短暂重连。

在「无线配置」列表中点「编辑 2.4 GHz」或「编辑 5 GHz」，可单独修改该频段的 SSID 或密码。密码留空时保留原值。保存会向所有使用该配置的 AP 下发变更。若提示接入点正在配置，请等待完成后重试。

支持增量更新的 AP 在线、两个主 WLAN 槽位保持不变时，控制器复用当前管理连接，只删除并重建有变化的 WLAN。所改频段的客户端可能短暂断线，改名或改密后需要使用新凭据连接。修改共用密码会依次更新两个频段。重复保存相同配置不会下发。控制器收到 WLAN 成功应答和变更射频的新报告后才写入配置标识，并等待 AP 确认写入。

如果双频槽位发生变化、从旧版升级，或重连时设备清单或标识不匹配，控制器通知 AP 重新配置，依次创建 2.4 GHz 和 5 GHz 的 WLAN。全部 WLAN 创建成功且实测模式和信道均符合预期后，才写入新标识。标识是本控制器根据配置生成的版本值，只用于变更检测。切换控制器或更改槽位时请预留断线时间。验证失败会显示错误，不会自动重启 AP。手动「重启」仍可执行保留配置的整机重启。

接入点确认下发与客户端上线分别记录。旧版关联应答需回传客户端请求中的附加数据，收到匹配的站点报告后才记录连接。可使用无线客户端先后连接两个名称，核对实际信道、DHCP 地址和网关连通性。

## 无线与有线 VLAN

- 在「无线配置 → 绑定 VLAN」按 SSID 设定 VID，使用该配置的所有 AP 同步生效。同一配置内同名双频共用 VID，两个不同名称可分别设置。绑定操作保留密码、加密、隐藏、启用状态与 AP 分配。新建表单中的 VLAN 同时用于两个频段，更新时留空保留原槽位的值。
- 在「接入点 → 有线网口 VLAN」设置正面 LAN 1–4。填写 1–4094，0 或清空表示不打标签。点击「清空输入」仅清空表单，必须应用并确认才下发。四口整组替换，首次设置前请核实全部端口。TPAC 不会读取 AP 原配值或在升级时自动接管端口。
- 网口写入仅对通过型号及固件匹配的设备开放，请先核对接入点的能力档案。依据 TL-AC100 V4 1.4.3 的有线 VLAN 编码和该 AP 的在线更新处理，使用 CAPWAP Configuration Update 的元素 37、子类型 0x43，LAN 1–4 依次为四个大端 16 位值。全零触发复位。只有匹配请求且结果码为 0 才保存。历史值表示最后一次确认，不是实时读回。仅对已在 TPAC 确认过网口配置的同型号设备，控制器会在重新入网的 Configure Response 中携带原四口设置，尝试恢复端口配置。样机重连期间 LAN 1 曾短暂回到默认网络约 4 秒，不能保证持续隔离。未接管的设备不下发此字段。上联口和直通口不参与绑定。

### 接入 OpenWrt

例如保留现有管理网络不打标签，另用 VLAN 208 承载业务。将 AP 所在端口、交换机到虚拟化宿主机的端口和虚拟交换机到 OpenWrt LAN 网卡的路径都设为允许带标签的 208。保持原有管理 PVID、无标签成员及 WAN 不变。管理 VLAN 在交换机上为无标签时，给 SSID 填同一 VID 并不会建立双向带标签通路。

在「网络 → 接口 → 设备」按实际拓扑设置 802.1Q 设备（如 br-lan.208）。已启用桥 VLAN 过滤时，先核实 LAN 端口及本机的 VLAN 成员关系。新建独立接口，例如 192.168.208.1/24，确认不与现有网络重叠。如果由 OpenWrt 路由，配置该接口的 DHCP、独立防火墙区域和需要的 DNS、DHCP 及到 WAN 的转发。若有上游网关提供服务，避免同时启用第二个 DHCP。TPAC 只展示 /proc/net/vlan/config 的本机接口，不改交换机、网桥、DHCP 地址池或防火墙。

先绑定测试 SSID，再单独验证 LAN 1。客户端重新申请 DHCP 后应取得业务网段地址，并能访问授权网关。核对管理网段没有意外通路、未修改网口仍在原网段。若只有 AP 下发确认而无租约，分别核对上行标签、回程标签及 DHCP。恢复时将对应 VID 改回原值。

写接口为 ubus tpac 的 profile_vlans（name 和以 WLAN 槽位为键的 vlans 对象）及 port_vlans（identity 和四个整数的 vlans 数组）。使用 aps 查询 assigned_vlans、port_vlan_supported、port_vlan_status、port_vlans 和 vlan_devices。

## 无线客户端 IPv4

「客户端」卡片显示 IP、来源（AP、DHCP 或 ARP）及所属 VLAN。控制器优先使用 AP 的有效地址。旧 AP 没有上报地址时，按无线客户端 MAC 和对应网络查询 OpenWrt 的 /tmp/dhcp.leases，必要时读取 /proc/net/arp 中同一接口的完整邻居记录。过期租约、跨网段地址和无法区分的多地址不会用于补全。每次查询重新读取地址，不写入历史状态，也不把纯有线客户端加入无线列表。

网段来自 netifd。无标签网络匹配控制器所在设备，有标签网络匹配带 VLAN 后缀的设备（例如 br-lan.208），或由宿主机处理标签的独立接口（逻辑接口名 lan208，设备可为 eth2）。没有对应本地网段的外部网关仍依赖 AP 上报。/clients 和 /aps 的无线客户端记录增加 vlan 和 ip_source，无法确定时返回 null。

### 客户端档案与刷新

客户端侧栏增加在线状态、AP、SSID、VLAN、频段、信号、时长及连接历史刷新，保留编辑框。DHCP 绑定独立于识别包。安装新版识别包后，可在设备档案中为同一终端的不同 MAC 填写相同的专属名称，合并查看历史。不会根据相似名称或私有地址自动合并。详见[实测范围与限制](docs/device-identification.md#023-开发版验证范围)。
