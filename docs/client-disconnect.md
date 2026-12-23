# 让单个无线客户端下线

在「客户端」中打开一台在线设备，展开「会话诊断」，点击「强制下线」。确认框会显示客户端 MAC、无线网络和当前接入点。确认后只断开这一次连接，设备仍能自动重连。操作不会新增黑名单，也不会重建 SSID、重启 AP 或修改其他客户端的配置。

只读账号没有操作按钮。需要已收养且在线的适配 AP、当前关联会话、近期 AP 终端报告和空闲控制通道。系统重启后恢复的缓存、DHCP 地址、网桥转发表和 SSID 总人数都不足以单独授权这项操作。正在漫游、已经离开但仍处于列表宽限期的终端不能操作。

## ISAPI V1

路径均相对于 `/ISAPI/TPAC/V1`，鉴权和常规错误见 [ISAPI 文档](isapi.md)。LuCI 使用写权限方法 `tpac.client_disconnect`。只读的 `tpac.diagnostics` 无法触发下线。

1. 读取 `GET /clients/{mac}/sessions`。仅在 `current.disconnect_available` 为真时操作。保留本次返回的 `current.ap` 和 `current.session`，向管理员展示当前客户端、接入点和 SSID。
2. 确认后调用 `POST /clients/{mac}/disconnect`。使用原样读取的 AP 标识和会话。无需提交射频、WLAN 或 SSID。接口拒绝额外的控制参数。
3. 重新读取 `GET /clients/{mac}/sessions` 的顶层 `disconnect`，或查看「日志」中的客户端记录。客户端从在线列表消失后仍可在短时间内读取最近结果。日志不保存会话令牌。

请求体示例使用虚构标识。

```json
{
  "ap": "02:00:00:00:00:01",
  "session": "0123456789abcdef0123456789abcdef"
}
```

HTTP 200 的 `ok` 表示请求已登记。`duplicate` 为真表示本次复用了同一会话的记录。成功登记不能证明终端已经离线。请求到达时、控制循环实际发送前各校验一次。排队超过 3 秒、AP 重新加入、射频或 WLAN 改变、发现新的关联请求，都会取消过时的操作。

| `disconnect.state` | 已观察到的情况 |
| --- | --- |
| `queued` | 已排队，尚未下发 |
| `sent` | 已向接入点发送一次请求 |
| `accepted` | AP 已转交无线模块，仍在等待终端离开 |
| `left` | 收到原 AP、原射频及原 WLAN 的离开报告 |
| `reconnected` | 观察到该终端在原 AP 上建立新会话 |
| `roamed` | 观察到该终端在其他 AP 上建立新会话 |
| `cancelled` | 发送前校验失败，未下发 |
| `rejected` | AP 返回非零结果码 |
| `unconfirmed` | 发送发生异常，或下发后 15 秒内未收到可确认的终端事件 |

`disconnect.result` 是匹配的 AP 回执码，未收到时为空。`at` 是登记时间，单位为 Unix 秒。AP 对终端离开的上报没有管理员请求编号，日志仅记载先后顺序。普通的离线事件仍为 `sta_disassoc`。系统不因单个成功回执就删除客户端，也不在超时、重连或守护进程重启后重放命令。

HTTP 400 表示 MAC 或参数不合法。HTTP 409 表示当前 AP、会话、固件或忙闲状态不满足条件。重新读取客户端状态，确认目标后再决定是否操作。不要自动将旧请求改投新的接入点。

## 固件依据和适配边界

控制器适配范围按 [radio.MODEL](../tpac/files/usr/lib/tpac/radio.py) 的型号、硬件和固件构建精确匹配。厂商程序的静态证据只确认协议字段和响应语义，其他构建需独立验收。下表使用本地样本的 SHA-256 前缀与虚拟地址，仓库不含厂商固件或反编译代码。

| 程序 | 管理流程 |
| --- | --- |
| AC `uac` · `ddc30fd8aa14` | `_uac_wsta_jcs_del_by_mac`（0x630ce8）按当前终端记录调用 `_uac_wsta_del_cb`（0x630f20），选择其 AP、射频和单一 MAC |
| AP `WTP` · `60cffb6c0eee` | `CWWTPManageRunAcRequestMessage`（0x42e330）、`CWParseStationConfigurationRequest`（0x4279ac）和 `CWParseDelStation`（0x41a480）接收 Station Configuration Request 25 中的 Delete Station 元素 18 |
| 同一 AP | `CWSaveStationConfigurationRequest`（0x425d44）调用 `CWAssembleStaCfgLocalResponse`（0x419404）转交无线模块。`CWAssembleStationConfigurationResponse`（0x42a210）返回 26 和 Result Code。无线模块收件早于实际离线 |

[控制器实现](../tpac/files/usr/lib/tpac/client_disconnect.py) 通过现有受管会话发送。协议直接使用射频和 MAC，WLAN、会话校验由控制器完成。控制器只能依据发送前收到的最新上报判断终端所在位置。该操作不用于自动负载均衡或接入控制。

## 复测

- 运行 `python3 -B tests/test_diagnostics.py` 和 `node tests/test_disconnect.js`，覆盖会话变更、排队超时、回执乱序、重复提交、权限、取消和状态刷新。
- 使用可中断连接的测试客户端，记录其 AP、SSID 和会话。如果存在另一台终端，同时观察另一台的关联是否持续。确认操作后观察回执与离开报告。终端若自动重连，核对新旧会话不同、没有再次下发且仍能接入。
- 再次提交旧会话应返回冲突。核对日志里只有一次管理员下发，并确认 AP 管理连接未重建。测试结束无需移除任何黑名单规则。

## 单台实机记录

在 5 GHz 上对在线终端的当前会话执行一次下线。控制器收到了离开报告，终端约 14 秒后自动重新接入。关联恢复后未再次下发旧操作。这个动作只结束该次连接，需要持续限制接入时请使用 [MAC 准入](wireless-services.md)。两台独立终端同时在线时对其他终端的影响仍需单独核实。
