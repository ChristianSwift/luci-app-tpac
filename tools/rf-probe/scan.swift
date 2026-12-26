// Run on the probe Mac. No SSIDs, BSSIDs or beacon payloads leave this process.
import CoreWLAN
import Foundation

guard CommandLine.arguments.count >= 2,
      let wifi = CWWiFiClient.shared().interface(withName: CommandLine.arguments[1]),
      let active = wifi.wlanChannel(), active.channelNumber > 0,
      active.channelBand == .band2GHz || active.channelBand == .band5GHz else {
    fputs("No associated Wi-Fi interface\n", stderr)
    exit(2)
}
let channel = active.channelNumber
var result: [String: Any] = ["channel": channel, "signal": wifi.rssiValue()]
let txRate = wifi.transmitRate()
if txRate.isFinite && txRate > 0 { result["uplink"] = txRate }
if CommandLine.arguments.contains("--scan") {
    var rows: [[String: Int]] = []
    let own = wifi.bssid()
    let networks = try wifi.scanForNetworks(withSSID: nil)
    for n in networks {
        guard let c = n.wlanChannel, c.channelBand == active.channelBand,
              c.channelNumber != channel else { continue }
        if let bssid = n.bssid, bssid == own { continue }
        let width: Int
        switch c.channelWidth {
        case .width20MHz: width = 20
        case .width40MHz: width = 40
        case .width80MHz: width = 80
        case .width160MHz: width = 160
        default: continue
        }
        rows.append(["channel": c.channelNumber, "width": width, "rssi": n.rssiValue])
    }
    result["neighbors"] = rows
    result["anonymous"] = own == nil
}
FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject: result))
