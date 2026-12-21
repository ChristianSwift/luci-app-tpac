# TPAC ISAPI V1

机器可读控制面。默认仅监听 `127.0.0.1`（UCI `isapi_bind` / `isapi_port`，默认端口 `8746`）。  
本阶段实现完整 API；**不做** Home Assistant 集成本体（后期可直连同一套接口）。

## 鉴权

- UCI `option isapi_token` 非空时要求（请求头名大小写不敏感）：
  - `X-TPAC-Token: <token>`，或
  - `Authorization: Bearer <token>`
- 开放局域网绑定（非 `127.0.0.1` / `::1`）时**必须**配置 token；`tpacd` 启动时强制检查。

## 约定

- Base：`http://<bind>:<port>/ISAPI/TPAC/V1`
- 请求/响应：`application/json; charset=utf-8`
- 成功：HTTP 2xx + JSON 对象
- 失败：

```json
{ "ok": false, "error": "<code>", "message": "<human readable>" }
```

| HTTP | error | 含义 |
|------|-------|------|
| 400 | `bad_request` / `bad_json` / `bad_image` | 参数或正文错误 |
| 401 | `unauthorized` | token 无效 |
| 404 | `not_found` | 路由或资源不存在 |
| 409 | `not_ready` / `refused` | AP 未收养/未连接，或拒绝操作 |
| 500 | `internal` / `dhcp_sync_failed` | 服务端错误 |

破坏性变更将升为 `/ISAPI/TPAC/V2`；V1 保留兼容期说明。

## 端点

### 状态与发现

| Method | Path | 说明 |
|--------|------|------|
| GET | `/status` | 守护进程摘要（adopted/connected/profiles/counters） |
| GET | `/discovery` | 未收养设备 |
| GET | `/sessions` | DTLS 会话与计数器 |

### AP / SSID / 客户端

| Method | Path | 说明 |
|--------|------|------|
| GET | `/aps` | 全部 AP（含 stations、LED、country、apply 状态） |
| GET | `/aps/{identity}` | 单个 AP |
| GET | `/ssids` | 聚合 SSID 与客户端计数 |
| GET | `/clients` | 当前客户端（含友好名称） |
| GET | `/clients/names` | 客户端命名表 |
| PUT | `/clients/names` | body: `{ "mac", "name" }` |
| GET | `/events?since=N` | 事件流（join/leave/roam 等），`since` 为序号 |

### Profiles

| Method | Path | Body / 说明 |
|--------|------|-------------|
| GET | `/profiles` | 列表，双频配置的 `dual_mode` 为 `unified` 或 `split`，其他为 null |
| POST | `/profiles` | `{ "name", "wlans": { slot: {...} }, "replace"?, "push"? }` |
| PUT | `/profiles/{name}` | 同上 |
| DELETE | `/profiles/{name}` | 删除（不可删 `default`） |
| GET | `/profiles/export` | `tpac-profiles` 格式（含明文密码） |
| POST | `/profiles/import` | 导入 JSON（同名覆盖） |

WLAN 字段对齐上游：`ssid`, `password`, `vlan`, `security`, `auth`, `cipher`, `hidden`, `enabled`。

### 控制（对齐上游 services）

| Method | Path | Body |
|--------|------|------|
| POST | `/adopt` | `{ "identity" }` |
| POST | `/forget` | `{ "identity" }` |
| POST | `/assign_profiles` | `{ "identity", "names": ["default", ...] }` |
| POST | `/reboot` | `{ "identity" }` |
| POST | `/factory_reset` | `{ "identity" }` |
| POST | `/set_country` | `{ "identity", "country" }` （如 `CN`） |
| POST | `/led` | `{ "identity", "on": true\|false }` |
| POST | `/check_ap_update` | `{ "device"\|"identity" }` |
| POST | `/upgrade_ap` | `{ "device", "package", "identifier"? }` |
| GET | `/upgrade_status?identity=` | 升级进度 |

固件包目录：`/etc/tpac/firmware/`。`package` 只能是该目录下的文件名（禁止 `..`/绝对路径）。
`check_ap_update` 会从 TP-LINK 资源中心检索并下载 zip，校验签名，并写入 `<zip>.meta.json`（model/hardware）。
`upgrade_ap` 要求包与目标 AP 的 model/hardware 匹配；无元数据时拒绝上传。

### DHCP

| Method | Path | 说明 |
|--------|------|------|
| GET | `/dhcp/status` | 当前 UCI dhcp 视图 + TPAC 所有权记录 |
| POST | `/dhcp/sync` | 幂等写入 `138,<ip>` 与 `60,<vendor>`；只管理本应用写入项 |
| POST | `/dhcp/cleanup` | 手动清理本应用写入项 |

关闭 `dhcp_assist` 时 `sync` 会撤销此前登记的托管项。`dhcp_scope` 默认为 `network`。设为 `tag` 后，仅向选定网络中厂商标识为 TP-LINK 且请求选项 138 的客户端下发发现参数。状态中的 `scope` 表示所选模式，`applied` 表示规则已同步。

## 示例

```bash
curl -s http://127.0.0.1:8746/ISAPI/TPAC/V1/status
curl -s -X POST http://127.0.0.1:8746/ISAPI/TPAC/V1/adopt \
  -H 'Content-Type: application/json' \
  -d '{"identity":"80:ae:54:81:86:60"}'
```

带 token：

```bash
curl -s http://127.0.0.1:8746/ISAPI/TPAC/V1/aps \
  -H 'X-TPAC-Token: secret'
```

## LuCI / rpcd

`luci-app-tpac` 的 rpcd 插件 `/usr/libexec/rpcd/tpac` 将 ubus 方法转发到上述 ISAPI，不重复实现业务逻辑。

## 后期 Home Assistant

HA 可使用 REST / RESTful / 自定义集成直连 ISAPI；勿再嵌入 CAPWAP。建议：

1. 将 `isapi_bind` 设为局域网地址并配置强 token；或
2. 经反向代理做 TLS 终结。


### 双频无线配置

POST /profiles 允许以 `2.4GHz` 和 `5GHz` 作为 wlans 的键，各自包含 ssid、password 和可选的 vlan。两个 SSID 相同即为双频合一。单频编辑仅对分开的双频配置开放，设置 `edit_band=true` 并只提交一个频段的 ssid 和可选的 password。更新时未填写密码和 VLAN 会沿用各频段原值。设置 `push=true` 向已绑定 AP 下发。物理槽位由控制器逐台分配，旧版槽位请求仍可使用。

### 无线高级设置和产品图

`POST /profile_options` 接受局部更新。槽位名来自 `GET /profiles`。同名双频应同时提交一致的安全参数。留空保留同类型密钥，切换认证模式需要新密钥。配置列表不返回密钥，导出文件包含密钥，须妥善保管。

```json
{
  "name": "Office",
  "options": {
    "auto_bind": false,
    "wlans": {
      "radio1_wlan2": {
        "isolate": true, "max_clients": 32, "rekey": 3600,
        "bandwidth": "shared", "upstream": 8000, "downstream": 16000
      }
    }
  }
}
```

`extend_band: true` 将已有单频网络复制到另一频段。可用字段及硬件限制见[无线配置对照](wireless-advanced.md)。自动绑定属于控制器的 AP 分配状态，导入配置文件不会启用自动绑定。

`POST /product_photo` 接受 `{"model":"TL-AP1308GI-PoE"}`，返回 Base64 编码的 PNG 字段 `png`，无法匹配时返回空字符串。只查询内置产品目录。

## 仪表盘

`GET /dashboard` 返回 Vantage v1 只读状态卡，鉴权规则同上。`items` 包含在线、离线、待收养 AP 数量，无线客户端总数、2.4 GHz 和 5 GHz 客户端数、已启用配置数和已确认无线配置的 AP 数量。客户端只统计在线 AP，按 MAC 去重，频段未知时仅计入总数。已启用配置包括至少有一个启用 WLAN 的配置。确认数以在线 AP 为分母，表示控制器收到的确认，无法证明实际广播。响应不含地址、设备清单或无线配置。

## 接入点别名

`POST /ap_alias` 接受 `{"identity":"02:00:00:00:00:01","alias":"会议室"}`，成功返回 `{"ok":true,"alias":"会议室"}`。仅适用于已收养 AP。名称去除首尾空格后最多 32 个可显示字符。发送空字符串清除别名，缺失字段返回 400。LuCI 使用仅写权限下的 `tpac.ap_alias`。

`GET /aps` 和 `GET /aps/<identity>` 提供 `alias`。`GET /clients` 的 `ap_alias` 对应客户端所属 AP。`GET /events` 中 `ap_alias` 与 `client_ap_alias` 分别对应事件标识和 `data.ap`，读取时取当前名称。设备标识、型号、客户端名称和摘要接口不变。
