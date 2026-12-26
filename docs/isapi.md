# TPAC ISAPI V1 开发指南

在 OpenWrt 上通过 HTTP JSON 读取 AP 和客户端状态、维护无线配置、管理 VLAN 与 DHCP。本文对应本仓库的 [HTTP 路由](../tpac/files/usr/lib/tpac/isapi.py) 和 [控制器](../tpac/files/usr/lib/tpac/controller.py)。0.4 版新增[分组、计划、调优、诊断和恢复接口](operations.md#isapi-v1)和[无线规划接口](operations.md#无线规划接口)。

[快速接入](#快速接入) · [状态与客户端](#状态与客户端) · [本地设备识别](#本地设备识别) · [事件轮询](#事件轮询) · [接入点控制](#接入点控制) · [无线配置](#无线配置) · [分配与下发](#分配与下发) · [VLAN](#vlan) · [导入与导出](#导入与导出) · [DHCP](#dhcp) · [固件](#固件) · [错误处理](#错误处理) · [LuCI 与自动化](#luci-与自动化)

本轮新增[射频采集与定时调优](rf-survey.md)、[AP 保活与离线自管理](ap-maintenance.md)、[客户端强制下线](client-disconnect.md)和[SSID 编码、槽位与 MAC 准入](wireless-services.md)。

## 快速接入

在运行 TPAC 的 OpenWrt 上执行。下面的命令仅读取状态。默认地址是 `http://127.0.0.1:8746/ISAPI/TPAC/V1`，其中 `V1` 区分大小写。下文路径均相对于此地址。

```sh
BASE='http://127.0.0.1:8746/ISAPI/TPAC/V1'
curl -sS -i "$BASE/status"
curl -sS "$BASE/discovery"
curl -sS "$BASE/aps"
```

[UCI 配置](../tpac/files/etc/config/tpac) 中的 `tpac.main.isapi_bind`、`isapi_port`、`isapi_token` 分别控制监听地址、端口和令牌。令牌默认为空。设置令牌后，所有端点均需以下两种请求头之一。示例假定调用环境已提供变量 `TPAC_TOKEN`。

```sh
curl -sS -H "X-TPAC-Token: $TPAC_TOKEN" "$BASE/status"
curl -sS -H "Authorization: Bearer $TPAC_TOKEN" "$BASE/aps"
```

- 非回环地址必须设置非空令牌，否则 `tpacd` 拒绝启动。直接调用 HTTP 接口使用同一个令牌，无法按方法区分读写权限。服务自身提供明文 HTTP。跨主机调用可保留回环监听，通过 SSH 转发或带 TLS 和访问控制的代理接入。不要把令牌放进 URL、日志或前端代码。
- 使用 UTF-8 JSON 对象，设置 `Content-Type: application/json` 并发送 `Content-Length`。空请求体按 `{}` 处理。布尔值用 `true`、`false`，例如 `"on":"false"` 会被当作开启。路径中的名称按 UTF-8 百分号编码，查询参数单独编码。
- 成功通常返回 200。网口下发、数据库更新和合并的识别请求可返回 202。读取接口常直接返回数据，没有统一的 `ok` 字段。检查 HTTP 状态码、`ok === false` 和各设备的执行结果。响应含 `Cache-Control: no-store`。
- 所有 ID、密码和网段示例仅供说明。写入前先从本机读取真实标识，备份配置。收养、绑定、重启和升级可能中断客户端连接。

## 状态与客户端

| 方法 | 路径 | 响应及用途 |
| --- | --- | --- |
| GET | `/status` | `ok`、`version`（固定 `V1`）、`devices`、`adopted`、`connected`、`profiles` 四项计数，另有 `counters` 和 `last_request_at`（最近发现请求的 UTC 时间，可为空） |
| GET | `/discovery` | `devices[]`，仅含尚未收养的设备 |
| GET | `/aps` | `devices[]` 及本机 `vlan_devices[]` |
| GET | `/aps/{identity}` | `device`，可按 `identity` 或 `base_mac` 查找。找不到返回 404 |
| GET | `/sessions` | `counters` 和 `sessions[]`，每项含 `remote`、`records_in`、`records_out`、`idle_seconds` |
| GET | `/dashboard` | Vantage v1 摘要，含 `v`、`title`、`icon`、`state`、`page`、`every`、`items[]` 及可选 `note` |
| POST | `/product_photo` | 发送 `{"model":"TL-AP1308GI-PoE"}`，返回 `{"png":"…"}`。值是无前缀的 Base64 PNG，无法识别或获取失败时为空字符串 |
| GET | `/ssids` | `ssids[]`，每项含 `ssid`、首个同名 `wlan`、应用此名称的已收养 AP 数 `access_points` 及去重客户端数 `clients` |
| GET | `/clients` | `clients[]`，按小写 MAC 去重，附带 `ap`、`ap_alias`、`ap_model`、`name` |
| GET | `/clients/names` | `names`，以小写客户端 MAC 为键的名称表 |
| PUT | `/clients/names` | 发送 `{"mac":"02:00:00:00:00:02","name":"客厅平板"}`，返回 `ok` 和更新后的 `names`。空名称清除记录 |

**AP 字段**。下面是 `GET /aps/{identity}` 响应节选。写操作使用控制器返回的 `identity`。别名、型号和管理 IP 都可能变化，不能用作唯一键。

```json
{
  "device": {
    "identity": "02:00:00:00:00:01", "alias": "会议室",
    "model": "TL-AP1308GI-PoE", "source_ip": "192.0.2.8",
    "status": "adopted", "connected": true,
    "profiles": ["default", "Office"], "apply_status": "confirmed",
    "assigned_slots": ["radio1_wlan1", "radio2_wlan2"],
    "assigned_vlans": {"radio1_wlan1": 208, "radio2_wlan2": 208},
    "port_vlan_supported": true, "port_vlans": null, "port_vlan_status": null,
    "stations": []
  }
}
```

- `status` 表示收养状态，`connected` 表示控制会话。已收养 AP 也可能离线。型号、`hardware`、`firmware`、`led`、`country` 和射频信息依赖设备上报，缺失或 `null` 时显示未知。
- `stations[]` 中关注 `mac`、`radio`、`wlan`、`rssi`（dBm，可为空）、`slot`、`ssid`、`vlan`、`ip`、`ip_source`。`radio` 为 1、2 时分别对应 2.4 和 5 GHz。IP 来源为 `ap`、`dhcp`、`arp` 或 `null`。没有可靠匹配时地址留空。`clients` 是无线客户端快照，不含纯有线终端。
- `dashboard.items` 依次为在线 AP、离线 AP、待收养 AP、无线客户端、2.4 GHz 客户端、5 GHz 客户端、启用的配置、已确认无线配置的 AP。仅统计在线 AP 的客户端，按 MAC 去重，频段未知只计入总数。摘要不含设备明细。拓扑、负载和信号图使用 `/aps`，产品图失败时可回退到本地图标。

## 本地设备识别

0.2.0 的九个新接口沿用 V1 的认证和 JSON 错误格式。读取前先看 `installed` 和 `active`。客户端和 AP 响应允许缺省增强字段，旧客户端可以继续访问原路径。

| 方法 | 路径 | 输入与结果 |
| --- | --- | --- |
| GET | `/identification/status` | 始终可读。未装时返回 `{"installed":false,"active":false}`。已装时报告开关、采集可用性、库及更新状态 |
| GET | `/clients/{mac}` | 返回 `client` 和最近 64 条 `history[]`，新记录在前。没有历史时为空数组。没有匹配客户端时返回 404 |
| PUT | `/clients/{mac}/identity` | 只提交变更字段，例如 `{"brand":"Lab","type":"computer"}`。也接受 `{"fields":{…}}`。空字符串或 `null` 清除该字段。成功返回 `{"ok":true}` |
| DELETE | `/clients/{mac}/identity` | 移除全部识别修正，保留旧版名称表，重复调用仍成功 |
| PUT | `/identification/settings` | 部分更新，直接发送字段或包在 `settings` 对象内。仅接受下表中的键 |
| POST | `/identification/refresh` | 重新计算并刷新快照。10 秒内重复请求返回 202 与 `{"ok":true,"queued":false}` |
| POST | `/identification/clear` | 清理采集线索和识别缓存，保留连接历史与手动修正。当前租约和 OUI 可立即重新生成结果 |
| POST | `/identification/update` | `{"source":"remote"}` 从选定渠道下载，`{"source":"local"}` 从预置文件导入。默认 remote。返回 202 与 `ok,queued`，已有任务时 `queued=false`。两次启动至少间隔 30 秒 |
| POST | `/identification/rollback` | 切换到上一份有效的库并重新识别。无可用版本或有进行中的更新时返回 400 |

### 客户端与 AP 响应

`GET /clients` 保留原有字段和旧版名称表语义。指定 `?scope=online`、`offline` 或 `all` 会附带顶层 `identification_active` 和逐行 `online`。只有在线且已收养的 AP 参与在线计数，同一 MAC 只计算一次。停用扩展时 `offline` 返回空列表，`all` 回退到控制器当前快照。过期离线记录不再返回。同时在线超过 512 台时，超出识别缓存容量的行仍包含基础字段，可能缺少 `identification`，设备分布将其计入未知。

控制器重连后可能先收到每个 SSID 的人数，再收到终端明细。0.4 版在 AP 已确认配置且清单稳定时，用 `GET /aps` 中单台 AP 的 `unlisted_clients` 标出各频段仍待核实的数量，例如 `{"1":1}`。`GET /clients` 在存在差额时返回同名的顶层整数汇总，`scope=offline` 除外。该数值未按 MAC 去重，不应当作新设备录入。列表只返回有身份的终端，详情未齐时请稍后再取快照。

MAC 使用六组十六进制字节，以冒号分隔。接受大小写，拒绝全零和组播地址。允许修正 `name`、`brand`、`model`、`type`，每项最多 96 个可显示字符。类型枚举为 `phone`、`tablet`、`computer`、`network`、`nas`、`iot`、`media`、`printer`、`other`。旧版 `/clients/names` 维护独立别名。显示名优先使用识别包的人工名称，其次是旧别名、自动名称。别名与识别结果不参与设备鉴权。

以下为模拟的详情响应节选。列表只返回摘要，省略 `evidence`、`overrides` 和 `rules_version`。字段的可信度为 `unknown`、`low`、`medium` 或 `high`。低可信和缺失的字段返回 `null`。存在分歧时，查看 `conflicts` 和该字段的全部依据。

```json
{
  "client": {
    "mac": "02:00:00:aa:00:00", "ip": "192.0.2.10", "online": true, "name": null,
    "identification": {
      "name": "iPhone-Lab", "brand": "Apple", "model": null, "type": "phone",
      "os": "iOS", "private_mac": true, "nic_vendor": null, "icon": "phone",
      "manual": false, "manual_name": false, "overrides": {}, "conflicts": [],
      "sources": ["hostname"], "rules_version": "2026.12.22.1",
      "confidence": {"name":"high","brand":"medium","type":"medium","model":"unknown","os":"medium"},
      "evidence": {"brand":[{"source":"hostname","value":"Apple","reason":"iphone"}]}
    }
  },
  "history": []
}
```

`GET /aps` 可返回 `distribution.brand[]` 和 `distribution.type[]`。每项为 `{"label":"Apple","count":2}`，空 `label` 表示未知。两组均按在线设备去重。Vantage 的匿名 `/dashboard` 摘要保持原样。客户端事件可附带可靠名称 `client_name` 和频段编号 `data.radio`。原始 MAC 始终用于检索。漫游还含 `data.previous_ap` 与 `data.ap`。

`GET /aps` 及 `GET /aps/{identity}` 的设备对象可包含只读 `capabilities`。核对 `matched` 和 `reason`（`exact`、`unknown_profile`、`firmware_changed`、`conflict`），再读取 `join`、`reported`、`radios` 和 `features`。功能的 `state` 为 `verified`、`declared`、`experimental`、`unsupported` 或 `unknown`，`source` 可为 `test`、`join`、`profile` 或 `controller`。精确匹配时返回验证日期 `verified_on` 和条件 `conditions`。此版本始终 `writable=false`。固件变化时旧快照会失效。首份档案的有线 VLAN 结论仅适用于连接稳定后，[重连期间的限制](device-identification.md#ap-能力档案)需单独考虑。

### 设置和更新

| 键 | 默认值与限制 |
| --- | --- |
| `enabled`、`oui`、`hostname`、`option60`、`option55` | 默认 `true`，缺少 DHCP 字段时跳过 |
| `mdns`、`ssdp`、`auto_update` | 默认 `false`，采集监听和每周更新分别启用 |
| `interface` | 初始为控制器接口。填内核设备名，如 `br-lan`，最长 15 个字符 |
| `retention_days` | 1 至 365 的整数，默认 30。缩短保留期可立即清理旧数据 |
| `channel` | `stable` 使用 main，`preview` 使用 codex/0.2.0。仅对在线更新生效 |

`GET /identification/status` 的 `settings` 为保存的设置，`sources` 反映租约文件、可用 DHCP 数据和监听状态，`source_errors` 报告监听失败。库状态包括 `version`、`prefixes`、`database`、`updated_at`（Unix 秒，0 表示未切换）、`can_rollback`。收到 202 后轮询 `updating` 和 `update_status`（初始为 `null`，其余为 `pending`、`current`、`updated`、`failed` 或 `rolled_back`）。更新失败时原库继续服务。库损坏回退时 `error` 可为 `invalid_database`，此时仍需检查 `active`。

以下命令使用测试 MAC。开启认证时按前文加令牌。最后两次写操作演示按字段修正和清除同一字段。

```sh
curl -sS "$BASE/identification/status"
curl -sS "$BASE/clients?scope=offline"
MAC='02:00:00:aa:00:00'
curl -sS "$BASE/clients/$MAC"
curl -sS -X PUT -H 'Content-Type: application/json' -d '{"brand":"Lab"}' "$BASE/clients/$MAC/identity"
curl -sS -X PUT -H 'Content-Type: application/json' -d '{"brand":null}' "$BASE/clients/$MAC/identity"
```

缺包、停用、超时或坏库时，基础查询仍可使用。增强写入可能返回 503，例如 `{"ok":false,"error":"unavailable","message":"Identification request failed"}`。无效字段、MAC、更新来源和更新限频返回 400，缺少或错误令牌返回 401。只读 LuCI 会话可以读取 `clients_all`、`client` 和 `identification_status`，无权调用 `client_identity`、`client_reset` 和任何识别写操作。直接 HTTP 访问沿用 V1 单令牌权限。

## 事件轮询

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/events?since=0` | `since` 为整数，默认 0。立即返回 `id > since` 的 `events[]` 和最新序号 `last` |

使用 `GET /events?history=500` 可读取历史快照。`history` 取值 1 至 500，与 `since` 互斥，越界或混用返回 400。

以下为增量轮询响应示例。

```json
{
  "events": [{
    "id": 8, "time": "2026-12-01 09:00:00", "timestamp": 1796086800, "identity": "02:00:00:00:00:02", "event": "client_connect",
    "title": "Connected", "data": {"ap":"02:00:00:00:00:01","ssid":"Office-5"},
    "ap_alias": "", "client_ap_alias": "会议室"
  }],
  "last": 8
}
```

处理完本批后保存 `last`，下一次请求 `/events?since=8`。按 `event` 和 `data` 分支，`title` 只用于展示。客户端事件的 `identity` 可能是终端 MAC。`ap_alias` 按当前 `identity` 查找，`client_ap_alias` 按 `data.ap` 查找，均取读取时的别名。

`since` 使用进程内缓冲区，仅保留最近 500 条，进程重启后序号从 0 开始。若 `last` 小于本地游标或首条 `id` 跳号，重新拉取 `/aps` 和 `/clients` 校准快照并更新游标。定期全量校准可覆盖重启后序号再次增长的情况。V1 使用普通 HTTP 轮询。

两种模式的 `time` 均为控制器本地时间（`YYYY-MM-DD HH:mm:ss`），`timestamp` 为 Unix 秒数。LuCI 按浏览器时区显示。旧记录缺少时间戳，恢复时按控制器当前时区换算，变更过时区的设备可能存在偏差。`history` 仅返回 `events[]`，按写入顺序从旧到新排列。每条包含 `time`、`timestamp`、`identity`、`event` 和按事件类型筛选过的 `data`，有别名时附带相应字段。漫游事件 `client_roam` 的 `data.previous_ap` 和 `data.ap` 分别对应 `previous_ap_alias` 和 `client_ap_alias`。快照省略 `title`、`id` 和 `last`，因此不能用它推进增量游标。

启动时从当前事件文件和上一份轮转文件各读取末尾最多 512 KiB，跳过损坏或过大的记录。可恢复的历史取决于本机保存的文件。未启用持久化时只能看到本次运行的记录。

## 接入点控制

以下请求体均为 JSON 对象，`identity` 必填。先从 `/discovery` 获取待收养 AP，收养后轮询 `/aps/{identity}`，依次检查 `status`、`connected` 和 `apply_status`。

| 方法 | 路径 | 其余输入与结果 |
| --- | --- | --- |
| POST | `/adopt` | 仅已发现的 AP。返回 `ok, identity`。可能应用默认配置及自动绑定配置。指定分组或首次绑定前先调用 [`POST /adopt/preview`](operations.md#isapi-v1) |
| POST | `/forget` | 解除收养，移除控制器保存的别名、分配及网口状态。返回 `ok, identity` |
| POST | `/ap_alias` | `alias` 必填，去除首尾空格后最多 32 个可显示字符，空串清除。已收养 AP 可用。返回 `ok, alias`，不触发无线下发 |
| POST | `/led` | `on` 为布尔值，省略时为 `true`。返回 `ok, on`。离线时即使返回 409 也可能已保存目标值 |
| POST | `/set_country` | `country` 取 `CN HK TW SG JP US DE FR` 中与所在地相符的代码。旧版 `radio_admin_only` 设备拒绝此操作。返回 `ok` |
| POST | `/reboot` | 需在线并通过控制器状态检查。返回 `ok`，后续观察会话断开和重连 |
| POST | `/factory_reset` | **恢复出厂设置**，可能丢失设备配置。返回 `ok`，只在明确要求重置时调用 |

设置别名的请求体示例

```json
{"identity":"02:00:00:00:00:01","alias":"会议室"}
```

## AP 自主测量

`GET /radio/measurements` 和 `GET /radio/capabilities` 返回当前会话的 `devices[].advertised`。其中 `dcs` 表示本地自动选频能力，`rrm` 表示协同邻居测量能力。缺少字段时能力未知。各频段的 `radios[].native.tpc` 提供[只读状态和估算字段](rf-survey.md)，不触发测量或改动功率。未声明互测能力时返回 `{"state":"not_advertised","actionable":false}`。

## 单 AP 射频管理

从 0.3.0 起，`GET /aps` 与 `GET /aps/{identity}` 在设备对象中增加以下可选字段。旧客户端原有的 `apply_status` 仍表示无线配置下发状态。射频试用单独查询 `radio_transaction`。查看这些数据不会触发写入。未安装识别包时也能使用。

| 字段 | 语义 |
| --- | --- |
| `radio_status[]` | 每行按 `radio_id` 关联。仅在核心确认型号绑定时给出 `band` 和 `desired`。未知型号可能只有射频编号，频段为 `null` |
| `desired` | 已保存的期望配置。试写时为候选值，恢复时为上次确认值 |
| `desired.channel` | `allowed.channel` 含整数 0 时可在单 AP 射频试用中以 `{"channel":0}` 请求 AP 本地自动选频。保留设置后该字段保持为 0，`observed.channel` 为实际主信道。0 不可用作测量样本、手动候选或有效回读 |
| `ack` | 本控制会话的射频指令应答，含 `scope`、`code` 和 Unix 秒 `at`。范围为 `join`、`applying` 或 `rolling_back`。零表示指令被接受。未发送时为空 |
| `observed`、`source`、`observed_at` | 私有资源回报中的模式、信道及功率。有效时来源为 `ap_resource`。超过 100 秒后值和来源为空，保留本次会话最后回报时间。断线或切换连接后清空。无法回读的字段不填默认值 |
| `condition` | `offline`、`disabled`、`unreported`、`waiting`、`stale`、`mismatch`、`missing_ssid` 或 `null`。分别表示离线、已关闭且上报空清单、未上报、等待新回报、回报过期、参数不符、缺少槽位和未发现异常 |
| `rescan_in` | 建议复扫前等待的秒数。2.4 GHz 新增 WLAN 获得应答后最多提示 60 秒。仅作提示，不参与确认或回退 |
| `ssids[]` | 期望的 `slot`、`ssid`、`hidden`、`vlan`。配置前的清单为 `listed_at_join`。运行清单匹配槽位为 `reported`，终端数为 `reported_clients`，射频对象上的 `reported_wlans` 给出 WLAN 数量，`reported_clients` 给出本次清单内各 WLAN 终端数之和，`slots_at` 给出清单时间。关闭射频需收到空清单。缺报为 `null`。最近的重建应答在 `last_replay` |
| `mode_rules` | 只读。按模式编号字符串索引，`width` 为该模式允许的 MHz 列表，`force` 为强制设置，例如 `{"5":{"width":[20],"force":{"short_gi":false}}}`。旧版可能缺少该字段 |
| `allowed`、`can_apply`、`can_repair` | 该 AP 支持的可写字段和值、当前能否试用、能否重建单频 SSID。仅最终回报超时、其他 WLAN 已成功下发且另一频段正常时，可单独恢复异常频段。服务端仍会检查并发、回读及组合 |
| `radio_templates` | 以名称为键的本机模板。每项仅含 `number` 与 `patch`，不含 SSID 密码。每台 AP 最多 16 份 |
| `radio_transaction` | 无记录时为空。进行中含 `number`、`phase`、`token`、`diff` 及可选的 `reason`、`slot`、`remaining`。剩余时间按阶段给出，单位为秒。终态只在本次控制器运行期间展示 |

`reported_clients` 和 `stations[]` 的更新节奏不同。前者是 AP 在该次清单中上报的数量，后者是控制器已同步的终端明细。在刚关联、离线确认期或重连时两者可能不同。上报数为零和缺报 `null` 含义不同。控制器不会根据计数虚构终端，也不会根据 DHCP 租约判断无线关联。

配置下发过程中，AP 可能先上报主网络、再上报其他槽位。整机下发时，或单频重建的命令尚未全部应答时，对应的 `condition` 为 `waiting`，运行清单与数量暂为空。核对完整清单前不能确认试用。开始确认后若再次收到缺少槽位的清单，立即撤销。

安装识别包时，`capabilities.hardware_limits` 可返回按型号与硬件版本精确匹配的参考值。键为 `2.4`、`5` 等频段，值含 `clients`、`ssids`、`power_dbm`（上下限）和可选的 `mutex_channel`（允许信道数组）。该字段不授予写权限。

可写射频的 `allowed` 用数组表示离散选项，用 `{min,max}` 表示整数闭区间。`max_clients.default=256` 表示使用 AP 默认上限。恢复默认时，界面从 `defaults` 读取当前允许的值，跳过启停字段，按普通变更预览和试用。

识别状态的 `ap_models` 为已收录的不同型号名称数。匹配型号后，`capabilities.specifications` 按厂商产品页面提供数组，字段见[数据说明](https://github.com/ChristianSwift/tpac-device-identification/tree/codex/0.3.0)。`matched` 仍表示实测档案的精确匹配。型号规格独立展示，不使用 MAC 前缀猜测。

JOIN 的 `channels` 是候选列表。识别包的 `capabilities` 是只读档案，数据库在线更新不会扩大写入权限。无线终端扫描、关联、获取地址和连通性需在终端侧核实。槽位存在仍可能是隐藏网络，AP 发射功率回报无法代替射频仪器测量。

### 预览、试用与恢复

`POST /radio` 与 `ubus call tpac radio` 使用同一个对象。需要写权限。先读 `/aps` 取得目标的 `identity` 和该射频的 `allowed`，每次只改一台 AP 的一个频段。下面采用合成地址。先提交预览。

```json
{"identity":"02:00:00:00:00:01","options":{"action":"preview","number":1,"patch":{"channel":6}}}
```

预览返回 `phase=preview`、受影响的 `ssids` 和差异对象 `diff`。若目标与当前值相同则返回 `unchanged`，不发送指令。确认影响范围后，必须按原类型回传本次预览得到的完整差异和原顺序的 `ssids`。字段值、类型或受影响的网络名称发生变化时，请重新预览。

```json
{"identity":"02:00:00:00:00:01","options":{"action":"apply","number":1,"patch":{"channel":6},"diff":{"channel":[1,6]},"ssids":["Office","Guest"]}}
```

接受试用时 HTTP 返回 202。轮询设备状态。只有在 `confirming` 阶段、终端实测通过后才提交 `{"action":"confirm","token":"本次试用返回的编号"}` 作为 `options`。用 `rollback` 替换 `confirm` 可主动撤销。过期编号、重复确认、预览后原值变化均会被拒绝。HTTP 400 表示操作无效或设备忙，500 表示本地状态保存失败，收到异常后先重新查询状态。

| 阶段 | 下一步 |
| --- | --- |
| `applying`、`verifying` | 下发目标射频并重建其所有启用的 SSID，等待最后应答之后的新回报。核对开启的频段及可用的运行清单 |
| `confirming` | 开始 120 秒确认窗口。此时用无线终端测试。到期自动恢复 |
| `committing`、`confirmed` | AP 确认配置标记后，再核对当前回报和槽位。通过才保存为上次可用配置，否则撤销 |
| `cancelling`、`rolling_back`、`checking_restore`、`restoring_tag`、`rolled_back` | 等待在途请求结束，重发旧配置和原 SSID，核对回报并恢复配置标记 |
| `recovering`、`rejoining`、`recovery_failed` | 中断后等待重连，用已保存配置重建一次。恢复失败时停止继续写入。检查有线管理路径后，使用当前编号和 `action=recover` 显式重试 |
| `repairing`、`repaired` | 只重建当前频段的 SSID，沿用已应用的配置。完成后再从终端检查 |

### 模板及单频重建

- `{"action":"save","name":"办公区","number":1,"patch":{"channel":6}}` 保存一份差异模板。名称为 1–48 个可打印字符，不能重名。预览和应用时可将 `patch` 换为 `"template":"办公区"`。使用 `{"action":"delete","name":"办公区"}` 删除。
- `{"action":"repair","number":1,"ssids":["Office","Guest"]}` 按当前射频的 `ssids` 顺序提交所有名称。仅在两频段均已启用且另一个频段回报正常时允许，可能导致目标频段短暂断线。不会带上已保存但尚未下发的无线配置编辑。
- `enabled`、`wmm`、`short_gi` 为布尔量。其余字段用整数。信道为 `channel`，带宽 `width` 使用 MHz，模式 `mode` 使用 AP 模式编号，功率 `power` 使用 dBm。高级字段有 `max_clients`、`reject`、`kick`、`beacon`、`dtim` 和 `rts`。字段未列在 `allowed` 时只供查看。启停须独立提交，不能关闭最后一个启用的频段。
- `allowed.reject`、`allowed.kick` 返回范围对象（min=-95、max=-40、default=0），整数 dBm，0 关闭。变更阈值后启用剔除要求拒绝已开启，且 kick ≤ reject。可同时提交两个值。`allowed.beacon` 返回 40–1000 TU 的范围对象。兼容旧版时也需接受枚举数组。

当前验证的 TL-AP1308GI-PoE V2 使用下列模式编号。以目标 AP 当次返回的 `allowed` 为准。切换模式时可同时提交新带宽，例如 `{"mode":5,"width":20}`。省略带宽且原值不兼容时，服务端自动选取新模式允许的最大带宽，并将带宽与强制开关变化纳入 `diff`。显式提交冲突值会被拒绝，应用时会重新检查当前档案与整个目标配置。信号门槛以负数 dBm 表示，`0` 为关闭。Beacon 间隔使用 TU。

| 物理射频 | 模式编号 | 无线模式 | 可用带宽 |
| --- | --- | --- | --- |
| 1 | 6 | 802.11b/g/n | 20、40 MHz |
| 1 | 5 | 802.11b/g | 20 MHz |
| 2 | 9 | 802.11a/n/ac | 20、40、80 MHz |
| 2 | 7 | 802.11a/n | 20、40 MHz |

## 无线配置

| 方法 | 路径 | 输入与结果 |
| --- | --- | --- |
| GET | `/profiles` | `profiles[]`，每项含 `name`、`builtin`、`auto_bind`、`dual_mode` 和以槽位为键的 `wlans`。不返回密码 |
| POST | `/profiles` | 创建或更新。提交 `name` 和 `wlans`，可选 `push`、`replace`、`edit_band`。返回 `ok, profile, push` |
| PUT | `/profiles/{name}` | 与 POST 共用保存逻辑，路径名覆盖正文中的 `name` |
| DELETE | `/profiles/{name}` | 移除绑定并删除自定义配置，返回 `ok`。不存在返回 404，删除 `default` 返回 400 |
| POST | `/profile_options` | 提交 `name` 和 `options`，按槽位局部修改并应用到成员。返回 `ok, push` |

### 创建双频配置

下面是写操作。在测试环境替换两个示例密码，先用 `/profiles` 确认没有同名配置。示例使用默认回环地址，设置了令牌时加上前文的鉴权请求头。

```sh
curl -sS -X POST "$BASE/profiles" -H 'Content-Type: application/json' --data-binary @- <<'JSON'
{
  "name": "Office",
  "push": false,
  "wlans": {
    "2.4GHz": {"ssid":"Office-24","password":"Replace-Example-24","vlan":208},
    "5GHz":   {"ssid":"Office-5","password":"Replace-Example-5","vlan":208}
  }
}
JSON
```

响应为 `{"ok":true,"profile":"Office","push":null}`。新建配置后再用 `/profile_members` 指定 AP。`push` 默认关闭，开启后只向已有成员下发。

**频段模式**。键必须严格写成 `2.4GHz` 和 `5GHz`，两者都要提供。适用于自定义双频 PSK 配置，每个频段只接受 `ssid`、`password`、`vlan`、`encoding`。更新时空密码沿用原密码，省略 VLAN 和编码时保留原值。相同 SSID、编码、密钥、VLAN 及兼容的高级参数组成 `unified`，不同 SSID 组成 `split`。其余配置的 `dual_mode` 可能是 `null`。

仅编辑 `split` 的一个频段时发送 `{"name":"Office","edit_band":true,"push":true,"wlans":{"5GHz":{"ssid":"Office-Fast"}}}`。只允许 `ssid` 和可选 `password`、`encoding`，两个名称仍须不同。

**槽位模式**（按 AP 的 `slot_limits` 分别读取 `2.4`、`5` 的上限，旧字段 `slot_limit` 返回两者较小值。`capabilities.resolved` 与 `sources` 分别给出各频段能力及来源）。使用 `radio1_wlan1` 至 `radio1_wlan8` 和 `radio2_wlan1` 至 `radio2_wlan8`。每个值是一个 WLAN 对象。实际 AP 容量受固件限制。指定已有槽位时先读取配置，避免把配置槽位和 AP 上实际分配的槽位混用。

> 自定义配置用槽位模式保存时，遗漏的 WLAN 会被删除，即使 `replace=false` 也一样。默认合并逻辑可沿用同槽位同安全模式的旧密码，`replace=true` 不保留旧密码。内置 `default` 只能合并编辑已有槽位。要局部更新，请使用 `/profile_options`。

### 高级选项与字段

`GET /profiles` 返回的每个配置包含 `resume_slots`。停用整组时，将所有当前启用的槽位通过 `options.wlans` 设为 `{"enabled":false}`，其他字段保持不变。控制器在本机保存原先启用的槽位。重新启用时，仅对 `resume_slots` 中的槽位发送 `{"enabled":true}`。已启用的配置返回空列表。全停用且列表为空时，请用户选择网络，对 `needs_password=true` 的 WLAN 同时提供密码。恢复选择保存在本机，不随 V1 导出文件传递。

新安装的 `default` 仅含 `radio1_wlan1`、`radio2_wlan2`。旧版 `radio1_wlan2` 上未改动的访客模板迁移至 `guest`。已定制的旧网络仍可原位编辑，请按实际返回的槽位操作。

`POST /profile_options` 的 `options` 只接受 `auto_bind` 和 `wlans`。后者的键须来自 `GET /profiles`。以下示例针对上面新建的独立双频，单独修改 5 GHz。双频合一时，应同时提交两个槽位一致的安全、隔离和限速参数。

```json
{
  "name": "Office",
  "options": {
    "auto_bind": false,
    "wlans": {
      "radio2_wlan2": {
        "isolate": true, "max_clients": 32, "rekey": 3600,
        "bandwidth": "shared", "upstream": 8000, "downstream": 16000
      }
    }
  }
}
```

| WLAN 字段 | 类型与范围 | 说明 |
| --- | --- | --- |
| `ssid` | 字符串，按所选编码计算 1–32 字节 | 创建必填，禁止控制字符。读取时附加只读字段 `ssid_bytes` |
| `encoding` | `utf-8` 或 `gbk` | 默认 UTF-8。GBK 需要 AP 和控制器同时支持，写入前可用 `POST /diagnostics` 的 `ssid_size` 检查 |
| `mac_mode`、`mac_list` | `off`、`allow`、`deny` 和单播 MAC 数组 | 默认关闭。启用时需 1–256 条互异地址，仅在控制器在线收到新关联请求时执行 |
| `description` | 字符串，最多 50 字符 | 默认空串 |
| `enabled`、`hidden`、`isolate` | 布尔 | 分别默认为 `true`、`false`、`false` |
| `vlan` | 整数 0–4094 | 0 不打标签 |
| `security` | `open`、`psk`、`radius`、`sae` | 默认 `psk`。`sae` 表示 WPA2/WPA3 过渡模式，需 `auto` 和 `aes`，受 AP 型号限制 |
| `auth` / `cipher` | `auto`、`wpa`、`wpa2` / `auto`、`tkip`、`aes` | 槽位默认 `auto` / `aes`。新建双频简写使用 `wpa2` / `aes` |
| `password` | PSK 通常为 8–63 个 UTF-8 字节，也接受 64 位十六进制字符串。SAE 为 8–63 字节 | 开放网络清空。RADIUS 使用共享密钥。局部更新同安全类型可留空，切换到有密钥的类型时重新提供 |
| `radius_ip`、`radius_port` | IPv4 字符串、整数 1–65535 | 企业认证须提供服务器地址及非空密钥，默认端口 1812 |
| `rekey` | 0 或 30–604800 秒 | 0 关闭更新，默认 86400 |
| `max_clients` | 整数 1–255 | 每 WLAN，默认 100 |
| `bandwidth` | `off`、`shared`、`individual` | 分别关闭、共享、独享，默认关闭 |
| `upstream`、`downstream` | 整数，单位 Kbit/s | 开启限速时两项均须是 8 的正整数倍，最大 1048576000。关闭时归零 |
| `extend_band` | 布尔，仅用于 `profile_options` 内的槽位 | 在另一频段的空槽位复制并启用该 WLAN，内置配置不支持 |

详见[高级功能和硬件限制](wireless-advanced.md)、[SSID 编码、槽位、MAC 准入与组播](wireless-services.md)及[字段校验实现](../tpac/files/usr/lib/tpac/wifi_profile.py)。

## 分配与下发

| 方法 | 路径 | 输入与结果 |
| --- | --- | --- |
| POST | `/profile_members` | 对一份自定义配置增减 AP。`name` 必填，`add` 和 `remove` 默认空数组。返回 `ok, members, results` |
| POST | `/assign_profiles` | 替换一台 AP 的自定义配置列表。传 `identity` 和完整 `names` 数组。返回 `ok` |

**只给指定 AP 添加 Office** 时优先使用以下请求体。`add` 和 `remove` 不得相交，成员必须已收养。控制器先预检整组变更，重复添加不会重复下发。

```json
{"name":"Office","add":["02:00:00:00:00:01"],"remove":[]}
```

离线 AP 的响应示例

```json
{"ok":true,"members":["02:00:00:00:00:01"],"results":{"02:00:00:00:00:01":"next_join"}}
```

- `members` 是变更后的成员，`results` 仅含本次变化。`next_join` 表示下次加入时应用。在线 AP 读取当前下发状态。
- `assign_profiles` 示例为 `{"identity":"02:00:00:00:00:01","names":["Office","Guest"]}`。`default` 自动包含。**省略 names 或传空数组会请求清空自定义分配**。如有自动绑定，完整列表必须保留这些配置。
- `POST /profile_options` 发送 `{"name":"Office","options":{"auto_bind":true}}` 会绑定所有当前和未来收养的 AP。关闭自动绑定后保留现有成员，此时才可手动移除。
- 保存返回的 `push` 在未请求下发时为 `null`，否则为以 AP 标识为键的对象。无成员时为 `{}`。逐项判断是否严格等于 `true`，`false` 或错误文本应单独处理。`true` 仅说明控制器接受了分配。

### 如何确认生效

1. 请求 `/aps/{identity}`，先核对 `connected`、`profiles`、`assigned_slots` 和 `assigned_vlans`。离线设备等到重连后再检查。
2. 每隔数秒读取 `apply_status`，给轮询设置截止时间。`null` 表示暂无记录，`pending` 为处理中，`confirmed` 表示 AP 已确认，`failed` 或 `timed_out` 时查看 `apply_slots` 及 `/events`。
3. `apply_slots` 按槽位返回 `ssid`、`op`、`state`、`code`、`message`。例如 `succeeded` 表示已成功，`unchanged` 表示复用，`failed` 为失败，`timeout` 为等待超时，`skipped` 为未执行。状态反映最近一轮下发，避免多次并发覆盖。
4. `confirmed` 只代表控制面确认。验收时还要用终端检查广播、关联、DHCP 地址和业务连通性。

## VLAN

| 方法 | 路径 | 输入与结果 |
| --- | --- | --- |
| POST | `/profile_vlans` | 发送 `{"name":"Office","vlans":{"radio2_wlan2":208}}`。返回 `ok, push`，自动触发成员下发 |
| POST | `/port_vlans` | 发送 `{"identity":"02:00:00:00:00:01","vlans":[208,0,0,0]}`。返回 HTTP 202 和 `{"ok":true,"status":"pending","transaction":160}`，事务号为示例 |

**无线 VLAN** 使用配置的槽位名。`vlans` 必须是非空对象。同一配置内的同名 SSID 会同步使用相同 VID，同时传入不同 VID 会被拒绝。`GET /aps` 的 `vlan_devices` 来自 `/proc/net/vlan/config`，每项含 `device, vid, parent`，只能证明本机存在该接口。

**网口 VLAN** 按 LAN 1 到 LAN 4 提交完整的四个整数，取值 0–4094。示例会把其余三个口全部设为不打标签。先读 `port_vlans` 并保留未修改项。当前实现只允许 TL-AP1308GI-PoE 硬件 2.0、固件 1.0.2 Build 20180831，仍需满足 `port_vlan_supported`、`radio_admin_only`、在线、无线已确认及无在途变更等条件。

轮询 `GET /aps/{identity}` 的 `port_vlan_status`，可能为 `null`、`pending`、`confirmed`、`failed` 或 `timed_out`，并核对 `port_vlans`。配置成功不会自动创建交换机 VLAN、OpenWrt 接口、DHCP 池或防火墙规则。

## 导入与导出

| 方法 | 路径 | 输入与结果 |
| --- | --- | --- |
| GET | `/profiles/export` | 导出 `format`、`version` 和 `profiles`，包含**明文无线密码与 RADIUS 共享密钥**。避免记录到日志或提交仓库 |
| POST | `/profiles/import` | 接收导出对象本身，或以 `{"data":…}` 包装。成功返回 `{"imported":["Office"]}` |

导出格式按配置名、SSID 两层索引。`2.4G` 和 `5G` 是布尔标志，与保存时的频段键不同。至少一个为 `true`。`per_band` 可按启用的标志覆盖字段。下例只展示格式，导入同名配置会覆盖内容并触发下发。

```json
{
  "format": "tpac-profiles",
  "version": 1,
  "profiles": {
    "Office": {
      "Office-5": {
        "2.4G": false, "5G": true, "security": "psk",
        "password": "Replace-Example-5", "vlan": 208
      }
    }
  }
}
```

自定义配置按名称替换，`default` 合并，未列出的其他配置保留。导入不恢复 AP 绑定关系、自动绑定策略、别名或网口配置。恢复后请另行核对成员。

## DHCP

| 方法 | 路径 | 输入与结果 |
| --- | --- | --- |
| GET | `/dhcp/status` | `ok, dhcp_assist, scope, vendor_class, applied, controller_ip, managed, networks`。HTTP 200 仍可能含 `ok:false`，脚本输出异常时可能返回 `raw` |
| POST | `/dhcp/sync` | 空对象。根据 UCI 同步 TPAC 托管规则。关闭 `dhcp_assist` 后同步会撤回托管项 |
| POST | `/dhcp/cleanup` | 空对象。清理 TPAC 托管项，不关闭辅助开关，后续同步可能重新添加 |

`scope=network` 默认针对整个所选网络。`scope=tag` 仅匹配厂商标识为 TP-LINK 且请求选项 138 的客户端。`applied` 反映规则已同步，不表示终端已经续租。`managed[]` 含 `section, key, value`，`networks[]` 含 `section, dhcp_option`。写操作返回 `ok, action, returncode, stdout, stderr`。状态脚本超时为 15 秒，写操作为 30 秒。调用方需为脚本执行预留时间。

## 固件

| 方法 | 路径 | 输入与结果 |
| --- | --- | --- |
| POST | `/check_ap_update` | 发送 `{"identity":"02:00:00:00:00:01"}`，也可用 `device`。查询厂商资源，发现新版时会下载并检查固件 |
| POST | `/upgrade_ap` | `device` 或 `identity`，加 `package`。成功返回 `ok, identity, package`。**实验性操作，可能导致 AP 重启或离线** |
| GET | `/upgrade_status?identity={identity}` | `status` 为 `null` 或含 `phase, percent, error` 的对象。按 AP 查询，省略参数不会列举所有 AP |

先读 `model, hardware, current, latest, update_available`。无新版时 `latest` 可为空。有新版时再检查 `verified, installable, reason, package`，仅在确认目标和兼容性后使用返回的文件名。两个写接口同时提供 `device` 与 `identity` 时优先非空 `device`。

包名限定为默认目录 `/etc/tpac/firmware/` 下的文件名，不接受路径或 `..`。服务端会核验配套元数据、型号、硬件版本与镜像签名。可选的 `identifier` 为偶数长度十六进制字符串，仅适用于已明确掌握厂商标识的情形。不要猜测或自动重试升级。`phase` 可为 `uploading`、`installing`、`done`，`percent` 为上传块确认比例。完成后再次读取 AP 的 `firmware` 和在线状态。

## 错误处理

```json
{"ok":false,"error":"bad_request","message":"since must be an integer"}
```

| HTTP | error | 处理方式 |
| --- | --- | --- |
| 400 | `bad_json` | 检查 UTF-8、JSON 语法和顶层对象 |
| 400 | `bad_request` | 检查字段、成员冲突、固件能力和设备忙状态。未发现的 AP 无法收养 |
| 400 | `bad_image` | 停止升级，核对镜像与硬件版本 |
| 401 | `unauthorized` | 检查令牌和请求头 |
| 404 | `not_found` | 检查路径、方法、AP 标识、配置名或固件文件 |
| 409 | `not_ready`、`refused` | 检查收养、在线状态和操作前提，查看返回原因 |
| 503 | `unavailable`、`disabled`、`invalid_database`、`busy`、`storage_error` | 先读识别状态，检查安装、开关、存储和任务队列 |
| 500 | `internal`、`dhcp_sync_failed` | 检查服务日志或 DHCP 脚本。先回读状态，再决定是否重试 |

客户端按 HTTP 状态与 `error` 判断，`message` 用于排障。已处理的四种方法访问未知路由返回 JSON 404，其他 HTTP 方法可能由底层服务器返回非 JSON 的 501。写请求超时可能已经生效，先读取实际状态。

## LuCI 与自动化

LuCI 通过 [rpcd 插件](../luci-app-tpac/root/usr/libexec/rpcd/tpac) 转发请求。HTTP 路由和 ubus 方法并非逐一对应。以下命令读取本机实际可用的方法和状态。

```sh
ubus -v list tpac
ubus call tpac aps '{}'
ubus call tpac events '{"since":0}'
ubus call tpac events '{"history":5}'
```

`profile_save` 对应 `POST /profiles`，`profile_delete` 接收 `name`，`profiles_import` 接收 `data`，`client_name` 对应 `PUT /clients/names`。`ap_alias` 需要写权限。仪表盘只读摘要通过 `vantage.tile.tpac` 提供。请按 [ACL](../luci-app-tpac/root/usr/share/rpcd/acl.d/luci-app-tpac.json) 分配权限。

Home Assistant 或其他客户端可用 `/status`、`/aps`、`/clients` 建立初始快照，再用 `/events` 增量轮询。以下 Python 3 示例只使用标准库。默认在路由器本机运行，若使用本地 SSH 转发，可通过 `TPAC_BASE` 指向转发后的地址。

```python
import json
import os
from urllib.request import Request, urlopen

base = os.environ.get("TPAC_BASE", "http://127.0.0.1:8746/ISAPI/TPAC/V1").rstrip("/")
token = os.environ.get("TPAC_TOKEN")

def get(path):
    headers = {"X-TPAC-Token": token} if token else {}
    with urlopen(Request(base + path, headers=headers), timeout=10) as response:
        data = json.load(response)
    if data.get("ok") is False:
        raise RuntimeError(data.get("error", "TPAC request failed"))
    return data

for ap in get("/aps")["devices"]:
    label = ap.get("alias") or ap.get("model") or ap["identity"]
    print(label, ap.get("connected"), ap.get("apply_status"))
```

### 0.2.3 开发版的设备档案

启用配套识别包后，单设备详情的 `client.identification.profile` 为档案名，空字符串表示未关联，缺少该字段表示不支持。通过原有 `PUT /clients/{mac}/identity` 单独提交 `{"fields":{"profile":"Lab-A"}}`。使用相同的档案名关联其他 MAC，提交空字符串解除当前地址的关联。名称区分大小写，最多 48 个字符，不能含控制字符或多余空白。不支持将档案名和识别覆盖项混在一次写入中。

`GET /clients/{mac}` 对已关联设备附加 `profile_macs` 和 `profile_history`。只包含仍在本地历史缓存中的成员，合并历史按时间倒序最多 64 条。原始 `history`、客户端数、手动修正、DHCP 绑定按 MAC 保持独立。恢复自动识别不解除档案关联。关联文件位于识别包状态目录的 `profiles.json`，清理缓存不会删除手工关联。使用同名档案会把两台设备的历史放在一起，建议使用唯一名称。

## 升级检查、首次收养和操作记录

`GET /operations` 中的 `migration` 为[兼容性摘要](operations.md#从-03-升级和回退)。`timers[计划ID].results[AP标识]` 独立记录 `state,at,on,restoring,last_success,last_restore`。无记录表示尚未执行。`at` 在时钟失步时可为空，`last_success` 只记录进入计划的确认，恢复记录在 `last_restore`。旧的 `devices[].timer` 仅代表设备最近一次动作。

`POST /adopt/preview` 返回 `profiles,ssids,group,review,deferred,first_led,preview`。`first_led` 为布尔值时表示确认 WLAN 后的目标灯态，空值表示跳过自动灯态。组字段 `bind_on_adopt` 和 `led_on_adopt` 分别授权，均默认关闭。提交时保留预览令牌。其余变更走单台差异预览及试用。

`audit[]` 按时间保留最近的操作摘要。`operator` 来自 rpcd 认证会话的账号，无法确认个人身份时仅显示服务来源。`source` 区分 LuCI、ISAPI、调度器及探针。`action,revision,at,outcome` 表示动作、修订号、Unix 秒和结果。`targets` 保存受影响的 AP 标识，`resources` 列出改动对象（最多 64 个），`job` 关联任务，`parent_job` 关联原任务。任务发起人与确认、取消者分别记录。日志不保存登录票据、请求幂等键、名单内容或无线密码。直接使用共享 ISAPI 令牌时不能追溯个人。

## 客户端切换与中断测量

`GET /clients/{mac}/sessions` 返回 `now`、`current`、`events`。在线设备的 `current.mobility` 包含过去 600 秒的 `transitions` 与 `returns`，以及剩余冷却秒数 `cooldown`。A → B → A 算一次往返，跨频同理。断开、换 SSID、未知跳转会切断计数。事件的 `interval` 是相邻记录的时间差（秒）。`previous_bssid` 和 `bssid` 仅在有可信上报时填写。默认脱敏导出会替换两者。

外部监测器可在 `POST /clients/measurements` 中提交以下字段，或使用 `ubus call tpac fleet` 的 `station_reading`。必须使用当前 AP、MAC、会话和最近一次切换的时间。下例的标识与时间均为示意。

```json
{
  "source": "station_monitor", "mac": "02:00:00:00:00:01",
  "ap": "02:00:00:00:00:02", "session": "<current.session>",
  "at": 1800000010, "transition_at": 1800000005,
  "interruption_ms": 750, "probe_interval_ms": 250
}
```

同一 AP、同一 WLAN 的终端若在离线宽限期内明确离开又重新关联，时间线记为一次 `reconnected`，不增加漫游或跨频次数。单独重复上报关联、过期的离开通知和控制器重连都不算。短时重连可能只出现一条切换记录，没有独立的 `left` 事件。

三个测量字段需同时提供。`transition_at` 是 `events` 中切换事件的 Unix 秒，限最近 120 秒。`interruption_ms` 范围为 0–120000，`probe_interval_ms` 为 1–5000。空值表示缺测，0 表示采样未发现丢包。会话已更换、事件不匹配和重复上报都会被拒绝。单独上报中断不会覆盖先前的速率或字节计数。

已关联的 macOS 或 Linux 终端可使用仓库脚本。将接口和 SSH 别名改为本机实际值。默认仅在终端显示结果，增加 `--submit` 才会写入控制器。系统隐藏网卡地址时可加 `--mac` 指定当前 Wi-Fi 私有地址。

```sh
python3 tools/rf-probe/roam.py --interface wlan0 --controller openwrt --seconds 30
```

脚本按 250 毫秒间隔从指定无线接口探测 DHCP 网关。测量时长支持 5 至 90 秒。仅在时钟和地址一致、单次切换、丢包连续且前后有响应的情况下估算首个丢包至恢复响应的间隔。多次切换或采样有缺口时保持缺测。该值反映客户端到网关的可达性，不能代表所有应用的停顿时间。
