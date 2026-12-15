import AppKit
import Combine
import SwiftUI
import UniformTypeIdentifiers

// Use the SwiftUI property wrapper on toolchains without the SwiftUI state macro plugin.
typealias ViewState<Value> = State<Value>

struct ElementInfo: Identifiable, Codable {
    var id: String
    var type: String
    var x: Double
    var y: Double
    var w: Double
    var h: Double
    var text: String?
    var name: String?
    var symbol: String?
    var shape_type: String?
    var font_size: Int?
    var font_family: String?
    var bold: Bool?
    var italic: Bool?
    var underline: Bool?
    var align: String?
    var vertical: Bool?
    var invert: Bool?
    var threshold: Int?
    var dither: String?
    var crop: [Double]?
    var lock_aspect: Bool?
    var rotation: Int?
    var image_path: String?
    var file_path: String?
    var line_width: Int?
    var radius: Int?
    var bounds: [Double]?
    var counter: CounterSettings?

    var usesTextStyle: Bool { type == "text" || type == "counter" }

    var visualBounds: CGRect {
        if let bounds, bounds.count == 4 { return CGRect(x: bounds[0], y: bounds[1], width: bounds[2] - bounds[0], height: bounds[3] - bounds[1]) }
        let turned = type != "image" && (rotation ?? 0) % 180 != 0
        let width = turned ? h : w, height = turned ? w : h
        return CGRect(x: x + (w - width) / 2, y: y + (h - height) / 2, width: width, height: height)
    }

    var title: String {
        switch type {
        case "text": return String((text ?? "文字").replacingOccurrences(of: "\n", with: " ").prefix(16))
        case "counter": return "计数器 · \(text ?? "")"
        case "sticker": return name ?? symbol ?? "图标"
        case "shape": return shape_type ?? "图形"
        case "image": return "图片"
        default: return type
        }
    }
}

struct CounterSettings: Codable, Equatable {
    enum Mode: String, Codable, Equatable {
        case number, letters
    }

    var mode: Mode
    var start: String
    var step: Int
    var descending: Bool

    var bridgeArgs: [String: Any] {
        ["mode": mode.rawValue, "start": start, "step": step, "descending": descending]
    }
}

struct CounterPreview: Decodable, Identifiable {
    let id: String
    let examples: [String]
    let last: String
}

struct EditorLayer: Codable {
    let png: Data
    let x: Double
    let y: Double
    let width: Double
    let height: Double
}

struct LabelState: Codable {
    var width: Double
    var height: Double
    var paperName: String
    var paperType: String
    var widthMM: Double
    var heightMM: Double
    var elements: [ElementInfo]
    var selectedId: String?
    var preview: String
    var designPreview: String?
    var visualBBoxes: [String: [Double]]?
    var editorLayers: [String: EditorLayer]?
    var textFonts: [String]?
    var canUndo: Bool
    var canRedo: Bool
    var viewRotation: Int
}

struct LabelPreset: Codable {
    var width: Double
    var height: Double
    var paperName: String
    var paperType: String
    var widthMM: Double
    var heightMM: Double
    var elements: [ElementInfo]
    var selectedId: String?
    var viewRotation: Int

    init(_ state: LabelState) {
        width = state.width; height = state.height
        paperName = state.paperName; paperType = state.paperType
        widthMM = state.widthMM; heightMM = state.heightMM
        elements = state.elements; selectedId = state.selectedId
        viewRotation = state.viewRotation
    }
}

actor PythonBridge {
    private let process = Process()
    private let input = Pipe()
    private let output = Pipe()
    private var buffer = Data()
    private var counter = 0

    init() {
        let bundledRoot = Bundle.main.resourceURL?.appendingPathComponent("Backend").path
        let bundledBridge = bundledRoot.map { "\($0)/labelprinter/swift_bridge.py" }
        let root = ProcessInfo.processInfo.environment["DELI_LABEL_ROOT"]
            ?? ((bundledBridge.map { FileManager.default.fileExists(atPath: $0) } ?? false)
                ? bundledRoot! : FileManager.default.currentDirectoryPath)
        let python = ProcessInfo.processInfo.environment["DELI_PYTHON"] ?? "/opt/homebrew/bin/python3.14"
        process.executableURL = URL(fileURLWithPath: python)
        process.arguments = ["-u", "\(root)/labelprinter/swift_bridge.py"]
        var environment = ProcessInfo.processInfo.environment
        // The bridge and its Python subprocesses must leave the signed bundle intact.
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        process.environment = environment
        process.currentDirectoryURL = URL(fileURLWithPath: root)
        process.standardInput = input
        process.standardOutput = output
        process.standardError = FileHandle.standardError
        do { try process.run() } catch { NSLog("Unable to start Python bridge: %@", error.localizedDescription) }
    }

    func send(_ command: String, args: [String: Any] = [:]) throws -> [String: Any] {
        counter += 1
        let id = counter
        let data = try JSONSerialization.data(withJSONObject: ["id": id, "command": command, "args": args], options: [.sortedKeys])
        input.fileHandleForWriting.write(data + Data([10]))
        while true {
            if let newline = buffer.firstIndex(of: 10) {
                let line = Data(buffer[..<newline]); buffer.removeSubrange(...newline)
                if let response = try JSONSerialization.jsonObject(with: line) as? [String: Any], response["id"] as? Int == id { return response }
                continue
            }
            let chunk = output.fileHandleForReading.availableData
            guard !chunk.isEmpty else { throw NSError(domain: "DeliBridge", code: 1, userInfo: [NSLocalizedDescriptionKey: "Python 桥接进程已退出"]) }
            buffer.append(chunk)
        }
    }
}

struct PrinterProgress: Decodable {
    enum Phase: String, Decodable {
        case idle, preparing, waiting, sending, cancelling, cancelled, finished, failed
    }

    let phase: Phase
    let total: Int
    let confirmed: Int
    let unconfirmed: Int
    let cancelled: Int
    let queued: Int
    let message: String

    var isActive: Bool { phase == .preparing || phase == .waiting || phase == .sending || phase == .cancelling }

    var title: String {
        switch phase {
        case .idle: return "打印队列空闲"
        case .preparing: return "等待标签数据"
        case .waiting: return "等待打印机可用"
        case .sending: return "正在发送或等待打印机确认"
        case .cancelling: return "正在停止队列，等待在途结果"
        case .cancelled: return "已取消后续打印"
        case .finished: return unconfirmed > 0 ? "发送结束，请核对出纸" : "打印机已确认接收"
        case .failed: return "打印队列已停止"
        }
    }
}

struct PrintOffset: Codable, Equatable {
    static let zero = PrintOffset(x: 0, y: 0)
    static let range = -30...30

    var x: Int
    var y: Int

    var bridgeArgs: [String: Any] { ["offsetX": x, "offsetY": y] }
}

@MainActor
final class StudioModel: ObservableObject {
    static let shared = StudioModel()
    @Published var state: LabelState?
    @Published var devices: [[String: Any]] = []
    @Published var device = ""
    @Published private var savedPrintOffsets: [String: PrintOffset] = {
        guard let data = UserDefaults.standard.data(forKey: "PrintOffsets") else { return [:] }
        return (try? JSONDecoder().decode([String: PrintOffset].self, from: data)) ?? [:]
    }()
    @Published var status = "正在启动工作台…"
    @Published var error: String?
    @Published var textDraft = ""
    @Published var previewMode = false
    @Published var showBatchPrint = false
    @Published private(set) var preparingPrints = 0
    @Published private(set) var printerProgress: PrinterProgress?
    @Published private(set) var deviceOperation: [String: Any] = [:]
    @Published var selectAllTextRequest = 0
    @Published var cropDraft: [Double] = [0, 0, 1, 1]
    @Published var presets: [PresetEntry] = []
    @Published var presetSearch = ""
    @Published var presetName = ""
    @Published var showSavePreset = false
    @Published var showDeletePreset = false
    @Published var showRenamePreset = false
    @Published var selectedPreset: String?
    @Published var managedPreset: String?
    @Published var dirty = false
    @Published var focusTextRequest = 0
    @Published var dragElement: ElementInfo?
    var clickedElementID: String?
    weak var canvasResponder: NSView?
    @Published var dragOffset = CGSize.zero
    private(set) var editorImages: [String: NSImage] = [:]
    @Published var libraryRevision = 0
    private let store = PresetStore()
    private let bridge = PythonBridge()
    private var debounceTask: Task<Void, Never>?
    private var commandTail: Task<Bool, Never>?
    private var printMonitor: Task<Void, Never>?
    private var printEpoch = 0
    private var pendingText: (id: String, value: String)?
    private var baseline: Data?
    private var deferredPresetID: String?
    private var libraryReady = false
    var selected: ElementInfo? { state?.elements.first { $0.id == state?.selectedId } }
    var currentPreset: PresetEntry? { presets.first { $0.id == selectedPreset } }
    var managedEntry: PresetEntry? { presets.first { $0.id == managedPreset } }
    var filteredPresets: [PresetEntry] { presets.filter { presetSearch.isEmpty || $0.name.localizedCaseInsensitiveContains(presetSearch) } }
    var defaultPresets: [PresetEntry] { store.defaults }
    var canUndoDelete: Bool { _ = libraryRevision; return !store.library.deleted.isEmpty }

    private func fingerprint(_ state: LabelState) -> Data? {
        var design = LabelPreset(state)
        design.selectedId = nil
        for index in design.elements.indices { design.elements[index].bounds = nil }
        let encoder = JSONEncoder(); encoder.outputFormatting = .sortedKeys
        return try? encoder.encode(design)
    }

    func refresh() async {
        guard await perform("state"), let state else { return }
        if baseline == nil { baseline = fingerprint(state); dirty = false }
        do {
            let response = try await bridge.send("defaults")
            if let message = response["error"] as? String { throw failure(message) }
            // The bridge supplies fresh snapshots, isolated from the active design.
            let rows = response["templates"] as? [[String: Any]] ?? []
            var defaults: [PresetEntry] = []
            for row in rows {
                guard let name = row["name"] as? String, let raw = row["state"] else { continue }
                let decoded = try JSONDecoder().decode(LabelState.self, from: JSONSerialization.data(withJSONObject: raw))
                let key = row["key"] as? String ?? name
                defaults.append(PresetEntry(id: "default:\(key)", name: name, design: LabelPreset(decoded), thumbnail: decoded.preview, defaultID: key))
            }
            guard !defaults.isEmpty else { throw failure("系统预设加载结果为空") }
            try store.load(defaults: defaults)
            libraryReady = true; reloadLibrary()
        } catch { self.error = "预设库读取失败：\(error.localizedDescription)" }
    }

    private func failure(_ message: String) -> NSError { NSError(domain: "Studio", code: 1, userInfo: [NSLocalizedDescriptionKey: message]) }
    private func reloadLibrary() { presets = store.library.entries; libraryRevision += 1 }

    func savePreset(_ name: String, replacing id: String? = nil) async {
        guard libraryReady else { error = "预设库尚未就绪"; return }
        guard await flushEditing(), let state else { return }
        do {
            let clean = try PresetStore.cleanName(name)
            if presets.contains(where: { $0.name == clean && $0.id != id }) { throw failure("已有同名预设，请换一个名称，或在该预设菜单中选择更新") }
            selectedPreset = try store.save(name: clean, state: state, replacing: id)
            reloadLibrary(); baseline = fingerprint(state); dirty = false
            status = "已保存预设：\(clean)"
            if let target = deferredPresetID { deferredPresetID = nil; await loadPreset(target) }
        } catch { self.error = "保存失败：\(error.localizedDescription)" }
    }

    func updateCurrentPreset() async {
        guard let entry = currentPreset else { return }
        await savePreset(entry.name, replacing: entry.id)
    }

    func requestApplyPreset(_ id: String) async {
        guard await flushEditing() else { return }
        if dirty {
            let alert = NSAlert()
            alert.messageText = "保存当前标签的修改？"
            alert.informativeText = "切换预设前可以保存当前内容；放弃后仍可通过撤销找回画布。"
            alert.addButton(withTitle: "保存并切换"); alert.addButton(withTitle: "放弃并切换"); alert.addButton(withTitle: "取消")
            let answer = alert.runModal()
            if answer == .alertFirstButtonReturn {
                if let current = currentPreset { deferredPresetID = id; await savePreset(current.name, replacing: current.id) }
                else { deferredPresetID = id; presetName = ""; showSavePreset = true }
                return
            }
            if answer != .alertSecondButtonReturn { return }
        }
        await loadPreset(id)
    }

    func cancelSave() { deferredPresetID = nil }

    private func loadPreset(_ id: String) async {
        guard let entry = presets.first(where: { $0.id == id }) else { return }
        do {
            let json = try JSONSerialization.jsonObject(with: JSONEncoder().encode(entry.design))
            if await perform("replace", args: ["state": json]), let state {
                selectedPreset = id; baseline = fingerprint(state); dirty = false
                status = "已应用预设：\(entry.name)"
            }
        } catch { self.error = error.localizedDescription }
    }

    func renamePreset(_ id: String, to name: String) {
        do {
            let clean = try PresetStore.cleanName(name)
            guard !presets.contains(where: { $0.id != id && $0.name == clean }) else { throw failure("已有同名预设") }
            try store.rename(id, name: clean); reloadLibrary()
        } catch { self.error = error.localizedDescription }
    }

    func duplicatePreset(_ id: String) async {
        guard let entry = presets.first(where: { $0.id == id }) else { return }
        do {
            var raw = try JSONSerialization.jsonObject(with: JSONEncoder().encode(entry.design)) as! [String: Any]
            raw["preview"] = entry.thumbnail ?? ""; raw["canUndo"] = false; raw["canRedo"] = false
            let snapshot = try JSONDecoder().decode(LabelState.self, from: JSONSerialization.data(withJSONObject: raw))
            var name = "\(entry.name) 副本"; var count = 2
            while presets.contains(where: { $0.name == name }) { name = "\(entry.name) 副本 \(count)"; count += 1 }
            _ = try store.save(name: name, state: snapshot); reloadLibrary(); status = "已复制预设"
        } catch { self.error = error.localizedDescription }
    }

    func deletePreset(_ id: String) {
        do { try store.delete(id); reloadLibrary(); status = "预设已删除，可撤销删除" } catch { self.error = error.localizedDescription }
    }
    func undoDelete() {
        do { try store.undoDelete(); reloadLibrary(); status = "已撤销删除" } catch { self.error = error.localizedDescription }
    }
    func restoreDefaults(_ id: String? = nil) {
        let alert = NSAlert(); alert.messageText = id == nil ? "恢复全部默认预设？" : "恢复此默认预设？"
        alert.informativeText = "恢复预设库中的原始排版，当前画布和自建预设将保留。"
        alert.addButton(withTitle: "恢复"); alert.addButton(withTitle: "取消")
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        do {
            if let id { try store.restoreDefault(id) } else { try store.restoreAllDefaults() }
            reloadLibrary(); status = "已恢复默认预设"
        } catch { self.error = error.localizedDescription }
    }

    @discardableResult
    func flushEditing() async -> Bool {
        debounceTask?.cancel(); debounceTask = nil
        if let pending = pendingText {
            pendingText = nil
            return await execute("patch", args: ["elementId": pending.id, "text": pending.value])
        }
        if let tail = commandTail { _ = await tail.value }
        return true
    }

    @discardableResult
    func perform(_ command: String, args: [String: Any] = [:]) async -> Bool {
        guard await flushEditing() else { return false }
        return await execute(command, args: args)
    }

    func previewBatch(count: Int, counters: [String: CounterSettings]) async throws -> [CounterPreview] {
        let response = try await bridge.send("batchPreview", args: [
            "count": count, "counters": counters.mapValues(\.bridgeArgs),
        ])
        if let message = response["error"] as? String { throw failure(message) }
        guard let rows = response["counters"] else { throw failure("无法预览计数器") }
        let data = try JSONSerialization.data(withJSONObject: rows)
        return try JSONDecoder().decode([CounterPreview].self, from: data)
    }

    var printTarget: String {
        guard let separator = device.range(of: " (", options: .backwards), device.hasSuffix(")") else { return device }
        return String(device[separator.upperBound..<device.index(before: device.endIndex)])
    }

    var deviceBusy: Bool { deviceOperation["phase"] as? String == "working" }

    func operatePrinter(_ command: String, dots: Int = 8) async {
        guard !deviceBusy, !printTarget.isEmpty else { return }
        let target = printTarget
        deviceOperation = ["phase": "working", "target": target, "operation": command == "feedPaper" ? "feed" : "status"]
        do {
            var response = try await bridge.send(command, args: ["target": target, "dots": dots])
            while true {
                if let message = response["error"] as? String { throw failure(message) }
                guard let operation = response["deviceStatus"] as? [String: Any] else { throw failure("无法读取设备操作结果") }
                deviceOperation = operation
                if operation["phase"] as? String != "working" { return }
                try await Task.sleep(for: .milliseconds(250))
                response = try await bridge.send("deviceStatus")
            }
        } catch {
            deviceOperation = ["phase": "failed", "target": target, "message": error.localizedDescription]
        }
    }

    func cancelPrinting() async {
        printEpoch += 1
        do {
            let response = try await bridge.send("cancelPrint", args: ["epoch": printEpoch])
            if let message = response["error"] as? String { throw failure(message) }
            if let raw = response["printStatus"] {
                printerProgress = try JSONDecoder().decode(PrinterProgress.self, from: JSONSerialization.data(withJSONObject: raw))
            }
        } catch { self.error = error.localizedDescription }
    }

    private var printOffsetKey: String? {
        guard let state, !printTarget.isEmpty else { return nil }
        return "\(printTarget)|\(state.widthMM)|\(state.heightMM)|\(state.paperType)"
    }

    var canSavePrintOffset: Bool { printOffsetKey != nil }

    var printOffset: PrintOffset {
        printOffsetKey.flatMap { savedPrintOffsets[$0] } ?? .zero
    }

    func savePrintOffset(_ offset: PrintOffset) {
        guard let key = printOffsetKey, PrintOffset.range.contains(offset.x), PrintOffset.range.contains(offset.y) else { return }
        var updated = savedPrintOffsets
        updated[key] = offset == .zero ? nil : offset
        if let data = try? JSONEncoder().encode(updated) {
            UserDefaults.standard.set(data, forKey: "PrintOffsets")
            savedPrintOffsets = updated
        }
    }

    func previewPrintOffset(_ offset: PrintOffset) async throws -> NSImage {
        let result = try await bridge.send("calibrationPreview", args: offset.bridgeArgs)
        if let message = result["error"] as? String { throw failure(message) }
        guard let raw = result["calibrationPreview"] as? String,
              let data = Data(base64Encoded: raw), let image = NSImage(data: data) else {
            throw failure("无法生成位置校正预览")
        }
        return image
    }

    func printLabel(count: Int = 1, counters: [String: CounterSettings] = [:]) async {
        let epoch = printEpoch
        preparingPrints += 1
        defer { preparingPrints -= 1 }
        guard await flushEditing(), !printTarget.isEmpty else { return }
        guard epoch == printEpoch else { return }
        var args = printOffset.bridgeArgs
        args["target"] = printTarget
        args["count"] = count
        args["epoch"] = epoch
        args["counters"] = counters.mapValues(\.bridgeArgs)
        guard await execute("print", args: args), printMonitor == nil else { return }
        printMonitor = Task {
            defer { printMonitor = nil }
            do {
                while true {
                    let response = try await bridge.send("printStatus")
                    guard let raw = response["printStatus"] else {
                        throw NSError(domain: "DeliBridge", code: 2, userInfo: [NSLocalizedDescriptionKey: "无法读取打印队列"])
                    }
                    let data = try JSONSerialization.data(withJSONObject: raw)
                    let progress = try JSONDecoder().decode(PrinterProgress.self, from: data)
                    printerProgress = progress
                    if !progress.isActive && preparingPrints == 0 { return }
                    try await Task.sleep(for: .milliseconds(250))
                }
            } catch {
                printerProgress = nil
                self.error = error.localizedDescription
            }
        }
    }

    private func execute(_ command: String, args: [String: Any]) async -> Bool {
        let previous = commandTail
        let task = Task { @MainActor [self] in
            _ = await previous?.value
            do {
                let result = try await bridge.send(command, args: args)
                if let message = result["error"] as? String { error = message; return false }
                if let raw = result["state"] {
                    let data = try JSONSerialization.data(withJSONObject: raw)
                    var decoded = try JSONDecoder().decode(LabelState.self, from: data)
                    for index in decoded.elements.indices { decoded.elements[index].bounds = decoded.visualBBoxes?[decoded.elements[index].id] }
                    let previousLayers = state?.editorLayers ?? [:]
                    var images: [String: NSImage] = [:]
                    for (id, layer) in decoded.editorLayers ?? [:] {
                        images[id] = previousLayers[id]?.png == layer.png
                            ? editorImages[id] : NSImage(data: layer.png)
                    }
                    editorImages = images
                    state = decoded; syncInspector()
                    dirty = pendingText != nil || fingerprint(decoded) != baseline
                }
                if let list = result["devices"] as? [[String: Any]] {
                    devices = list
                    if device.isEmpty, let first = list.first(where: { $0["is_printer"] as? Bool == true }) {
                        device = "\(first["name"] as? String ?? "打印机") (\(first["address"] as? String ?? ""))"
                    }
                    status = list.isEmpty ? "未发现设备" : "发现 \(list.count) 台设备"
                }
                if let path = result["exported"] as? String { status = "已导出：\(URL(fileURLWithPath: path).lastPathComponent)" }
                if command == "state" { status = "就绪" }
                return true
            } catch { self.error = error.localizedDescription; return false }
        }
        commandTail = task
        let success = await task.value
        // A failed command must not permanently block the queue.
        return success
    }

    func syncInspector() {
        guard let item = selected else { if pendingText == nil { textDraft = "" }; return }
        if item.type == "image" { cropDraft = item.crop ?? [0, 0, 1, 1] }
        if item.usesTextStyle {
            if item.type == "text", pendingText?.id != item.id { textDraft = item.text ?? "" }
        }
    }
    func select(_ id: String?) async { await perform("select", args: ["id": id as Any? ?? NSNull()]) }
    func patch(_ values: [String: Any]) {
        guard let id = selected?.id else { return }
        var args = values; args["elementId"] = id
        Task { await perform("patch", args: args) }
    }
    func editText(_ value: String) {
        guard let id = selected?.id else { return }
        textDraft = value; pendingText = (id, value); dirty = true; debounceTask?.cancel()
        debounceTask = Task {
            do { try await Task.sleep(for: .milliseconds(250)) } catch { return }
            guard !Task.isCancelled else { return }
            _ = await flushEditing()
        }
    }
    func nudge(_ dx: Double, _ dy: Double) {
        guard let item = selected else { return }
        patch(["x": item.x + dx, "y": item.y + dy])
    }
    func addImage() {
        let panel = NSOpenPanel(); panel.allowedContentTypes = [.png, .jpeg, .tiff, .bmp, .gif]; panel.allowsMultipleSelection = false
        if panel.runModal() == .OK, let url = panel.url { Task { await perform("addImage", args: ["path": url.path]) } }
    }
    func pasteClipboard() {
        if let image = NSPasteboard.general.readObjects(forClasses: [NSImage.self])?.first as? NSImage,
           let tiff = image.tiffRepresentation {
            let directory = FileManager.default.temporaryDirectory.appendingPathComponent("DeliLabelStudio", isDirectory: true)
            do {
                try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
                let url = directory.appendingPathComponent("clipboard-\(UUID().uuidString).tiff")
                try tiff.write(to: url, options: .atomic)
                Task { await perform("addImage", args: ["path": url.path]) }
            } catch { self.error = "粘贴图片失败：\(error.localizedDescription)" }
        } else {
            Task { await perform("paste") }
        }
    }
    func export() {
        let panel = NSSavePanel(); panel.nameFieldStringValue = "label.png"; panel.allowedContentTypes = [.png]
        if panel.runModal() == .OK, let url = panel.url { Task { await perform("export", args: ["path": url.path]) } }
    }
}

let ink = Color(red: 0.12, green: 0.15, blue: 0.15)
let mint = Color(red: 0.27, green: 0.72, blue: 0.58)
let canvasBG = Color(red: 0.91, green: 0.93, blue: 0.92)

@main
final class DeliLabelStudioApp: NSObject, NSApplicationDelegate {
    private var window: NSWindow?
    static func main() { let app = NSApplication.shared; let delegate = DeliLabelStudioApp(); app.delegate = delegate; app.setActivationPolicy(.regular); app.run() }
    func applicationDidFinishLaunching(_ notification: Notification) {
        configureMainMenu()
        let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1320, height: 850), styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        w.title = "得力趣贴贴"; w.minSize = NSSize(width: 1100, height: 720); w.center(); w.contentView = NSHostingView(rootView: StudioView(model: .shared)); w.makeKeyAndOrderFront(nil); NSApp.activate(ignoringOtherApps: true); window = w
        Task { await StudioModel.shared.refresh() }
    }

    private func configureMainMenu() {
        let mainMenu = NSMenu()
        let appMenuItem = NSMenuItem()
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "关于得力趣贴贴", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "隐藏得力趣贴贴", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        let hideOthers = appMenu.addItem(withTitle: "隐藏其他", action: #selector(NSApplication.hideOtherApplications(_:)), keyEquivalent: "h")
        hideOthers.keyEquivalentModifierMask = [.command, .option]
        appMenu.addItem(withTitle: "显示全部", action: #selector(NSApplication.unhideAllApplications(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "退出得力趣贴贴", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appMenuItem.submenu = appMenu
        mainMenu.addItem(appMenuItem)

        let editMenuItem = NSMenuItem()
        let editMenu = NSMenu(title: "编辑")
        editMenu.addItem(withTitle: "撤销", action: Selector(("undo:")), keyEquivalent: "z")
        editMenu.addItem(withTitle: "重做", action: Selector(("redo:")), keyEquivalent: "z")
        editMenu.items.last?.keyEquivalentModifierMask = [.command, .shift]
        editMenu.addItem(.separator())
        editMenu.addItem(withTitle: "剪切", action: Selector(("cut:")), keyEquivalent: "x")
        editMenu.addItem(withTitle: "复制", action: Selector(("copy:")), keyEquivalent: "c")
        editMenu.addItem(withTitle: "粘贴", action: Selector(("paste:")), keyEquivalent: "v")
        editMenu.addItem(withTitle: "粘贴并匹配样式", action: Selector(("pasteAsPlainText:")), keyEquivalent: "v")
        editMenu.items.last?.keyEquivalentModifierMask = [.command, .option, .shift]
        editMenu.addItem(withTitle: "全选", action: Selector(("selectAll:")), keyEquivalent: "a")
        editMenuItem.submenu = editMenu
        mainMenu.addItem(editMenuItem)
        NSApp.mainMenu = mainMenu
    }
}
