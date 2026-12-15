import SwiftUI

private struct CounterDraft: Equatable {
    var mode: CounterSettings.Mode
    var start: String
    var step: String
    var descending: Bool

    init(_ settings: CounterSettings) {
        mode = settings.mode
        start = settings.start
        step = String(settings.step)
        descending = settings.descending
    }

    var settings: CounterSettings? {
        let start = start.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !start.isEmpty, let step = Int(step), (1...9999).contains(step) else { return nil }
        return CounterSettings(mode: mode, start: start, step: step, descending: descending)
    }
}

private struct CounterFields: View {
    @Binding var draft: CounterDraft

    var body: some View {
        Grid(alignment: .leading, horizontalSpacing: 10, verticalSpacing: 8) {
            GridRow {
                Text("类型")
                Picker("类型", selection: Binding(get: { draft.mode }, set: { mode in
                    guard draft.mode != mode else { return }
                    var updated = draft
                    updated.mode = mode
                    updated.start = mode == .number ? "1" : "A"
                    draft = updated
                })) {
                    Text("数字").tag(CounterSettings.Mode.number)
                    Text("字母").tag(CounterSettings.Mode.letters)
                }.pickerStyle(.segmented).labelsHidden()
            }
            GridRow {
                Text("起始值")
                TextField("起始值", text: $draft.start).labelsHidden()
            }
            GridRow {
                Text("方向")
                Picker("方向", selection: $draft.descending) {
                    Text("正序").tag(false)
                    Text("倒序").tag(true)
                }.pickerStyle(.segmented).labelsHidden()
            }
            GridRow {
                Text("步长")
                TextField("步长", text: $draft.step).labelsHidden()
            }
        }
    }
}

struct CounterInspector: View {
    let settings: CounterSettings
    let apply: (CounterSettings) -> Void
    @ViewState private var draft: CounterDraft

    init(settings: CounterSettings, apply: @escaping (CounterSettings) -> Void) {
        self.settings = settings
        self.apply = apply
        _draft = ViewState(wrappedValue: CounterDraft(settings))
    }

    var body: some View {
        CounterFields(draft: $draft)
        Button("应用计数器设置") {
            if let values = draft.settings { apply(values) }
        }
        .disabled(draft.settings == nil || draft.settings == settings)
        .onChange(of: settings) { draft = CounterDraft($0) }
    }
}

private struct BatchCounter: Identifiable, Equatable {
    let id: String
    var draft: CounterDraft
}

private struct BatchRequest: Equatable {
    let count: String
    let counters: [BatchCounter]

    var copyCount: Int? {
        guard let value = Int(count), (1...99).contains(value) else { return nil }
        return value
    }

    var settings: [String: CounterSettings]? {
        var result: [String: CounterSettings] = [:]
        for counter in counters {
            guard let settings = counter.draft.settings else { return nil }
            result[counter.id] = settings
        }
        return result
    }
}

struct BatchPrintSheet: View {
    @ObservedObject var model: StudioModel
    @Environment(\.dismiss) private var dismiss
    @ViewState private var count = "2"
    @ViewState private var counters: [BatchCounter]
    @ViewState private var checkedRequest: BatchRequest?
    @ViewState private var previews: [CounterPreview] = []
    @ViewState private var message: String?

    init(model: StudioModel) {
        self.model = model
        _counters = ViewState(wrappedValue: (model.state?.elements ?? []).compactMap { item in
            item.counter.map { BatchCounter(id: item.id, draft: CounterDraft($0)) }
        })
    }

    private var request: BatchRequest { BatchRequest(count: count, counters: counters) }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("批量打印").font(.headline)
            Text(model.device.isEmpty ? "请先在工作台选择打印机" : model.device)
                .font(.caption).foregroundStyle(.secondary)
            HStack {
                Text("打印份数")
                TextField("打印份数", text: $count).labelsHidden().frame(width: 80)
                Text("1–99").font(.caption).foregroundStyle(.secondary)
            }
            if !counters.isEmpty {
                Text("此处修改仅用于本批。").font(.caption).foregroundStyle(.secondary)
                ScrollView {
                    VStack(alignment: .leading, spacing: 10) {
                        ForEach($counters) { $counter in
                            GroupBox("计数器 \((counters.firstIndex { $0.id == counter.id } ?? 0) + 1)") {
                                VStack(alignment: .leading, spacing: 10) {
                                    CounterFields(draft: $counter.draft)
                                    if checkedRequest == request, let preview = previews.first(where: { $0.id == counter.id }) {
                                        Text(sequenceText(preview))
                                            .font(.callout.monospacedDigit()).textSelection(.enabled)
                                            .accessibilityLabel("本批预览 \(sequenceText(preview))")
                                    }
                                }.frame(maxWidth: .infinity, alignment: .leading).padding(6)
                            }
                        }
                    }
                }.frame(height: min(390, CGFloat(counters.count) * 200))
            }
            if let message {
                Text(message).font(.caption).foregroundStyle(.red)
            }
            HStack {
                Spacer()
                Button("取消") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("打印") {
                    guard let copies = request.copyCount, let settings = request.settings else { return }
                    dismiss()
                    Task { await model.printLabel(count: copies, counters: settings) }
                }
                .keyboardShortcut(.defaultAction)
                .disabled(checkedRequest != request || model.device.isEmpty)
            }
        }
        .padding(20)
        .frame(width: 420)
        .task(id: request) { await check(request) }
    }

    private func sequenceText(_ preview: CounterPreview) -> String {
        let values = preview.examples
        if let count = request.copyCount, count > values.count {
            return (values + ["…", preview.last]).joined(separator: "、")
        }
        return values.joined(separator: "、")
    }

    private func check(_ request: BatchRequest) async {
        guard !Task.isCancelled else { return }
        message = nil
        checkedRequest = nil
        guard let count = request.copyCount else {
            message = "打印份数须为 1 至 99 的整数"
            return
        }
        guard let settings = request.settings else {
            message = "请填写起始值，步长须为 1 至 9999 的整数"
            return
        }
        do {
            let previews = try await model.previewBatch(count: count, counters: settings)
            try Task.checkCancellation()
            self.previews = previews
            checkedRequest = request
        } catch {
            if !Task.isCancelled { message = error.localizedDescription }
        }
    }
}
