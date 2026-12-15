import SwiftUI

struct PrinterControlView: View {
    @ObservedObject var model: StudioModel
    @ViewState private var feedDots = 8

    private var queueActive: Bool { model.printerProgress?.isActive == true || model.preparingPrints > 0 }
    private var disabled: Bool { model.printTarget.isEmpty || model.deviceBusy || queueActive }
    private var operation: [String: Any] {
        model.deviceOperation["target"] as? String == model.printTarget ? model.deviceOperation : [:]
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("打印机控制").font(.headline)
            Text(model.device.isEmpty ? "请先选择打印机" : model.device).font(.caption).textSelection(.enabled)
            HStack {
                Button("检查连接与纸张") { Task { await model.operatePrinter("checkPrinter") } }
                    .disabled(disabled)
                if model.deviceBusy { ProgressView().controlSize(.small) }
            }
            if queueActive {
                Text("队列运行中，设备检查与走纸暂不可用。").font(.caption).foregroundStyle(.secondary)
            }
            deviceResult
            Divider()
            Text("走纸 · 实验性").font(.subheadline.bold())
            Stepper("走纸 \(feedDots) 点", value: $feedDots, in: 1...80)
                .disabled(disabled)
            Text("尚未完成真机距离校准。操作会移动纸张，请确认装纸并观察实际位置。").font(.caption).foregroundStyle(.secondary)
            Button("走纸一次") { Task { await model.operatePrinter("feedPaper", dots: feedDots) } }
                .disabled(disabled)
            Divider()
            Text("浓度：默认值 1，官方三档映射调查中").font(.caption)
            Text("速度：当前 Q1A-SS 协议不支持调节").font(.caption).foregroundStyle(.secondary)
            if let progress = model.printerProgress, progress.isActive {
                Button("取消待打印任务") { Task { await model.cancelPrinting() } }
                    .disabled(progress.phase == .cancelling)
                Text("已发送的数据无法撤回，当前标签仍可能出纸。").font(.caption).foregroundStyle(.secondary)
            }
        }
        .padding(20)
        .frame(width: 360)
    }

    @ViewBuilder private var deviceResult: some View {
        if let message = operation["message"] as? String, !message.isEmpty {
            Text(message).font(.caption).foregroundStyle(.orange)
        }
        if let result = operation["result"] as? [String: Any] {
            if operation["operation"] as? String == "feed" {
                Text(result["message"] as? String ?? "请核对纸张位置").font(.caption)
            } else {
                let connected = result["connected"] as? Bool == true
                Label(connected ? "蓝牙通道可连接" : "未确认连接", systemImage: connected ? "checkmark.circle" : "exclamationmark.circle")
                    .foregroundStyle(connected ? Color.green : Color.orange)
                Text(mediaDescription(result)).font(.caption).textSelection(.enabled)
                Text("连接与纸张信息不代表打印就绪；缺纸、开盖和电量状态尚不提供。").font(.caption).foregroundStyle(.secondary)
            }
        }
    }

    private func mediaDescription(_ result: [String: Any]) -> String {
        switch result["rfid"] as? String {
        case "tag":
            let media = result["media"] as? [String: Any] ?? [:]
            let width = media["w"] as? String ?? "?", height = media["h"] as? String ?? "?"
            let type = media["t"] as? String ?? "未知", name = media["p"] as? String ?? "未知"
            let signature = (result["signature"] as? Bool).map { $0 ? "签名有效" : "签名未通过" } ?? "签名未验证"
            return "纸张：\(width) × \(height) mm · \(type)\n型号：\(name) · \(signature)"
        case "empty": return "未读取到纸张 RFID；请检查装纸。"
        case "decode_error": return "收到响应但无法解析纸张信息。"
        default: return result["detail"] as? String ?? "未读取到纸张响应，请检查电源与配对。"
        }
    }
}
