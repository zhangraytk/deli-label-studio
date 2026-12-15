import AppKit
import SwiftUI

struct PrintCalibrationView: View {
    @ObservedObject var model: StudioModel
    @Environment(\.dismiss) private var dismiss
    @ViewState private var offset: PrintOffset
    @ViewState private var preview: NSImage?
    @ViewState private var previewError: String?

    init(model: StudioModel) {
        self.model = model
        _offset = ViewState(wrappedValue: model.printOffset)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("打印位置校正").font(.headline)
            Text(model.device.isEmpty ? "选择打印机后可保存校正值。" : "\(model.device) · \(model.state?.paperName ?? "标签")")
                .font(.caption).foregroundStyle(.secondary)
            Group {
                if let preview {
                    Image(nsImage: preview).resizable().interpolation(.none).scaledToFit()
                        .accessibilityLabel("位置校正后的标签预览")
                } else if let previewError {
                    Text(previewError).font(.caption).foregroundStyle(.secondary)
                } else {
                    ProgressView().controlSize(.small)
                }
            }
            .frame(width: 294, height: 130)
            .background(Color.white)
            .overlay { Rectangle().strokeBorder(.quaternary) }

            Stepper("横向 \(offset.x.formatted(.number.sign(strategy: .always()))) 点",
                    value: $offset.x, in: PrintOffset.range)
                .monospacedDigit()
            Stepper("纵向 \(offset.y.formatted(.number.sign(strategy: .always()))) 点",
                    value: $offset.y, in: PrintOffset.range)
                .monospacedDigit()
            Text("以预览方向为准。横向正值向右，纵向正值向下。")
                .font(.caption).foregroundStyle(.secondary)
            HStack {
                Button("归零") { offset = .zero }.disabled(offset == .zero)
                Spacer()
                Button("取消") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("保存") {
                    model.savePrintOffset(offset)
                    dismiss()
                }
                .keyboardShortcut(.defaultAction)
                .disabled(!model.canSavePrintOffset || offset == model.printOffset)
            }
        }
        .padding(16)
        .frame(width: 326)
        .task(id: offset) {
            do {
                let rendered = try await model.previewPrintOffset(offset)
                try Task.checkCancellation()
                preview = rendered
                previewError = nil
            } catch {
                if !Task.isCancelled {
                    preview = nil
                    previewError = error.localizedDescription
                }
            }
        }
    }
}
