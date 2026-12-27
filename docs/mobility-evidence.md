# 漫游、接入与免探针协同

依据 TL-AC100 V4 1.4.3 的 uac、Web 管理页面和[旧版 WTP 样本](rrm-firmware.md)核对。下面区分控制器报文、设备声明与空口生效。

## 漫游开关

AC 的 `_wsta_roam_read_config`（0x480fe8）从 apmng_roam 的 roam 段读取三个独立开关。`_wsta_intelligent_roam_ctl_packet_create`（0x489464）组装厂商元素 0x57，`cw_priv_roaming_control_assemble`（0x5bcb9c）顺序写入，dump（0x5bc95c）确认前三字节为 k、v、r。TPAC 内置模板的 36 字节负载以 01 01 00 开始。没有恢复出厂后的 AC 配置快照，不能据此认定所有原厂版本的出厂值。

- 802.11k 让客户端获取邻居信息。旧 WTP 在创建 VAP 时本地设置 rrm 1，未必向 AC 报告。
- 802.11v 可提供候选切换建议，终端可以不接受。驱动包含 WNM 符号也不能证明已经启用 BSS Transition。
- 802.11r 涉及快速切换认证。原厂 apmng_roaming.htm 在开启时检查不支持的 AP，并要求再次确认，另有按 radioCount 隐藏 r 的逻辑。混合型号兼容性是合理解释，厂商没有在这里说明出厂策略理由。能力 0x19 只证明漫游控制入口，不能证明 FT 协商成功。未声明时过滤 0x57。

0x58 的 trigger_dump 标明每站 MAC、WLAN、RSSI、频段模式与邻居数，随后每邻居 9 字节为 BSSID、RCPI、RSNI、信道。仅按当前会话、射频、信道、终端和 WLAN 匹配，30 秒过期，不把 RCPI 当 dBm，不把邻居当已确认目标。常规测量接口不导出终端表。接入诊断的 mobility 返回 neighbors 和候选。目标比较空口字节、准入名单、认证和 VLAN。只有移动后两端客户端数差值缩小才标记 relieves_load。评分不自动踢人。

## 原厂控制路径

| 功能 | 协议与实现范围 |
| --- | --- |
| 频段导航 | AC band_navigation_packet_send 0x55f040 → 消息 7、元素 37、子类型 0x3a。WTP CWParseVendorPayload 0x43fa9c 和两个配置保存入口都解析此值。CWManageBandSteeringCfg 0x444214 → 操作 0x1e → capwapWlanBandSteeringSet 0x458be8。四个字节对应 enable、limit、gap、reject，范围同时核对 Web 输入和驱动调用前的限幅。沿用 TPAC 模板 1/20/4/10。仅在已验证固件允许写入，在线请求成功后保存，重新连接时替换原模板。 |
| 会话负载均衡 | balance_packet_send 0x45802c 使用 0x26（消息掩码与开关掩码）及 0x3e（RSSI 阈值）。balance_allow_sta_conect_wtp 0x45a040 进入按会话判定，balance_sta_connect_wtp_by_session 0x457b40 查询终端记录。缺少完整的接入时序与失败放行验证，保留评估，不发送拒绝命令。 |
| IGMP | snooping 和 query 开关分别走 0x71 和 0x73。旧版 CWParseVendorPayload 未找到对应分支。diagnostics 的 igmp 在 Linux 网桥通过 RTM_GETMDB 读取 IPv4 组播表，返回 members，按端口及已知 VID 展示，每桥最多 64 条。缺字段为不可读，空列表为没有记录。不能证明 AP 侧 IGMP 或无线组播转单播生效。 |
| 免探针协同 | 仅对有 RRM 互测且能确认射频状态的设备，从同组同频段 10 秒内的 0x5d 报告提取双向重叠关系。仅自动策略可入选，排除冻结及未验证档位。优先降低受管邻居的频谱重叠，其次参考 TPC，每组每频段仅提示一步。未获得轮次编号、外部干扰及下发后覆盖保障前，不触发无人值守写入。无互测时保留 AP 本地选频。 |

## 实机验收

分别记录同名双频首次接入、不同负载下重复关联、两 AP 移动前后的 BSSID 与中断。检查邻居请求与响应、切换建议与答复、FT 实际协商。按 VLAN 对照加入和离开组播前后的端口表及数据流。以两台以上支持互测的设备验证配对与超时，三邻居功率基准需要至少四台。不要以控制报文 ACK、静态符号或单台 AP 代替上述结果。
