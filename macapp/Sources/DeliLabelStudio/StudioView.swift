import AppKit
import SwiftUI

struct StudioView: View {
    @ObservedObject var model: StudioModel
    @ViewState private var showPrintCalibration = false
    @ViewState private var showPrinterControls = false

    var body: some View {
        VStack(spacing: 0) {
            header; Divider()
            HStack(spacing: 0) { sidebar.frame(width: 300); Divider(); workspace; Divider(); inspector.frame(width: 280) }
            HStack {
                Circle().fill(mint).frame(width: 7, height: 7)
                Text(model.status).font(.caption).foregroundStyle(.secondary)
                if model.preparingPrints > 0 || model.printerProgress?.phase == .preparing {
                    ProgressView().controlSize(.mini)
                    Text("软件正在准备标签").font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                if let progress = model.printerProgress, progress.total > 0 {
                    PrinterProgressView(progress: progress)
                    if progress.isActive {
                        Button("取消待打印") { Task { await model.cancelPrinting() } }
                            .disabled(progress.phase == .cancelling)
                            .help("清除未发送的任务；已发送的标签仍可能出纸")
                    }
                } else {
                    Text("画布：⌘C/⌘X/⌘V 复制/剪切/粘贴 · ⌘A 全选文字 · 方向键微调 · ⇧ 加速 · ⌘D 复制 · Delete 删除").font(.caption2).foregroundStyle(.tertiary)
                }
            }.padding(10).overlay(alignment: .top) { Divider() }
        }
        .background(Color(nsColor: .windowBackgroundColor)).preferredColorScheme(.light)
        .alert("另存预设", isPresented: $model.showSavePreset) {
            TextField("预设名称", text: $model.presetName)
            Button("保存") { Task { await model.savePreset(model.presetName) } }
            Button("取消", role: .cancel) { model.cancelSave() }
        }
        .alert("重命名预设", isPresented: $model.showRenamePreset) {
            TextField("预设名称", text: $model.presetName)
            Button("保存") { if let id = model.managedPreset { model.renamePreset(id, to: model.presetName) } }
            Button("取消", role: .cancel) {}
        }
        .confirmationDialog("删除“\(model.managedEntry?.name ?? "预设")”？", isPresented: $model.showDeletePreset, titleVisibility: .visible) {
            Button("删除预设", role: .destructive) { if let id = model.managedPreset { model.deletePreset(id) } }
            Button("取消", role: .cancel) {}
        } message: { Text("可以撤销删除；默认预设还可从恢复菜单找回。") }
        .sheet(isPresented: $model.showBatchPrint) { BatchPrintSheet(model: model) }
        .alert("操作失败", isPresented: Binding(get: { model.error != nil }, set: { if !$0 { model.error = nil } })) {
            Button("好") { model.error = nil }
        } message: { Text(model.error ?? "") }
    }

    private var header: some View {
        HStack(spacing: 12) {
            Image(systemName: "tag.fill").foregroundStyle(mint).font(.title2)
            VStack(alignment: .leading) {
                Text("得力趣贴贴 · 测试版").font(.headline)
                Text(model.dirty ? "有未保存的修改" : (model.currentPreset?.name ?? "标签工作台")).font(.caption).foregroundStyle(model.dirty ? .orange : .secondary)
            }
            Divider().frame(height: 30)
            Menu {
                ForEach([("15 × 30 mm", 30.0, 15.0), ("15 × 40 mm", 40.0, 15.0), ("15 × 50 mm", 50.0, 15.0), ("12 × 30 mm", 30.0, 12.0)], id: \.0) { name, w, h in
                    Button(name) { Task { await model.perform("paper", args: ["widthMM": w, "heightMM": h, "paperType": "gap"]) } }
                }
            } label: { Label(model.state?.paperName ?? "纸张", systemImage: "rectangle.dashed") }
            Spacer()
            Picker("打印机", selection: $model.device) {
                Text("选择打印机").tag("")
                ForEach(Array(model.devices.enumerated()), id: \.offset) { _, device in
                    let name = device["name"] as? String ?? "打印机", address = device["address"] as? String ?? ""
                    Text("\(name) · \(address)").tag("\(name) (\(address))")
                }
            }.frame(maxWidth: 250)
            Button { Task { await model.perform("scan") } } label: { Image(systemName: "arrow.clockwise") }.help("刷新系统已配对的蓝牙设备")
            Button { showPrinterControls = true } label: { Image(systemName: "printer") }
                .help("打印机控制")
                .accessibilityLabel("打印机控制")
                .popover(isPresented: $showPrinterControls, arrowEdge: .top) {
                    PrinterControlView(model: model)
                }
            Button {
                Task {
                    if await model.flushEditing() { showPrintCalibration = true }
                }
            } label: {
                Image(systemName: "slider.horizontal.3")
                    .foregroundStyle(model.printOffset == .zero ? Color.primary : mint)
            }
            .accessibilityLabel("打印位置校正")
            .help("打印位置校正")
            .disabled(model.state == nil)
            .popover(isPresented: $showPrintCalibration, arrowEdge: .top) {
                PrintCalibrationView(model: model)
            }
            Button { model.export() } label: { Image(systemName: "square.and.arrow.up") }.help("导出 PNG")
            Button { Task { await model.printLabel() } } label: { Label("打印", systemImage: "printer.fill") }.buttonStyle(.borderedProminent).tint(ink).disabled(model.device.isEmpty || model.deviceBusy)
            Button {
                Task {
                    if await model.flushEditing() { model.showBatchPrint = true }
                }
            } label: {
                Label("批量", systemImage: "document.on.document")
            }.buttonStyle(.bordered).disabled(model.state == nil || model.deviceBusy)
        }.padding(16).background(Color(nsColor: .controlBackgroundColor))
    }

    private var sidebar: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("快速开始").font(.headline); Spacer()
                Button { Task { await model.perform("addText") } } label: { Image(systemName: "text.badge.plus") }.help("添加文字 · ⌘N").keyboardShortcut("n", modifiers: .command)
                Button { Task { await model.perform("addCounter") } } label: { Image(systemName: "number") }
                    .accessibilityLabel("添加计数器").help("添加计数器")
                iconMenu
                Button { model.addImage() } label: { Image(systemName: "photo.badge.plus") }.help("导入图片")
            }
            HStack {
                Text("预设库").font(.subheadline.weight(.semibold)); Spacer()
                Menu {
                    Button("撤销上次删除") { model.undoDelete() }.disabled(!model.canUndoDelete)
                    Divider()
                    Menu("恢复单个默认预设") {
                        ForEach(model.defaultPresets) { entry in Button(entry.name) { model.restoreDefaults(entry.id) } }
                    }
                    Button("恢复全部默认预设…") { model.restoreDefaults() }
                } label: { Image(systemName: "arrow.counterclockwise") }.help("撤销删除与恢复默认预设")
            }.padding(.top, 8)
            TextField("搜索预设", text: $model.presetSearch).textFieldStyle(.roundedBorder)
            HStack {
                Button("更新当前") { Task { await model.updateCurrentPreset() } }.disabled(model.currentPreset == nil || !model.dirty)
                Button("另存预设…") { model.presetName = ""; model.showSavePreset = true }.disabled(model.state == nil)
            }.controlSize(.small)
            ScrollView {
                LazyVStack(spacing: 7) {
                    if model.filteredPresets.isEmpty { Text("暂无匹配预设").font(.caption).foregroundStyle(.secondary).padding(16) }
                    ForEach(model.filteredPresets) { entry in presetRow(entry) }
                }
            }.frame(minHeight: 180, maxHeight: 300)
            Divider()
            HStack { Text("元素").font(.subheadline.weight(.semibold)); Spacer(); Text("\(model.state?.elements.count ?? 0)").font(.caption).foregroundStyle(.secondary) }
            ScrollView {
                LazyVStack(spacing: 3) {
                    ForEach(model.state?.elements.reversed() ?? []) { item in
                        Button { Task { await model.select(item.id) } } label: {
                            HStack {
                                Image(systemName: item.type == "counter" ? "number" : item.type == "text" ? "textformat" : item.type == "image" ? "photo" : "square.on.circle").frame(width: 18)
                                Text(item.title).lineLimit(1); Spacer()
                                Text("\(item.rotation ?? 0)°").font(.caption2.monospacedDigit()).foregroundStyle(.secondary)
                            }.padding(9).background(model.state?.selectedId == item.id ? mint.opacity(0.15) : .clear, in: RoundedRectangle(cornerRadius: 6))
                        }.buttonStyle(.plain)
                    }
                }
            }
            HStack {
                Button("今天日期") { Task { await model.perform("date", args: ["kind": "today"]) } }
                Button("日期 + 保质期") { Task { await model.perform("date", args: ["kind": "expiry"]) } }
            }.font(.caption)
        }.padding(14).background(Color(nsColor: .controlBackgroundColor))
    }

    private func presetRow(_ entry: PresetEntry) -> some View {
        HStack(spacing: 8) {
            Button { Task { await model.requestApplyPreset(entry.id) } } label: {
                HStack(spacing: 9) {
                    if let raw = entry.thumbnail, let data = Data(base64Encoded: raw), let image = NSImage(data: data) {
                        Image(nsImage: image).resizable().interpolation(.none).scaledToFit().frame(width: 64, height: 36).background(.white)
                    } else { Image(systemName: "doc.text.image").frame(width: 64, height: 36).foregroundStyle(mint) }
                    Text(entry.name).font(.system(size: 12, weight: .medium)).lineLimit(2)
                    Spacer(minLength: 0)
                    if entry.id == model.selectedPreset { Image(systemName: "checkmark.circle.fill").foregroundStyle(mint) }
                }.contentShape(Rectangle())
            }.buttonStyle(.plain)
            Menu {
                Button("重命名…") { model.managedPreset = entry.id; model.presetName = entry.name; model.showRenamePreset = true }
                Button("复制预设") { Task { await model.duplicatePreset(entry.id) } }
                Button("用当前画布更新…") { confirmUpdate(entry) }
                if entry.defaultID != nil { Divider(); Button("恢复此默认预设…") { model.restoreDefaults(entry.id) } }
            } label: { Image(systemName: "ellipsis") }.menuStyle(.borderlessButton).frame(width: 16).help("预设操作")
            Button { model.managedPreset = entry.id; model.showDeletePreset = true } label: { Image(systemName: "trash").foregroundStyle(.secondary) }.buttonStyle(.plain).help("删除 \(entry.name)")
        }.padding(9).background(entry.id == model.selectedPreset ? mint.opacity(0.13) : Color(nsColor: .quaternaryLabelColor).opacity(0.18), in: RoundedRectangle(cornerRadius: 8))
    }

    private var iconMenu: some View {
        Menu {
            Menu("常用") { symbols(["★", "♥", "✓", "●", "◆", "✦", "♫", "☎", "✉", "⌂"]) }
            Menu("厨房与食物") { symbols(["☕", "♨", "🍀", "🍎", "🍞", "🥛", "🍚", "🥕"]) }
            Menu("方向与提示") { symbols(["!", "?", "↑", "↓", "←", "→", "↔", "✕", "⚠", "♻"]) }
            Menu("自然") { symbols(["☀", "☁", "☂", "❄", "♧", "✿", "☾", "⚡"]) }
            Divider()
            ForEach([("圆角边框", "rounded_rect"), ("虚线边框", "dashed_rect"), ("横向分隔线", "divider_h"), ("竖向分隔线", "divider_v")], id: \.1) { title, kind in
                Button(title) { Task { await model.perform("addShape", args: ["kind": kind]) } }
            }
        } label: { Image(systemName: "plus") }.help("添加图标或图形")
    }
    private func symbols(_ values: [String]) -> some View {
        ForEach(values, id: \.self) { value in Button(value) { Task { await model.perform("addSymbol", args: ["symbol": value, "title": value]) } } }
    }
    private func confirmUpdate(_ entry: PresetEntry) {
        let alert = NSAlert(); alert.messageText = "用当前画布更新“\(entry.name)”？"; alert.addButton(withTitle: "更新"); alert.addButton(withTitle: "取消")
        if alert.runModal() == .alertFirstButtonReturn { Task { await model.savePreset(entry.name, replacing: entry.id) } }
    }

    private var workspace: some View {
        VStack(spacing: 0) {
            HStack(spacing: 6) {
                tool("arrow.uturn.backward", "撤销 · ⌘Z", "undo", disabled: !(model.state?.canUndo ?? false))
                tool("arrow.uturn.forward", "重做 · ⇧⌘Z", "redo", disabled: !(model.state?.canRedo ?? false))
                Divider().frame(height: 20)
                tool("plus.square.on.square", "复制 · ⌘D", "duplicate", disabled: model.selected == nil)
                tool("trash", "删除 · Delete", "delete", disabled: model.selected == nil)
                Divider().frame(height: 20)
                HStack(spacing: 3) {
                    tool("align.horizontal.center", "水平居中（X）", "alignCenter", args: ["axis": "x"])
                    tool("align.vertical.center", "垂直居中（Y）", "alignCenter", args: ["axis": "y"])
                    tool("scope", "完全居中", "alignCenter", args: ["axis": "both"])
                }.disabled(model.selected == nil)
                Divider().frame(height: 20)
                HStack(spacing: 3) {
                    tool("rotate.left", "视图左转 90°", "rotateCanvas", args: ["degrees": -90])
                    tool("rotate.right", "视图右转 90°", "rotateCanvas", args: ["degrees": 90])
                    tool("arrow.counterclockwise", "恢复视图", "rotateCanvas", args: ["degrees": -(model.state?.viewRotation ?? 0)],
                         disabled: (model.state?.viewRotation ?? 0) == 0)
                }.disabled(model.state == nil)
                Spacer(minLength: 0)
                Picker("预览", selection: $model.previewMode) { Text("设计").tag(false); Text("热敏").tag(true) }.pickerStyle(.segmented).frame(width: 126)
            }.controlSize(.small).padding(10).background(Color(nsColor: .controlBackgroundColor))
            Divider()
            VStack(spacing: 12) {
                Text(model.state?.paperName ?? "标签").font(.caption).foregroundStyle(.secondary)
                if let state = model.state { canvasPreview(state) } else { Spacer(); ProgressView(); Spacer() }
                HStack { Text("\(Int(model.state?.width ?? 0)) × \(Int(model.state?.height ?? 0)) px"); Spacer(); Text("双击文字进入编辑") }.font(.caption).foregroundStyle(.secondary)
            }.padding(22).background(canvasBG)
        }
    }

    private func bounds(_ item: ElementInfo, _ state: LabelState) -> CGRect {
        if let values = state.visualBBoxes?[item.id], values.count == 4 {
            return CGRect(x: values[0], y: values[1], width: values[2] - values[0], height: values[3] - values[1])
        }
        return item.visualBounds
    }

    private func modelPoint(_ point: CGPoint, size: CGSize, scale: Double, state: LabelState) -> CGPoint {
        let dx = (point.x - size.width / 2) / scale, dy = (point.y - size.height / 2) / scale
        let angle = -Double(state.viewRotation) * .pi / 180
        return CGPoint(x: dx * cos(angle) - dy * sin(angle) + state.width / 2, y: dx * sin(angle) + dy * cos(angle) + state.height / 2)
    }

    private func canvasPreview(_ state: LabelState) -> some View {
        GeometryReader { proxy in
            let turned = state.viewRotation % 180 != 0
            let usableWidth = max(1, proxy.size.width - 112)
            let usableHeight = max(1, proxy.size.height - 112)
            let scale = min(usableWidth / (turned ? state.height : state.width), usableHeight / (turned ? state.width : state.height))
            ZStack {
                CanvasKeyboard(model: model)
                canvasPaper(state, scale: scale)
                    .overlay(alignment: .topLeading) {
                        if let item = model.dragElement ?? model.selected {
                            let rect = bounds(item, state)
                            Rectangle().stroke(mint, lineWidth: 1.5).frame(width: rect.width * scale, height: rect.height * scale)
                                .offset(x: rect.minX * scale + model.dragOffset.width * scale, y: rect.minY * scale + model.dragOffset.height * scale)
                        }
                    }.allowsHitTesting(false)
                    .rotationEffect(.degrees(Double(state.viewRotation)))
            }.frame(width: proxy.size.width, height: proxy.size.height)
                .clipped()
                .contentShape(Rectangle())
                .gesture(DragGesture(minimumDistance: 0).onChanged { value in
                    model.canvasResponder?.window?.makeFirstResponder(model.canvasResponder)
                    if model.dragElement == nil {
                        let start = modelPoint(value.startLocation, size: proxy.size, scale: scale, state: state)
                        model.dragElement = state.elements.reversed().first { $0.visualBounds.contains(start) }
                        model.clickedElementID = model.dragElement?.id
                    }
                    if model.dragElement != nil {
                        let start = modelPoint(value.startLocation, size: proxy.size, scale: scale, state: state)
                        let end = modelPoint(value.location, size: proxy.size, scale: scale, state: state)
                        model.dragOffset = CGSize(width: end.x - start.x, height: end.y - start.y)
                    }
                }.onEnded { _ in
                    let item = model.dragElement, offset = model.dragOffset
                    model.dragElement = nil; model.dragOffset = .zero
                    Task {
                        await model.select(item?.id)
                        if let item, abs(offset.width) + abs(offset.height) > 0.5 {
                            await model.perform("patch", args: ["elementId": item.id, "x": item.x + offset.width, "y": item.y + offset.height])
                        }
                    }
                })
                .simultaneousGesture(TapGesture(count: 2).onEnded {
                    guard let id = model.clickedElementID else { return }
                    Task { await model.select(id); if model.selected?.type == "text" { model.focusTextRequest += 1 } }
                })
        }
    }
    private func canvasPaper(_ state: LabelState, scale: Double) -> some View {
        ZStack {
            Color.white
            if model.previewMode {
                if let data = Data(base64Encoded: state.preview), let image = NSImage(data: data) {
                    Image(nsImage: image).resizable().interpolation(.none)
                }
            } else {
                ForEach(state.elements) { element in
                    if let layer = state.editorLayers?[element.id], let image = model.editorImages[element.id] {
                        let offset = model.dragElement?.id == element.id ? model.dragOffset : .zero
                        Image(nsImage: image).resizable().interpolation(.none)
                            .frame(width: layer.width * scale, height: layer.height * scale)
                            .position(x: (layer.x + layer.width / 2 + offset.width) * scale,
                                      y: (layer.y + layer.height / 2 + offset.height) * scale)
                    }
                }
            }
        }
        .frame(width: state.width * scale, height: state.height * scale)
        .overlay { Rectangle().strokeBorder(.secondary.opacity(0.5), lineWidth: 1) }
    }

    private var centerButtons: some View {
        ForEach(["x", "y", "both"], id: \.self) { axis in
            Button(axis == "x" ? "水平居中（X）" : axis == "y" ? "垂直居中（Y）" : "完全居中") {
                Task { await model.perform("alignCenter", args: ["axis": axis]) }
            }
        }
    }

    private var inspector: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 13) {
                Text("检查器").font(.headline)
                if let item = model.selected {
                    section("旋转")
                    HStack {
                        Button { model.patch(["rotation": ((item.rotation ?? 0) + 270) % 360]) } label: { Image(systemName: "rotate.left") }
                        Button { model.patch(["rotation": ((item.rotation ?? 0) + 90) % 360]) } label: { Image(systemName: "rotate.right") }
                        Button("复位") { model.patch(["rotation": 0]) }; Text("\(item.rotation ?? 0)°").font(.caption.monospacedDigit())
                    }
                    if let settings = item.counter {
                        section("计数器")
                        CounterInspector(settings: settings) { values in
                            Task { await model.perform("patch", args: ["elementId": item.id, "counter": values.bridgeArgs]) }
                        }.id(item.id)
                    }
                    if item.usesTextStyle { textInspector(item) }
                    if item.type == "image" { imageInspector(item) }
                    section("位置与尺寸 · px")
                    numeric("X", item.x) { model.patch(["x": $0]) }; numeric("Y", item.y) { model.patch(["y": $0]) }
                    if item.usesTextStyle { Text("尺寸 \(Int(item.w)) × \(Int(item.h))，随文字自动调整").font(.caption).foregroundStyle(.secondary) }
                    else { numeric("宽", item.w) { model.patch(["w": $0]) }; numeric("高", item.h) { model.patch(["h": $0]) } }
                    Menu("对齐到画布") { centerButtons }
                } else { Text("选择画布或元素列表中的内容以编辑").foregroundStyle(.secondary).padding(.vertical, 30) }
                Divider()
                Button { model.addImage() } label: { Label("导入图片", systemImage: "photo.badge.plus") }
            }.padding(16).frame(maxWidth: .infinity, alignment: .leading)
        }.background(Color(nsColor: .controlBackgroundColor))
    }
    private func textInspector(_ item: ElementInfo) -> some View {
        let family = item.font_family ?? "默认黑体"
        let choices = model.state?.textFonts ?? ["默认黑体", "宋体"]
        let fonts = choices.contains(family) ? choices : choices + [family]

        return Group {
            if item.type == "text" {
                section("文字内容")
                FocusTextEditor(model: model).frame(height: 100).overlay(RoundedRectangle(cornerRadius: 5).stroke(.quaternary))
            }
            section("排版")
            FontSizeControl(size: item.font_size ?? 18) { size in
                Task { await model.perform("patch", args: ["elementId": item.id, "font_size": size]) }
            }.id(item.id)
            Picker("字体", selection: Binding(get: { family }, set: { model.patch(["font_family": $0]) })) {
                ForEach(fonts, id: \.self) { Text($0).tag($0) }
            }
            Toggle("粗体", isOn: Binding(get: { item.bold ?? false }, set: { model.patch(["bold": $0]) }))
            Toggle("反白底条", isOn: Binding(get: { item.invert ?? false }, set: { model.patch(["invert": $0]) }))
            Picker("对齐", selection: Binding(get: { item.align ?? "left" }, set: { model.patch(["align": $0]) })) { Text("左").tag("left"); Text("中").tag("center"); Text("右").tag("right") }.pickerStyle(.segmented)
            Toggle("竖排", isOn: Binding(get: { item.vertical ?? false }, set: { model.patch(["vertical": $0]) }))
            Toggle("下划线", isOn: Binding(get: { item.underline ?? false }, set: { model.patch(["underline": $0]) }))
        }
    }
    private func imageInspector(_ item: ElementInfo) -> some View {
        Group {
            section("裁切原图")
            if let path = item.image_path, let image = NSImage(contentsOfFile: path) { CropPreview(image: image, crop: $model.cropDraft).frame(height: 140) }
            Text("在图片上拖选裁切范围，留白区域不参与计算").font(.caption2).foregroundStyle(.secondary)
            HStack {
                Button("应用裁切") { let rect = model.cropDraft; Task { await model.perform("crop", args: ["rect": rect, "elementId": item.id]) } }
                Button("恢复原图") { Task { await model.perform("crop", args: ["rect": [0, 0, 1, 1], "elementId": item.id]) } }
            }
            section("热敏处理")
            Picker("图片抖动", selection: Binding(get: { item.dither ?? "none" }, set: { model.patch(["dither": $0]) })) { Text("关闭（纯阈值黑白）").tag("none"); Text("Floyd–Steinberg").tag("floyd"); Text("Bayer").tag("bayer") }
            HStack { Text("阈值"); Slider(value: Binding(get: { Double(item.threshold ?? 160) }, set: { model.patch(["threshold": Int($0)]) }), in: 0...255); Text("\(item.threshold ?? 160)") }
            Toggle("锁定宽高比", isOn: Binding(get: { item.lock_aspect ?? true }, set: { model.patch(["lock_aspect": $0]) }))
        }
    }
    private func tool(_ icon: String, _ title: String, _ command: String, args: [String: Any] = [:], disabled: Bool = false) -> some View {
        Button {
            Task { await model.perform(command, args: args) }
        } label: {
            Image(systemName: icon).frame(width: 16, height: 22)
        }
        .accessibilityLabel(title)
        .help(title)
        .buttonStyle(.bordered)
        .disabled(disabled)
    }
    private func section(_ title: String) -> some View { Text(title).font(.caption.weight(.semibold)).foregroundStyle(.secondary) }
    private func numeric(_ title: String, _ value: Double, commit: @escaping (Double) -> Void) -> some View {
        HStack { Text(title).frame(width: 24, alignment: .leading).foregroundStyle(.secondary); TextField("", value: Binding(get: { value }, set: commit), format: .number).textFieldStyle(.roundedBorder) }
    }
}

private struct FontSizeControl: View {
    let size: Int
    let commit: (Int) -> Void
    @ViewState private var sliderDraft: Double?
    @ViewState private var input: String?
    @FocusState private var editingInput: Bool

    private let range = 6...72
    private let presets = [12, 18, 24, 32, 48, 72]
    private var displayedSize: Int { Int(sliderDraft ?? Double(size)) }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text("字号")
                Slider(value: Binding(
                    get: { Double(clamp(displayedSize)) },
                    set: { value in
                        guard Int(value) != displayedSize else { return }
                        if sliderDraft != nil { sliderDraft = value }
                        commit(Int(value))
                    }
                ), in: Double(range.lowerBound)...Double(range.upperBound), step: 1) {
                    Text("字号")
                } onEditingChanged: { dragging in
                    if dragging {
                        sliderDraft = Double(clamp(size))
                    } else {
                        sliderDraft = nil
                    }
                }
                .labelsHidden()

                TextField("字号", text: Binding(
                    get: { (editingInput ? input : nil) ?? String(displayedSize) },
                    set: { input = $0 }
                ))
                .labelsHidden()
                .textFieldStyle(.roundedBorder)
                .multilineTextAlignment(.trailing)
                .monospacedDigit()
                .frame(width: 42)
                .help("输入 6–72 的整数字号")
                .focused($editingInput)
                .onSubmit {
                    submitInput()
                    editingInput = false
                }
                .onChange(of: editingInput) { focused in
                    if !focused { submitInput() }
                }
            }
            HStack(spacing: 5) {
                ForEach(presets, id: \.self) { preset in
                    Button {
                        apply(preset)
                    } label: {
                        Text("\(preset)").monospacedDigit().frame(maxWidth: .infinity)
                    }
                    .controlSize(.small)
                    .buttonStyle(.bordered)
                    .foregroundStyle(displayedSize == preset ? Color.accentColor : Color.primary)
                    .accessibilityLabel("字号 \(preset)")
                    .accessibilityAddTraits(displayedSize == preset ? .isSelected : [])
                }
            }
        }
    }

    private func clamp(_ value: Int) -> Int {
        min(range.upperBound, max(range.lowerBound, value))
    }

    private func apply(_ value: Int) {
        let value = clamp(value)
        if value != size { commit(value) }
    }

    private func submitInput() {
        guard let input else { return }
        self.input = nil
        if let value = Int(input.trimmingCharacters(in: .whitespacesAndNewlines)) {
            apply(value)
        }
    }
}

private struct PrinterProgressView: View {
    let progress: PrinterProgress

    var body: some View {
        VStack(alignment: .trailing, spacing: 3) {
            ProgressView(value: Double(progress.confirmed + progress.unconfirmed + progress.cancelled), total: Double(progress.total)) {
                HStack(spacing: 8) {
                    Text(progress.title)
                    Text("已确认 \(progress.confirmed)/\(progress.total) 份").monospacedDigit()
                    if progress.queued > 0 {
                        Text("排队 \(progress.queued) 份").monospacedDigit()
                    }
                }
                .font(.caption)
                .foregroundStyle(progress.phase == .failed ? Color.orange : Color.secondary)
            }
            .tint(progress.phase == .failed ? Color.orange : mint)
            .frame(width: 310)
            if progress.unconfirmed > 0 {
                Text("\(progress.unconfirmed) 份结果待核对，请勿直接重发").font(.caption).foregroundStyle(.secondary)
            }
            if progress.cancelled > 0 {
                Text("已取消 \(progress.cancelled) 份未发送任务").font(.caption).foregroundStyle(.secondary)
            }
            if progress.phase == .failed {
                Text(progress.message).font(.caption).foregroundStyle(.secondary)
            }
        }
    }
}

struct CropPreview: View {
    let image: NSImage
    @Binding var crop: [Double]
    var body: some View {
        GeometryReader { proxy in
            let ratio = min(proxy.size.width / max(1, image.size.width), proxy.size.height / max(1, image.size.height))
            let size = CGSize(width: image.size.width * ratio, height: image.size.height * ratio)
            let origin = CGPoint(x: (proxy.size.width - size.width) / 2, y: (proxy.size.height - size.height) / 2)
            ZStack(alignment: .topLeading) {
                Color(nsColor: .underPageBackgroundColor)
                Image(nsImage: image).resizable().frame(width: size.width, height: size.height).offset(x: origin.x, y: origin.y)
                Rectangle().fill(mint.opacity(0.15)).overlay(Rectangle().stroke(mint, lineWidth: 2))
                    .frame(width: (crop[2] - crop[0]) * size.width, height: (crop[3] - crop[1]) * size.height)
                    .offset(x: origin.x + crop[0] * size.width, y: origin.y + crop[1] * size.height)
            }.clipped().contentShape(Rectangle())
                .gesture(DragGesture(minimumDistance: 3).onChanged { value in
                    let imageRect = CGRect(origin: origin, size: size)
                    guard imageRect.contains(value.startLocation) else { return }
                    let x0 = (value.startLocation.x - origin.x) / size.width, y0 = (value.startLocation.y - origin.y) / size.height
                    let x1 = max(0, min(1, (value.location.x - origin.x) / size.width)), y1 = max(0, min(1, (value.location.y - origin.y) / size.height))
                    if abs(x1 - x0) > 0.01 && abs(y1 - y0) > 0.01 { crop = [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)] }
                })
        }
    }
}

struct FocusTextEditor: NSViewRepresentable {
    @ObservedObject var model: StudioModel
    func makeCoordinator() -> Coordinator { Coordinator(model) }
    func makeNSView(context: Context) -> NSScrollView {
        let scroll = NSTextView.scrollableTextView()
        let text = scroll.documentView as! NSTextView
        text.delegate = context.coordinator; text.isRichText = false; text.allowsUndo = true
        text.font = NSFont.systemFont(ofSize: 13); text.textContainerInset = NSSize(width: 7, height: 7)
        scroll.hasVerticalScroller = true
        return scroll
    }
    func updateNSView(_ scroll: NSScrollView, context: Context) {
        let text = scroll.documentView as! NSTextView
        if text.string != model.textDraft {
            let selection = text.selectedRange()
            text.string = model.textDraft
            text.setSelectedRange(NSRange(location: min(selection.location, (text.string as NSString).length), length: 0))
        }
        if context.coordinator.elementID != model.selected?.id {
            text.undoManager?.removeAllActions(); context.coordinator.elementID = model.selected?.id
        }
        if context.coordinator.focusRequest != model.focusTextRequest {
            context.coordinator.focusRequest = model.focusTextRequest
            scroll.window?.makeFirstResponder(text)
        }
        if context.coordinator.selectAllRequest != model.selectAllTextRequest {
            context.coordinator.selectAllRequest = model.selectAllTextRequest
            scroll.window?.makeFirstResponder(text)
            text.setSelectedRange(NSRange(location: 0, length: (text.string as NSString).length))
        }
    }
    @MainActor
    final class Coordinator: NSObject, NSTextViewDelegate {
        let model: StudioModel
        var focusRequest: Int
        var selectAllRequest: Int
        var elementID: String?
        init(_ model: StudioModel) { self.model = model; focusRequest = model.focusTextRequest; selectAllRequest = model.selectAllTextRequest }
        func textDidChange(_ notification: Notification) {
            if let text = notification.object as? NSTextView { model.editText(text.string) }
        }
    }
}

struct CanvasKeyboard: NSViewRepresentable {
    let model: StudioModel
    func makeNSView(context: Context) -> CanvasKeyView { let view = CanvasKeyView(); view.model = model; model.canvasResponder = view; return view }
    func updateNSView(_ view: CanvasKeyView, context: Context) { view.model = model }
}
final class CanvasKeyView: NSView {
    weak var model: StudioModel?
    override var acceptsFirstResponder: Bool { true }
    override func hitTest(_ point: NSPoint) -> NSView? { nil }
    @objc func copy(_ sender: Any?) { Task { await model?.perform("copy") } }
    @objc func cut(_ sender: Any?) { Task { await model?.perform("cut") } }
    @objc func paste(_ sender: Any?) { model?.pasteClipboard() }
    override func selectAll(_ sender: Any?) { if let model { model.selectAllTextRequest += 1 } }
    @objc func undo(_ sender: Any?) { Task { await model?.perform("undo") } }
    @objc func redo(_ sender: Any?) { Task { await model?.perform("redo") } }

    override func keyDown(with event: NSEvent) {
        guard let model else { return }
        let flags = event.modifierFlags.intersection(.deviceIndependentFlagsMask)
        if flags.contains(.command) {
            switch event.charactersIgnoringModifiers?.lowercased() {
            case "d": Task { await model.perform("duplicate") }
            case "c": Task { await model.perform("copy") }
            case "x": Task { await model.perform("cut") }
            case "v": model.pasteClipboard()
            case "a": model.selectAllTextRequest += 1
            case "z": Task { await model.perform(flags.contains(.shift) ? "redo" : "undo") }
            case "s": if flags.contains(.shift) || model.currentPreset == nil { model.presetName = ""; model.showSavePreset = true } else { Task { await model.updateCurrentPreset() } }
            default: super.keyDown(with: event)
            }
            return
        }
        let step = flags.contains(.shift) ? 10.0 : 1.0
        // Arrow keys are screen-relative, even when the editing view is rotated.
        var dx = 0.0, dy = 0.0
        switch event.keyCode {
        case 123: dx = -step
        case 124: dx = step
        case 125: dy = step
        case 126: dy = -step
        case 51, 117: Task { await model.perform("delete") }; return
        default: super.keyDown(with: event); return
        }
        let angle = -Double(model.state?.viewRotation ?? 0) * .pi / 180
        model.nudge((dx * cos(angle) - dy * sin(angle)).rounded(), (dx * sin(angle) + dy * cos(angle)).rounded())
    }
}
