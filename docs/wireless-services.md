# SSID 编码、槽位、MAC 准入与组播

在「无线配置」里打开某张配置的「高级」，先选择要修改的 SSID。「常规」可选择名称编码，「高级」可展开 MAC 准入和 IGMP 侦听。双频同名且设置一致时共用编辑项。编码、名单或其他高级参数有差异时，按频段独立编辑。停用 MAC 准入时可选择保留名单。GBK 名称下显示准备下发的十六进制字节和 UTF-8 长度，实际广播仍需终端核对。「管理 AP」逐台显示本次分配后的槽位用量。

## 生效范围

| 功能 | 控制器行为 | 核对方法 |
| --- | --- | --- |
| SSID 编码 | 默认 UTF-8。GBK 需要本机编解码器及受支持的 AP。配置文件里的名称保留 Unicode 文本，发给 AP 的名称按所选编码生成 | 比较控制器配置、AP 回报和实际扫描到的 SSID 原始字节。终端显示的文字还受其编码识别方式影响 |
| 额外 WLAN | 每块射频单独分配，优先保留已有业务的槽位。停用的 WLAN 不占槽位 | 对照每台 AP 的 `slot_usage`、实际 WLAN 清单和扫描结果 |
| MAC 准入 | 控制器在线时，在 AP 发起的新关联请求中按 AP、射频、WLAN 和 MAC 判断。仅改名单不会重建 SSID，也不会立即断开已有连接 | 主动重连后核对关联结果和日志，同时检查同一 VLAN 上另一个 SSID |
| IGMP 侦听 | 当前固件只展示 OpenWrt 网桥状态，未开放 AP 侧写入。查看不会更改网桥、VLAN 或其他 SSID | 展开 IGMP 侦听，核对各网桥的侦听、查询器和 VLAN 过滤状态。未读到的字段显示为「未知」 |

GBK 和 MAC 准入按具体型号、硬件版本和固件校验。若无线配置包含多个 AP，控制器会检查所有启用该配置的成员。未验证的组合会阻止应用。开启 MAC 准入前先保留一种可用的管理方式。AP 进入离线自管理后无法依赖控制器准入，终端更换私有地址后也需要更新名单。需要隔离不同业务时仍要配置认证、VLAN 和防火墙。

## ISAPI 调用

以下路径相对于 `/ISAPI/TPAC/V1`，鉴权和完整字段见 [ISAPI 开发文档](isapi.md)。先读 `GET /profiles` 和 `GET /aps/{identity}`。前者返回配置的逻辑槽位，后者返回这台 AP 实际分配的槽位。旧固件的双频对应关系可能不同，写入时使用前者的键。

### 预览

`POST /diagnostics` 的请求体为 `{"action":"ssid_size","payload":{"ssid":"中文","encoding":"gbk"}}`。该例返回 `{"ok":true,"bytes":4,"valid":true}`。不能编码时返回错误，超长则返回实际长度和 `valid:false`。保存时控制器重新校验 1 至 32 字节、可逆编码及同频冲突。相同文字或相同广播字节均视为冲突。

| action | payload | 返回 |
| --- | --- | --- |
| `capabilities` | `{}` | `devices[].features` 中的 `gbk`、`mac_acl`、`extra_slots`、`igmp` 提供 `writable` 标志。以各射频 `slots` 的容量为准 |
| `admission` | `{"ssid":"Office","mode":"deny","deny":["02:00:00:00:00:01"]}` | 按 SSID 名称匹配在线终端，返回受影响的 `affected` 和本地管理地址 `private`。不会保存或断开终端。LuCI 在编辑时还会限定目标 AP 及频段 |
| `igmp` | `{}` | `writable:false`，`bridges[]` 含 `name`、`multicast_snooping`、`multicast_querier`、`vlan_filtering`。三项状态均为布尔值或 `null` |

### 局部修改与撤销

例如给独立的 5 GHz 网络设置拒绝名单，向 `POST /profile_options` 发送以下内容。请将配置名、逻辑槽位和 MAC 替换为本地测试值。

```json
{
  "name": "Office",
  "options": {
    "wlans": {
      "radio2_wlan2": {
        "mac_mode": "deny",
        "mac_list": ["02:00:00:00:00:01"]
      }
    }
  }
}
```

- `deny` 拒绝名单内的地址，`allow` 仅允许名单内的地址。一个网络只能选用一种规则，启用时名单至少 1 条、最多 256 条。控制器忽略大小写，拒绝重复、组播和全零地址。预览时同一地址出现在允许和拒绝名单中会报错。
- 用 `{"mac_mode":"off","mac_list":[]}` 关闭并清空规则。拒绝事件为 `client_admission_denied`，同一 AP 会话、WLAN 和 MAC 在 30 秒内重复拒绝只记一次，所有关联请求仍独立判定。
- 用 `{"ssid":"测试网","encoding":"gbk"}` 修改名称和编码。改回 UTF-8 时需再次确认长度。编码变更会改变空中名称的字节，可能需要重新连接。双频合一时两个逻辑槽位的设置应一致。

### 槽位

`GET /aps/{identity}` 的 `slot_usage["1"]` 对应 2.4 GHz，`slot_usage["2"]` 对应 5 GHz。每项含 `used`、`free`、`limit` 和编号数组 `assigned`、`available`、`reserved`。这是控制器的分配快照，AP 的实际执行结果还需结合下发状态及回报核实。

控制器按 JOIN 信息或机型库解析每频段容量，当前协议实现每频段最多 8 项。无可靠容量时默认上限 7，保留编号 8。已知单频设备缺少的频段上限为 0。旧固件的首个自定义双频组合优先使用兼容位置。其他 SSID 先按原名称和频段保留位置，再给新业务分配空位。容量不足时整次分配失败，已有配置保留。

## 固件依据

比对对象为 TL-AC100 V4.0 1.4.3（20240715）的 `uac` 和 TL-AP1308GI-PoE V2 1.0.2 Build 20180831 Rel.15 的 `WTP`。下表为这两份程序的虚拟地址。其他固件需要单独核对接收和执行路径。

| 证据 | 观察结果 | 实现边界 |
| --- | --- | --- |
| AC `_uac_wserv_jcs_add` 0x5e410c、`wserv_db_ssid_utf8_to_gbk` 0x5f47ac。AP `CWParseAddWlanValue` 0x442ca0 | 原厂服务配置 `ssid_code_type` 取 1 或 2，分别对应 UTF-8、GBK。AP 的 0x400 元素在 19 字节头之后接收最多 32 字节的 SSID | 用显式编码保存和下发。AP 清单直接比对原始字节，避免一段字节能被两种编码同时解码时误判 |
| AP `capwapWlanWlanId2Index` 0x44dcb4、`CWManageVlanMacInfo` 0x44681c | 每射频的 WLAN 表有 8 项。厂商子类型 0x3f 通过 VLAN 找 WLAN，同一 VLAN 可命中多个 SSID | 表容量提供上限，不能证明全部槽位已通过终端测试。按 SSID 准入不使用 VLAN 级规则 |
| AC `mac_auth_wsta_callback_sta_check` 0x451380、`_uac_wsta_do_check` 0x634250、`_uac_wsta_pkt_associcate` 0x6347c4 | AC 从 AP、射频和 WLAN 找到服务并核验 MAC。拒绝时标准结果元素 33 为 21，厂商结果 4 的状态为 37。放行时两者均为 0 | 只响应当前的关联请求，保留事务号、目标和原始关联上下文 |
| AP `CWParseVendorPayload` 0x43fa9c、`CWSaveWTPEventResponse` 0x426274、`_handle_res_for_local` 0x425ef0、`CWAssembleLocalResponse` 0x419634、`send_to_wifi` 0x4259d8 | AP 解析厂商结果 4，将状态和上下文交给无线驱动 | 驱动是否执行需用实际终端重连验证。不能将拒绝日志当成终端侧验证 |
| AC `_uac_wserv_pkt_igmp_snooping_config_send` 0x5e7f58、`_uac_wserv_pkt_igmp_snooping_switch_send` 0x5e81fc、`cw_priv_igmp_snooping_config_by_ssid_assemble` 0x5b3340 | AC 使用 0x70–0x74 传递组播配置。0x71 包含数量及射频、WLAN、开关三元组。上述 V2 的厂商解析和配置应用路径均未找到对应处理分支 | 不向该 AP 发送这些配置。网桥状态从 OpenWrt 的 `/sys/class/net/*/bridge/` 读取，不据此判断某个 SSID 的侦听是否生效 |
| AP `capwapWlanAddVap` 0x453574，在 0x453a88 传入固定值 2。驱动 `umac.ko` 的 `.text+0x96188` 和 `wlan_set_param`（`.text+0x6b14`） | AP 本地创建虚拟接口时调用 `mcastenhance`。驱动将该私有参数 0x5e 转给内部参数 0x44，值 2 会设置组播增强状态。驱动还包含 `ieee80211_me_SnoopListTimer` | 能确认固件中存在本地组播处理路径。缺少可由控制器按 SSID 切换的字段、回读值和终端对照，因此不显示为已启用，也不把组播速率当成侦听开关 |

## 验证步骤

1. 本地运行 `python3 -B tests/test_wireless_services.py`、`node tests/test_advanced.js` 和 `node tests/test_profiles.js`，覆盖协议字段、拒绝与撤销、名单持久化、编码往返、同频冲突、满额与重用、桥接状态和界面提交。
2. 实机先记录原始配置和槽位。在空闲位置建立测试 SSID，切换 UTF-8 和 GBK，分别核对控制器记录、AP 清单与扫描字节。保存后再次编辑，确认编码保留。
3. 用同一终端记录初始接入和 DHCP，再启用拒绝名单，主动重连。检查关联失败、其他 SSID 可用、撤销后能重新获取地址。再用允许名单核对两台不同终端，保持管理链路独立。
4. 若后续固件能处理 AP 组播配置，再用同一应用同时验证加入、离开、跨 VLAN 隔离和普通单播对照。网桥开关、AP 确认和终端收包三项分别记录。

## 单台实机记录

- **SSID 与槽位**　在 2.4 GHz 的 WLAN 5 上新增临时中文网络，采用 WPA2-PSK 和 VLAN 208。GBK 名称编码后为 10 字节，AP 确认并报告 3 个 2.4 GHz WLAN 和 1 个 5 GHz WLAN。macOS 按名称连接没有找到这个 GBK 网络，扫描接口也没有提供可核实的原始 SSID 字节。只将编码改为 UTF-8 后，终端获得 VLAN 208 地址，网关探测 4/4。测试结束删除临时网络，原有 2+1 个 WLAN 恢复。GBK 仅验证控制器编码和设备配置，尚不能承诺终端可用。
- **槽位上限**　在一台已确认支持每频段 8 个 WLAN 的 AP 上，把 2.4 GHz 从 2 个增至 8 个，5 GHz 保留 1 个。AP 回报 8 和 1，控制器拒绝第 9 个绑定，原分配未变化。移除第 6 个槽位后 AP 回报 7 和 1，再次绑定新网络后复用了第 6 个槽位，其他网络的位置未变。这里核对的是 AP 回报的网络数与控制器的分配记录，没有逐个连接 8 个 SSID。
- **允许名单**　同一台终端在 VLAN 208 重新接入两条地址的允许名单，网关探测 6/6，公网 HTTPS 返回 200。移除该终端后已有会话保留，重新接入时收到拒绝。关闭准入并保留名单后可再次接入，回退检查仍提示名单依赖 0.4，清空名单后提示消失。另一条地址只用于构造规则，未使用第二台设备。
- **拒绝名单**　拒绝测试终端后，控制器记录拒绝，终端未能重新接入指定 5 GHz 网络。同一终端仍可接入 2.4 GHz 的 VLAN 208。清除拒绝规则后 5 GHz 恢复 DHCP，网关探测 6/6，公网 HTTPS 返回 200。多终端允许名单和漫游竞态仍需多机验证。
- **IGMP**　分别在 2.4 GHz 的 VLAN 208 和 5 GHz 的未标记网段做一次临时组播加入及离开。网关两侧均看到测试终端对应的 IGMPv3 成员状态变化。下表按接收应用的 UDP 包计数，两个频段各测一次，结果相同。测试网桥的侦听与查询器均为关闭状态，未改其配置。

| 观测阶段 | 同网段单播 | 同网段组播 | 从另一网段发出的同组地址数据 |
| --- | --- | --- | --- |
| 加入前 | 17/17 | 0/17 | 0/17 |
| 加入期间 | 35/35 | 35/35 | 0/35 |
| 离开后 | 25/25 | 0/25 | 0/25 |

终端协议栈会过滤未加入的组。以上只验证加入、离开、VLAN 间收包差异及单播对照，无法从应用层数据推断无线空口是否仍转发未订阅的流量。

## Mac 按名称连接中文 SSID

终端匹配广播的字节。比如“访客验证04”用 GBK 是 10 字节，UTF-8 是 14 字节。Mac 按 UTF-8 名称查找时可能无法匹配 GBK 网络。AP 确认配置只代表已接受下发，客户端能否找到并关联要另行检查。

在「无线配置 → 高级 → 常规」中选中目标无线网络，点击「改用 UTF-8」。核对字节数并保存应用，再让 Mac 按原来的中文名重新加入。此操作在原槽位替换编码，保留密码、VLAN 和准入规则。已接入的终端可能断开，仅支持 GBK 的终端可能需要保留原网络。沿用私有地址的设备也可能更换地址，请检查准入名单。超过 32 字节需先缩短名称，系统不会截断。纯 ASCII 名称无需转换。

本地原厂 AC 的无线服务表单将 UTF-8 和 GBK 分别标为 1 和 2。检查 TL-AC100 V4 的组包函数发现，类型 2 调用 wserv_db_ssid_utf8_to_gbk，类型 1 直接复制。测试 AP 的 CWParseAddWlanValue 按收到的字节长度复制至多 32 字节。TPAC 保留这两种行为，不会擅自改写既有 GBK 网络。

复核时先等待 AP 确认，再核对终端实际接入的 SSID、槽位、DHCP 租约和网关。macOS 的 networksetup 返回成功也可能仍然连接原网络。测试中“TPAC-小学25”的 GBK 字节与另一串 UTF-8 文本相同，按匹配字节可成功关联，按原文字的 UTF-8 字节无法关联。这个对照用于验证字节匹配，不建议用乱码命名网络。

SSID 编码预检 `diagnostics/ssid_size` 的响应另含 `utf8_differs` 和 `utf8_fits`，分别表示所选编码产生的字节是否不同于同名 UTF-8、转换后是否在 32 字节内。预检不会改写配置。
