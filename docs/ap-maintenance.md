# AP 保活与离线自管理

在「接入点 → 维护 → 控制连接」查看最近联系、最近两次心跳的间隔和控制通道记录。失联时显示距上次联系的时长。设备没有上报当前自管理状态时，界面显示「未知」。

这两项设置按 AP 保存，首次安装和升级都沿用原来的保活周期。未设置离线策略时，控制器不附加离线策略报文。只修改保活间隔不会改动离线策略，反之亦然。

| 设置 | 含义 | 恢复默认 |
| --- | --- | --- |
| AP 保活间隔 | 20～80 的整数秒，决定 AP 心跳定时器周期。其他控制消息也可重置定时器 | 清空输入框并应用，发送 30 秒 |
| 离线自管理 | 控制器失联且没有备用管理进程接管时，允许 AP 自行管理本地接入 | 选择「AP 默认值」并应用，发送关闭 |

**启用前请核对访客认证。** 分析的 AP 固件进入离线自管理后会停用本机 Portal。需要控制器持续做接入认证的网络应先验证离线接入和隔离效果。关闭自管理也不代表可以保证断联期间的业务行为。

## ISAPI V1

沿用 [ISAPI 的认证和错误约定](isapi.md)。只有已收养、在线、配置完成且管理通道空闲的匹配设备可以写入。LuCI 走已有的 `tpac.fleet` 写权限。读取不要求写权限。

`GET /ISAPI/TPAC/V1/aps` 和 `GET /ISAPI/TPAC/V1/radio/measurements` 均在设备条目中返回 `ap_maintenance`。下面是结构示例。

```json
{
  "supported": true,
  "settings": {"keepalive": 40, "offline_selfmanage": false},
  "status": "confirmed",
  "last_contact": 1767225710,
  "since_contact": 12,
  "echo_interval": 40.1,
  "history": [
    {"at": 1767225600, "event": "dtls_established"},
    {"at": 1767225500, "event": "channel_timeout"}
  ],
  "offline_management": null
}
```

- `supported` 表示型号、硬件和固件符合当前适配条件，且控制器存储可用。实际写入还会检查在线状态和任务冲突。
- `settings` 仅含控制器已保存的显式覆盖。不存在的键表示使用默认行为。设备升级后若不再匹配，保留原覆盖但停止下发。
- `last_contact` 和 `history[].at` 是 Unix 时间戳，`since_contact`、`echo_interval` 单位为秒。缺少有效观测时返回 `null`。同一心跳重传不重复计时。最近两次心跳的间隔会受到其他控制消息影响。
- `history` 最多显示最近 4 条控制通道建立、AP 关闭通道或会话超时记录。超时是控制器作出的失联判断，不能据此确定 AP 进入自管理的时刻。
- `offline_management` 表示实际自管理状态。该固件缺少可靠回读，固定返回 `null`。设置中的 `offline_selfmanage` 只表示允许或禁止。

`POST /ISAPI/TPAC/V1/operations` 支持单独提交任意一项，也可在同一个请求中提交两项。示例使用文档示例地址，需替换为自己的 AP 标识。

```json
{
  "action": "ap_maintenance",
  "payload": {
    "identity": "02:00:00:11:22:33",
    "keepalive": 40,
    "offline_selfmanage": false
  }
}
```

`keepalive` 只接受整数，`offline_selfmanage` 只接受布尔值。任一字段显式传 `null` 将向 AP 写回对应默认值，成功后删除这一项覆盖。省略字段会保留原设置。

成功入队会先返回 `{"ok":true,"status":"pending","transaction":81}`，随后查询设备的 `ap_maintenance.status`。

| 状态 | 处理 |
| --- | --- |
| `pending` | 已入队或正在等待 AP 确认 |
| `confirmed` | 当前连接收到匹配事务的成功响应，控制器已保存。仍需从终端验证业务效果 |
| `sent` | 已在重连配置响应中附加覆盖，协议没有这两个字段的单独回读 |
| `failed` | AP 拒绝请求或响应缺少成功结果码，保留上次保存的设置 |
| `timeout` | 未收到有效确认，AP 端结果未知，保留上次保存的设置 |
| `unsaved` | AP 已接受，控制器保存失败。修复存储后重新应用，并核实 AP 状态 |
| `interrupted` 或 `null` | 会话已切换或没有本会话的操作结果。重新读取设备信息 |

管理设置独立于 WLAN、端口和射频事务。成功后仅保存该 AP 的覆盖值。超时、断线和重连均不触发自动重启。会话超时下限按已设保活间隔的四倍取值，并保留控制器已有的更长超时。此下限仅用于控制器回收会话。

## 固件证据

依据为 AC100 V4 1.4.3 的 `uac`、目标 AP 的 `WTP` 与同一固件内的 `MANAGER`。下表使用文件 SHA-256 前缀和 ELF 虚拟地址，便于复核。适配条件由 `radio.supported()` 统一判断，未覆盖机型显示连接记录，不启用写入。

| 文件 | 入口 | 静态观察 |
| --- | --- | --- |
| 原厂 AC 的 `apmng_set.htm` | 第 92、390、1157、1232 行 | 保活输入初值为 30，范围为 20～80 秒。离线自管理单选项初值为关闭 |
| `uac` · `ddc30fd8` | `_apmngr_ap_cfg_update_sql_gene` · `0x545e58` | 设备记录的偏移 `0xa8` 是 AP 保活值，`0xaa`、`0xac` 属于客户端参数，`0xb0` 对应离线策略 |
| 同上 | `_apmngr_pkt_element_encap` · `0x555818`，`_apmngr_pkt_config_status_req_listen` · `0x55516c` | 该方言的计时器元素类型是 `0x0c`、长度为 2。首字节固定为 `0x14`，第二字节为 AP 保活秒数 |
| 同上 | `cw_priv_ap_offline_mngr_create` · `0x5a6c98`，`cw_priv_ap_offline_mngr_assemble` · `0x5a6ae4` | 私有子类型 `0x3c` 为 24 字节，按大端写入六个 32 位整数。AC 封装函数将开关、300、四个零依次填入 |
| `WTP` · `60cffb6c` | `CWParseConfigureResponseMessage` · `0x4237ec`，`CWSaveConfigureResponseMessage` · `0x422e70` | 跳转表 `0x5c4d70` 第 12 项跳到 `0x423bc0` 并调用 `CWParseCWTimers`。重连响应能写入保活及私有 `0x3c` |
| 同上 | `CWParseTimerUpdateReqValue` · `0x4421ac`，`CWManageTimerUpdate` · `0x441c5c`，`CWResetTimers` · `0x42d6ec` | 在线更新读取两个字节。第二字节写入 `gEchoInterval`，更新后重置心跳定时器。线程 `handleFun` · `0x438be8` 加到秒字段 |
| 同上 | `CWCheckVendorElemLen` · `0x43dbd0`，`CWParseVendorPayload` · `0x43fa9c`，`CWSaveConfigurationUpdateRequest` · `0x42b89c` | `0x3c` 读取 32、32、128 位。首项写 `gAPOfflineSelfMng`，次项写 RSSI 上报周期并重启该定时器。目标固件初值为 30 秒，传零也会回退到 30 秒 |
| 同上 | `CWWTPEnterRun` · `0x42fdc4`，`CWWTPManageGenericRunMessage` · `0x42ee4c` | 未配置超时计数时取 5，等待超时也使用五倍心跳间隔。收到事件响应或 Echo 响应会清零计数 |
| 同上 | `CWWtpReset` · `0x414cbc`，`CWWtpSendUnAssociateNotice` · `0x45c684` | 退出运行态后通知管理进程，内部消息号为 11 |
| `MANAGER` · `d34095f3` | `MgrProcessWtpMessage` · `0x401910` | 若尚有其他关联进程，更新接管路径。若没有，给原进程发送内部消息 9 |
| `WTP` · `60cffb6c` | `CWWtpProcessWtpMessage` · `0x45d080`，`CWOpenOfflineSelfManage` · `0x441e90` | 收到内部消息 9 且策略非零时进入自管理，按射频重载接入策略并停用本机 Portal |
| 同上 | `CWSaveWTPEventResponse` · `0x426274`，`CWCloseOfflineSelfManage` · `0x441dd0` | 现有重连协商的私有 `0x40` 动作 3 与 4 均退出自管理并恢复 Portal，之后分别保留或重建配置 |

**适配决策。** 离线开关与 RSSI 周期共用一个不可拆分的字段。显式修改离线策略时，TPAC 使用目标 AP 的 30 秒 RSSI 初值，避免延长到原厂 AC 的 300 秒后导致客户端状态陈旧。单独改保活时完全省略私有 `0x3c`。既有控制通道没有提供 RSSI 周期回读，因此无法还原其他控制器设置过的非默认上报周期。

**时延推断。** 在无其他响应、无备用进程且采用默认计数时，30 秒乘 5 可作为静默超时的观测窗口。主动断开、收到其他控制消息、备用管理进程接管都会改变时间。不能据此承诺 150 秒时必定进入离线自管理，也不能把它当作重连恢复时间。

## 验收边界

本地测试见 `tests/test_maintenance.py` 和 `tests/test_port_ui.js`。它们覆盖报文结构、上下限、错误或迟到响应、持久化、重连、操作互斥、权限和草稿保留。实机需要另行检查以下场景。

| 场景 | 检查方式 |
| --- | --- |
| 控制器在线 | 记录原有覆盖，单独更改心跳间隔，确认 ACK 并观察至少两次独立 Echo。检查两个频段、现有终端和 VLAN |
| 短暂失联 | 在隔离测试环境中短暂中断控制通道，保留数据网络。分别记录控制事件、现有终端连续探测和新终端接入 |
| 长时间失联 | 分别验证关闭、开启两种策略。持续观测至 AP 的管理状态确实变化，核对访客认证、隔离、DHCP、VLAN 和频段广播 |
| 重新接管 | 恢复控制器，确认重新建立通道、保留或重建分支、双频接入及 VLAN，再按原记录恢复覆盖 |

缺少终端侧探测时只能记录管理面结果。身份认证变化和业务连续性需要独立实测。

## 单台实机记录

在隔离的 PSK 测试网将保活从 30 秒改为 20 秒，再恢复到 30 秒。控制器记录的相邻 Echo 间隔随之变化。开启离线自管理后暂停控制进程 175 秒，保留路由、DHCP 和防火墙服务。

- 前 121 秒，5 GHz 现有连接收到 38/39 次网关应答。
- 在控制器仍暂停时，使用同一台终端切至 2.4 GHz 的 VLAN 208，获得对应地址。首次网关验证 6/6，公网 HTTPS 返回 200。后续网关验证 16/16。
- 恢复控制进程后约 3 秒重建管理通道，接管期有两次网关探测超时，约 11 秒时恢复应答，约 24 秒完成配置核对。随后撤销测试覆盖并核对 30 秒保活。

这些数据来自一次受控测试。AP 没有上报离线自管理开关的当前值，无法由上述时刻确定进入自管理的准确秒数。本次未覆盖企业认证、访客认证及所有关闭策略的失联分支。

## 频段导航

在「接入点 → 管理 → 控制连接 · 频段导航」展开频段导航。要让双频终端可选两个频段，请使用相同的空口 SSID、认证及接入策略。此设置对整台 AP 生效。终端选择频段，控制器不会为此强制下线。

在现有 operations 请求中使用 `action=ap_maintenance`。在 payload 内和 identity 同级提交完整的 `steering` 对象，例如 `{"enabled":true,"threshold":20,"difference":4,"failures":10}`。依次为启用、5 GHz 客户端阈值（2–40）、客户端数差值（1–8）、最多拒绝次数（0–100）。省略保留现状，传 null 下发控制器默认值并清除覆盖。ACK 表示 AP 接受，无法据此推断客户端已切换或驱动已回读。详见[漫游与协同](mobility-evidence.md)。
