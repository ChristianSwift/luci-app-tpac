# TPAC 0.4 多 AP 管理与调优

本页对应 main 分支的 0.4 开发预览。分组在「接入点」，调优和户型图在「无线配置」，指示灯计划在「设置」，任务记录在「日志」。安装时至少需要同版 `tpac`、`luci-app-tpac` 和匹配的中文包。设备识别、Vantage 仪表盘、无线规划均可选。

## 先在一台 AP 上试用

1. 打开「接入点 → AP 分组」，勾选设备后新建分组。若只想整理成员，点「仅保存，不下发」。同一台 AP 同时只属于一个组。
2. 打开「无线配置 → 管理 AP → 分组绑定」，选择需要广播该网络的组，用「单台例外」排除个别设备。原有的默认网络和全局自动绑定仍然受保护。
3. 在预览中展开「生效值与来源」，核对成员、频段、SSID、VLAN 和客户端影响。单台设置优先，其次为分组、型号模板、全局默认。指定固件的模板优先于通用型号模板。删掉字段恢复继承，`false`、`0` 和射频字段的 `"default"` 分别表示显式关闭、零值、AP 默认值。
4. 选一台在线 AP 开始试点。射频试用经 AP 回报核对后有 120 秒确认期。请实测两个频段关联、DHCP、网关及涉及的 VLAN，确认后再继续。控制器收到确认报文不能证明终端已能上网。老款 AP 重新连接时 LAN 1 可能短暂回到默认 VLAN。
5. 「日志 → 任务记录」显示逐台进度、恢复结果和日志入口。未确认的射频变更会回退。取消正在执行的任务时，只恢复当前 AP 上已改变的项目。此前完成的 AP 可逐台预览撤销。重试重新读取当前设置。变更回退不删除已保存的组策略。
6. 若控制器在执行中重启，先核对设备状态。未决的射频事务由原有恢复流程接管。确认设备和业务已恢复后，在任务中解除该台的恢复锁。不要直接重发旧请求。

收养前可选分组，也可以按唯一型号匹配。分组的「首次收养」中有两个独立开关，默认关闭。

- 启用无线绑定后，首次收养只合并已验证的配置。预览会列出 SSID 和 VLAN。未知型号、多重匹配、曾被移除的设备需人工复核。
- 启用分组指示灯后，等待首次 WLAN 确认、AP 连接及灯态回报，在五分钟内尝试一次。仅当分组直接指定了灯态才会生效。手动设置、本机定时、指示灯联动和当前分组计划优先。失去控制器会话、超时、出现冲突或未收到确认时保留待复核提示。重启控制器不会重放命令。
- 进入「接入点 → AP 分组 → 复核设置」，可单独预览该 AP 的剩余差异。射频变更仍需试用和确认。

「设置 → 指示灯计划」按控制器本地时间执行，支持跨午夜。展开「指示灯计划」或「升级与回退检查」时，每 10 秒刷新一次。页面隐藏或两项都收起时停止查询。每条计划分别记录每台 AP 的最近结果、上次应用成功和恢复时间。命中更高优先级的规则会单独标注。时钟未同步时暂停，保留已知的成功时间。AP 确认试用值后开始计时，30 秒后请求恢复。日志中的「指示灯试用」在 AP 确认恢复后显示「已恢复」，并列出试用前、试用期间和恢复后的状态。若部分 AP 恢复失败，请逐台检查任务结果。

## 从 0.3 升级和回退

升级前，完成所有射频试用并核对 AP 实际状态。备份 `/etc/config/tpac` 和整个 `/etc/tpac/`，记录软件包版本。备份内含密钥与无线密码，请单独保管。在浏览器保存的户型图需从「无线规划」另行导出。

1. 成套更新控制器、LuCI 和语言包。AP 重新连接后，核对收养状态、无线配置、网口 VLAN、LED 及两频段的运行值。旧配置不会主动启用自动调优。
2. 如需退回 0.3，请先结束任务、解除已核实的恢复锁并暂停计划。**在启动旧控制器前，另存一份当前的 0.4 数据**。旧控制器首次保存时会丢弃不认识的 `operations_v1`，包括分组、调优策略、任务记录和控制器上的规划副本。
3. 停止 TPAC，移除无线规划扩展，恢复相互匹配的旧版软件包和升级前的配置，再启动控制器。重新确认关联、DHCP、网关和 VLAN。若需回到 0.4，使用匹配的 0.4 备份。避免用旧快照覆盖期间新增的配置。

「设置 → 升级与回退检查」会列出配置数量、待完成的操作与旧版不支持的字段。也可以从新版本源码对备份进行只读检查。命令参数为同时含有 `tpac-profiles.json` 和 `tpac-state.json` 的目录。

```sh
python3 -B tpac/files/usr/lib/tpac/migration.py /path/to/backup/etc/tpac
```

退出码 0 表示未发现已知字段冲突，1 表示需要复核，2 表示无法读取。`review` 中的 `encoding`、`admission` 分别表示 GBK 和 MAC 准入（含停用后保留的名单），`slot8` 表示 0.3.1 不支持的第 8 个槽位，`local_channel` 表示 AP 本地自动选频。`pending` 指示未完成试用、恢复锁、任务或活动计划。`rewrite_required` 提示旧测试版保存了 0.3 无法解析的显式默认值。预检不会改写文件，也不会输出密码、MAC 名单或会话标识。任何情况下仍应成套备份和恢复。

自 `0.4.0~alpha1-22` 起，UTF-8 且未设置准入名单的默认配置按旧格式落盘。早期加入编码和准入字段的测试版本，即使未启用功能也可能无法让 0.3 直接读取。已启用的扩展字段保留原值。旧版对无法表达的准入规则应当拒绝加载。

两个平台的构建都运行 `python3 -B tests/verify_upgrade.py`，需检出本站 `v0.3.1`、`v0.3.4` 标签。测试在临时目录用各版源码生成双频、访客 VLAN、网口、别名和射频配置，分别用独立进程检查首次升级、零下发预览、保存、旧版回读及 0.4 快照恢复。另测扩展配置的预检、保留和旧版拒绝加载。测试使用模拟 AP，不会对在线路由器降级。

## ISAPI V1

以下路由相对于 [ISAPI 根路径](isapi.md#快速接入)。示例中的设备 ID 为虚构数据。分组、模板、策略与计划的配置写请求使用从 `GET /operations` 取得的整数 `revision`。名称可用中文，分组、模板和计划 ID 使用 1 至 48 个 ASCII 字母、数字、下划线或短横线，以字母或数字开头。AP 以控制器返回的 `identity` 为准。

| 方法和路径 | 请求与返回 |
| --- | --- |
| `GET /operations` | `schema=1`，含配置、版本、设备能力与来源、时钟、计划、审计摘要、暂停标志和最近 12 个任务 |
| `GET /{kind}`、`GET /{kind}/{id}` | `kind` 取 `groups`、`templates`、`overrides`、`defaults` 或 `schedules`，返回 `revision` 和 `items` |
| `POST /{kind}`、`PUT /{kind}/{id}`、`DELETE /{kind}/{id}` | 创建、替换或删除的**预览**。提交 `revision`、完整 `value`，新建可带 `id`。删除带成员的分组须显式传 `detach:true`，先移除关联计划 |
| `POST /templates/copy` | 传 `identity,name,fields`，如 `"fields":{"2":["width","power"]}`。可带 `firmware:true`。只返回草稿，不复制口令或恢复信息 |
| `POST /adopt/preview` | 传 `identity` 和可选 `group`，查看首次绑定及 `deferred`。使用相同参数和返回的 `preview` 调用 `POST /adopt` |
| `POST /plans/preview` | 可含多项 `changes` 和 `targets`。仅预览，最多 64 台。无编辑且无目标时查看全体。编辑时自动纳入受影响成员 |
| `POST /plans/save` | 传 `{"preview":"预览 ID"}`，仅保存意图。已启用计划会按新时间和成员关系运行 |
| `POST /jobs` | 传 `preview,key,pilot`，保存并执行，`key` 为客户端生成的幂等键，`pilot` 为可执行 AP 的身份。重复请求在保留期内返回原任务 |
| `GET /jobs`、`GET /jobs/{id}` | 查看队列或单个任务，`current` 为当前 AP，`index` 为当前步骤，`remaining` 为试用剩余秒数 |
| `POST /jobs/{id}/confirm`、`/continue`、`/cancel` | 传当前 `identity,index`。确认与继续还要提供 `checked:true`。确认单步和准许继续执行其他 AP 分开处理 |
| `POST /jobs/{id}/retry`、`/rollback` | 提交 `revision` 与可选 `targets`，返回新的预览。仅重试失败或跳过的设备，撤销只接受未被覆盖的成功项 |
| `POST /jobs/{id}/acknowledge` | 仅在人工确认恢复后传 `identity,checked:true`，要求 AP 在线且没有未完成事务 |
| `POST /schedules/preview` | 传 `revision,schedule,targets`，返回临时试用预览。正式计划用 `ap` 或 `group` 之一，星期一为 0，星期日为 6 |
| `GET /radio/measurements`、`GET /radio/capabilities` | 逐台列出来源、方向、窗口、观测时间、有效期和各字段的本地、上传、解析、实测状态。缺值为未知 |
| `POST /radio/measurements` | 导入单台、单频段的完整测量窗口。同一份样本重复导入无副作用，旧样本不能覆盖新样本 |
| `GET /radio/policies/{identity}`、`PUT /radio/policies/{identity}` | 查询单台和合并后的自动策略，替换单台 `policies` 的预览 |
| `POST /optimization/preview` | 传 `revision,targets`，仅读取已保存的策略并求解。通过相同的试点任务流程执行。每次试用后重新测量并计算剩余方案。单次[旧 AP 兼容试用](mobility-evidence.md#如何使用估算)另传 `{"automatic":true,"compatibility":true,"number":1}`，仅限单台目标，使用已启用的图纸时需传 `floorplan` |
| `GET /optimization/history`、`POST /optimization/pause` | 查看最近 12 轮定时建议，或提交 `{"paused":true}` 暂停新增调优操作。回退仍会执行 |

预览返回 `id,expires,counts,rows`。每行的 `state` 取 `ready`、`unchanged`、`offline`、`unsupported` 或 `conflict`。服务端最多保留 16 次预览，最长有效期 300 秒，测量到期时可能更短。配置、能力、成员或相关测量变化后需重新预览。确认任务前保留同一幂等键，遇到网络超时先查询状态。

下例保存后仍需显式执行。组内 AP 绑定一项访客网络，夜间计划初始关闭，2.4 GHz 只自动计算信道。

```json
{
  "revision": 0,
  "changes": [
    {"kind":"groups","id":"west","move":true,"value":{
      "name":"西区","members":["02:00:00:00:00:01"],
      "settings":{"profiles":{"Guest":true},"policies":{
        "1":{"channel":"auto","channels":[1,6,11],"power":"manual","interval":30}
      }}
    }},
    {"kind":"schedules","id":"night","value":{
      "name":"夜间关灯","group":"west","days":[0,1,2,3,4],
      "start":"22:00","stop":"07:00","on":false,"enabled":false
    }}
  ]
}
```

组的 `settings`、模板的 `settings`、`defaults/global` 和单台 `overrides/{identity}` 都支持 `led,profiles,radios,policies`。例如 `"radios":{"2":{"width":40,"power":17}}`。模板另需 `name,model`，可指定 `firmware`。组的 `auto_model` 用于首次收养匹配，`bind_on_adopt` 和 `led_on_adopt` 分别控制首次无线绑定及指示灯，均默认关闭。

## 无图调优与观测

在「无线配置 → 无线调优」点击「一键调优」。请保持页面打开，浏览器会逐台、逐频段请求新的预览，控制器只对确认空闲的射频执行试用。当前任务由控制器核对双频回报及 WLAN 清单，失败时走恢复流程。离开页面会停止发起后续试用。可在「日志 → 任务记录」查看进度。定时重算默认只生成建议。若需关闭浏览器后自动执行，先阅读[实测与无人值守调优](rf-survey.md)。

展开「高级设置」可按分组、AP 或工程版本计算建议。手动开始的射频试用需要在确认期内验证客户端连通性。

信道和功率各自取 `manual` 或 `auto`，可用 `channels`、`powers` 进一步限制候选。支持 `frozen`、`allow_width`、`interval` 和 `maintenance`。重算间隔可选 0、15、30、60、180、360、720 或 1440 分钟，0 表示手动计算。维护时段字段为 `days,start,stop`。`unattended` 默认关闭。开启后仍需经验证的固件、两频段实时探针和三轮一致的实测窗口。自动试用一次只改一个频段的一项信道或功率，不改变带宽。

实测样本请以观察窗口结束时的 Unix 秒替换示例的 `at`。窗口长度单位为秒，`busy`、`load`、`retry` 为百分比，`noise` 与 `rssi` 为 dBm。邻居中可选的 `identity` 只用于已纳管 AP。外部邻居无需上传名称或地址。

```json
{
  "identity":"02:00:00:00:00:01","number":1,"source":"survey",
  "at":1700000000,"window":30,"count":6,"scan_ms":600,
  "neighbors":[{"channel":1,"width":20,"rssi":-63}],
  "busy":{"1":67,"6":19,"11":42},"noise":{"1":-92,"6":-96,"11":-90},
  "coverage":{"points":6,"edge":-62,"uplink":-65,"minimum":-67,"channel":1,"power":20}
}
```

- `number` 为 1 或 2，对应 2.4 和 5 GHz。`source` 取 `survey` 或 `client_probe`。测量保留在内存，5 分钟到期。未提供邻居字段与明确测得空列表含义不同。
- 可选信道取允许范围和已验证组合的交集。优先保留同等代价的原配置。仅有当前信道数据无法推断整个频段。缺少覆盖边缘与上行依据时保持功率不变。
- 四个 5 GHz 主信道 36、40、44、48 位于同一个 80 MHz 频块内。只有显式允许降带宽时才比较较窄的频块。调整信道后先重新测量，再考虑功率。
- 三个互不重叠且建议一致的窗口、6 小时冷却和 24 小时内两次尝试为观察条件。设备回报、独立探测和实测授权均不可由导入样本替代。
- AP 驱动存在本地 ACS 的证据不等于控制器能读取扫描结果。详见[固件核对记录](rrm-firmware.md)。

## 无线规划接口

在「无线规划」新建工程，标定距离，绘制墙体，最后从设备列表放置已收养的 AP。图纸、虚拟 AP、原始测点和方向表留在浏览器中。用「同步」把预测矩阵发给控制器，只有选择了几何同步才发送墙体和真实 AP 的位置。知道几何就有可能推知户型，请按需要选择。

| 方法和路径 | 作用 |
| --- | --- |
| `GET /floorplans` | 获取 `schema,active,storage_error,max_bytes,devices,projects`。每个射频分别列出已配置值、`observed` 回报和候选档位。条目里的 `revision` 是项目版本，最外层的是控制器配置版本 |
| `GET /floorplans/{id}` | 返回 `project`，含 `revision`、更新时间 `updated` 和完整的已同步内容 |
| `PUT /floorplans/{id}` | 新建时用 `revision:0`。替换时带上读取到的项目版本和完整 `value`。返回新版本和项目列表 |
| `DELETE /floorplans/{id}` | 请求体只需项目版本，如 `{"revision":3}`。停止使用该矩阵，保留浏览器工程及 AP 配置 |
| `POST /floorplans/luci/preview` | 传 `{"id":"west","revision":3}` 获取只读建议。没有启动任务所需的预览编号 |
| `POST /optimization/preview` | 传 `{"revision":5,"floorplan":{"id":"west","revision":3},"targets":["02:00:00:00:00:01"]}`。外层版本从 `GET /operations` 取得，目标须属于该图纸。核对建议、证据和受影响设备后再按任务流程试用 |

例如向 `PUT /floorplans/west` 提交以下数据。请先用实际设备的身份、已启用频段、信道、带宽和功率替换示例值。项目版本由控制器分配，可能跳号。遇到版本冲突须重新读取项目，不能覆盖他人修改。

```json
{
  "revision":0,
  "value":{
    "schema":1,"name":"西侧","scheduled":false,
    "matrix":[
      {"identity":"02:00:00:00:00:01","number":1,"channel":1,"width":20,"power":20,
       "points":60,"priority":true,"minimum":-67,"edge":-59,"neighbors":[]}
    ],
    "calibration":[
      {"points":0,"offset":0,"exponent":null},
      {"points":0,"offset":0,"exponent":null}
    ]
  }
}
```

- 最多 8 个项目，合计 192 KiB。单份 `value` 的紧凑 UTF-8 JSON 上限为 48 KiB。每份最多 32 台 AP 和 64 行射频，同一 AP 的每个频段最多一行。正在执行任务时不能编辑项目。
- `minimum` 是目标信号，`edge` 是分配到该 AP 的预测点的第 10 百分位信号，单位 dBm。优先使用重点区时 `priority=true`。没有点时传 `points:0, edge:null`。`neighbors` 仅收同频段其他 AP 的 `identity,rssi`，不包含自己和重复项。`calibration` 依次记录 2.4、5 GHz 的有效点数、偏移量和可空的路径损耗指数。
- 可选 `geometry` 是 1 至 16 层的数组。每层包含 `width,depth,height,scale,environment`、双频楼板损耗 `slab`、至多两对对齐坐标 `anchors`、墙段 `walls`、区域 `zones` 和设备 `aps`。宽深 0.15 至 5000 米，层高 0.3 至 60 米，比例 0.0000001 至 50000，环境索引 0 至 3。所有位置均用该层平面内的米制坐标。
- 每层最多 2000 段墙 `[x,y,x2,y2,材质索引,2.4GHz损耗,5GHz损耗]`，材质索引 0 至 12，损耗范围 0 至 80 dB。最多 128 个矩形 `[类别,x,y,x2,y2]`，从小坐标到大坐标，类别取 `room,target,exclude,block,void`。设备格式为 `[identity,x,y,高度,安装方式,方位角]`，安装方式取 `ceiling` 或 `wall`，方位角 0 至 360 度。矩阵中的每台 AP 在整栋楼恰好放置一次。
- 只有一个项目可设为 `scheduled:true`，用于所含射频的周期重算。未关联的频段继续无图计算。设备配置变化后，旧矩阵无法用于试用。卸载扩展时暂停矩阵参与计算，仍可无图调优。预测结果不会替代上行测量或触发自动写入。


## 客户端诊断

AP 上报的 WLAN 人数与已核实身份的终端数分别展示。重连时若人数已更新而缺少设备明细，请等待新一轮终端信号回报。多个 SSID 同时有人时，控制器不会根据人数把 MAC 分给某个 SSID。详见[重连后核对终端](radio.md#重连后核对终端)。

| 方法和路径 | 用法 |
| --- | --- |
| `GET /clients/{mac}/sessions` | `current` 是当前关联会话或空，`events` 按时间排序。SSID、AP 或频段变化分别标注，未知转移保留为未知 |
| `GET /clients/export` | 查询参数 `format=csv/json`、`masked=1/0`、`mac,ap,ssid,from,to`。时间为 Unix 秒。CSV 文本在 `content` 字段，JSON 数组在 `rows`。默认匿名化设备、AP 和 SSID，移除 IP，防止 CSV 公式执行 |
| `POST /clients/measurements` | 外部逐站监测器上传 `source:"station_monitor",ap,mac,session,at`，普通采样至少提供以下字段中的一项 `bssid,rx_rate_mbps,tx_rate_mbps,rx_bytes,tx_bytes`。方向以 AP 为准。120 秒失效，会话变更、计数重置或 BSSID 不同则重新计数 |
| `POST /clients/{mac}/disconnect` | 传当前 `ap` 和 `session`，按[强制下线指南](client-disconnect.md)核对离开和重连事件。旧会话及不支持的组合禁止发送 |
| `POST /diagnostics` | `{"action":"capabilities","payload":{}}` 查看能力，以下三个动作只校验、模拟或计算，不发出 AP 或计费命令 |

- `admission` 需要 `ssid`，编码 `encoding` 可选 `utf-8` 或 `gbk`。`mode` 取 `off`、`allow` 或 `deny`，名单使用同名 MAC 数组。可附加 `"accounting":{"address":"192.0.2.1","port":1813,"interval":600,"timeout":3,"retries":2}` 计算时间序列。不要提交共享密钥。
- `mobility` 接受 `steering,balancing` 两个布尔值、可选 `mac` 与 `probes` 数组。每个探测点需提供 `ap,radio,mac,at,rssi,busy,retry,load,capacity,reachable`。相同 SSID 仍需校验安全配置、VLAN、余量与可达性。检测近期往返、正在执行的任务和冷却时间。评分只用于比较。
- `calibrate` 的 `rows` 数组每行需提供 `point,device,bssid,band,at,rssi`，可加 `room,reference,holdout`。同地点、频段和 BSSID 的参考与待校终端必须在 30 秒内测得。按测点划分校准和验证集，返回每个终端和频段的 `correction,count,validation,median,p90`。缺少独立验证时误差为空。

LuCI 读取使用 `ubus call tpac operations`、`measurements`、`tuning_history`、`diagnostics`。写动作通过 `ubus call tpac fleet` 提交 `action,payload`。只读 ACL 无权调用 `fleet`。导出和客户端诊断仅使用近期事件，保留上限为 500 条。不要将带可识别地址的导出文件提交到公开仓库。

## 本轮验证边界

| 场景 | 结果 |
| --- | --- |
| 单台 TL-AP1308GI-PoE V2，OpenWrt 24.10.8 | 0.3 系列升级后核对无线配置、AP、VLAN、DHCP 和网络摘要。实测 5 GHz 从 36 试用 44 后回退到 36。2.4 GHz 关联保留，已记录探测时段 57 个响应全部收到 |
| 分组与 LED | 通过 LuCI 新建分组、仅保存、按组计算双频建议。临时指示灯关闭后自动恢复，试验结束清除分组和计划 |
| 客户端 | 在 LuCI 中验证会话、导出、编码、计费事件模拟和独立校准样本。无逐站上报时不显示虚构数据 |
| 无线规划 | 实机核对双频 AP 的放置、矩阵及几何同步、调优跳转和删除测试副本。用同一浏览器的 LuCI 登录名保存并重开本地工程，覆盖亮暗主题、375 至 1440 像素。卸载后菜单消失，无图调优可用，重装后恢复设备清单。住宅覆盖率与跨层损耗只在样例中验证 |
| 多台 AP | 用三台模拟设备验证试点、第二台失败恢复、第三台跳过与有选择的重试。多台实体 AP 仍需联合验收 |
| 当前保留的能力限制 | 见[射频观测](rf-survey.md)、[控制连接](ap-maintenance.md)及[无线接入](wireless-services.md)。测试 AP 未观测到原生全信道占用率上传。主动跨 AP 漫游及均衡仍需多机实测。 |

### 双频试用与自动恢复

在 2.4 GHz 的 VLAN 208 保持一台 Mac 在线，空闲的 5 GHz 从信道 36、20 dBm 试用 44、17 dBm。未点击确认。两次均自动恢复，原有分组和临时覆盖在测试结束后另行核对。自动回退时单台状态为 `rolled_back`，任务为 `paused`，操作员取消时任务为 `cancelled`。

第二次从发起试用计时，8.9 秒收到新值，34.8 秒进入确认期，155.4 秒开始回退，161.8 秒收到原值，188.8 秒核对结束。120 秒从进入确认期起算。AP 的功率是设备回报值，尚未用射频仪表校准。

| 观测窗口 | Mac 到 VLAN 208 网关 | 网关到 Mac |
| --- | ---: | ---: |
| 不改射频，双向对照 | 149 / 149 | 74 / 75 |
| 首次试用，单向探测 | 未测 | 181 / 190 |
| 再次试用，双向探测 | 420 / 421 | 210 / 211 |

表中为响应数与发送数。双向测试时 Mac 每 0.5 秒一次，网关每秒一次。复测两次未响应约发生在第 175.5 秒和第 43 秒，没有连续丢包。管理连接与 2.4 GHz 会话均保留。短时测试不足以确定孤立丢包的原因或承诺切换时无业务损失。

### 无线规划与 AC 功率联调

在同一台 AP 上把 5 GHz 暂调至 17 dBm。没有测量数据和图纸时，AC 保持原值。随后在示例平面图上放置实际 AP，将 5 GHz 覆盖目标设为 −77 dBm，并同步 1,400 个采样点的统计结果。AC 按预测的边缘信号 −79.1 dBm 提议将功率调至 20 dBm，预计边缘信号为 −76.1 dBm。信道 36、80 MHz 带宽以及整个 2.4 GHz 频段保持原值。

两次试用均在 AP 回报新值后，用 Mac 分别连接 5 GHz 和 2.4 GHz 的 VLAN 208，核对 DHCP、网关响应与公网 HTTPS，再确认试用。删除临时工程和策略后检查配置。这里验证的是从规划、建议到设备确认的流程，边缘信号来自示例图预测，现场没有对这些点逐一测量。

### 单台 AP 的局域网对照

TL-AP1308GI-PoE V2，固件 1.0.2 Build 20180831 Rel.15，AP 回报 20 dBm。固定位置的 Mac 从无线接口连接 OpenWrt LAN 侧的 iperf3 服务端。上下行各测三次，每次单 TCP 流 8 秒。表中是接收侧吞吐中位数。并行每 300 毫秒探测一次网关，时延为负载期间平均值。2.4 GHz 逐次试用 6、11 后均退回信道 1。

| 频段、信道、带宽 | 上传 Mbps | 下载 Mbps | 网关收到响应 / 已发送 | 平均时延 ms |
| --- | ---: | ---: | ---: | ---: |
| 2.4 GHz · 1 · 20 MHz | 16.59 | 24.63 | 173 / 175 | 37.98 |
| 2.4 GHz · 6 · 20 MHz | 9.67 | 29.34 | 177 / 178 | 112.06 |
| 2.4 GHz · 11 · 20 MHz | 8.34 | 10.61 | 178 / 178 | 67.95 |
| 5 GHz · 36 · 80 MHz | 213.55 | 218.09 | 172 / 172 | 31.56 |

本轮信道 6 下载较快，信道 1 上传较快且平均时延较低。不同时间的短时结果受周围无线业务影响，不能据此推断信道占用率或另一处现场的最佳信道。两频段和 VLAN 208 分别验证了公网 HTTPS 可达性，表中只记录内网测速。

### 多 AP 模拟开销

在 Mac16,10 上运行 `python3 -B tests/measure_fleet.py`。每组预览 11 次，另用 tracemalloc 采样一次峰值增量。预览不写入配置、不排队下发。后两列记录模拟 LED 任务调用保存的次数和历史记录的紧凑 JSON 大小，无法换算成闪存实际写入量。

| 模拟 AP | 预览中位数 ms | 峰值 KiB | 任务保存次数 | 历史字节 |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 0.21 | 33.5 | 4 | 984 |
| 3 | 0.50 | 68.6 | 9 | 2102 |
| 32 | 4.55 | 595.6 | 67 | 18313 |
