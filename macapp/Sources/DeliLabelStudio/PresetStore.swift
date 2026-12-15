import Foundation
import CryptoKit

struct PresetEntry: Codable, Identifiable {
    var id: String
    var name: String
    var design: LabelPreset
    var thumbnail: String?
    var defaultID: String?
}

struct PresetLibrary: Codable {
    var version = 1
    var entries: [PresetEntry] = []
    var deleted: [PresetEntry] = []
}

/// One atomic catalog keeps identity independent from editable display names.
final class PresetStore {
    let directory: URL
    private(set) var library = PresetLibrary()
    private(set) var defaults: [PresetEntry] = []
    private let fm = FileManager.default
    private var catalogURL: URL { directory.appendingPathComponent("library.json") }

    init(directory: URL = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("DeliLabelStudio/Presets")) {
        self.directory = directory
    }

    func load(defaults: [PresetEntry]) throws {
        self.defaults = defaults
        try fm.createDirectory(at: directory, withIntermediateDirectories: true)
        if fm.fileExists(atPath: catalogURL.path) {
            library = try JSONDecoder().decode(PresetLibrary.self, from: Data(contentsOf: catalogURL))
            return
        }
        var initial = PresetLibrary(entries: defaults)
        // Preserve old JSON files verbatim; migrate once, without silently skipping damage.
        for url in try fm.contentsOfDirectory(at: directory, includingPropertiesForKeys: nil).sorted(by: { $0.path < $1.path }) where url.pathExtension == "json" {
            let design = try JSONDecoder().decode(LabelPreset.self, from: Data(contentsOf: url))
            let name = url.deletingPathExtension().lastPathComponent
            initial.entries.append(PresetEntry(id: UUID().uuidString, name: uniqueName(name, entries: initial.entries), design: try managed(design), thumbnail: nil, defaultID: nil))
        }
        try commit(initial)
    }

    static func cleanName(_ raw: String) throws -> String {
        let name = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !name.isEmpty, name.count <= 100, !name.contains(where: { $0.isNewline || $0.asciiValue == 0 }) else {
            throw NSError(domain: "Preset", code: 1, userInfo: [NSLocalizedDescriptionKey: "名称需为 1–100 个字符"])
        }
        return name
    }

    func save(name raw: String, state: LabelState, replacing id: String? = nil) throws -> String {
        let name = try Self.cleanName(raw)
        var next = library
        let design = try managed(LabelPreset(state))
        if let id, let index = next.entries.firstIndex(where: { $0.id == id }) {
            next.entries[index].name = name
            next.entries[index].design = design
            next.entries[index].thumbnail = state.preview
        } else {
            next.entries.append(PresetEntry(id: UUID().uuidString, name: name, design: design, thumbnail: state.preview, defaultID: nil))
        }
        let savedID = id ?? next.entries.last!.id
        try commit(next)
        return savedID
    }

    func rename(_ id: String, name: String) throws {
        var next = library
        guard let index = next.entries.firstIndex(where: { $0.id == id }) else { return }
        next.entries[index].name = try Self.cleanName(name)
        try commit(next)
    }

    func delete(_ id: String) throws {
        var next = library
        guard let index = next.entries.firstIndex(where: { $0.id == id }) else { return }
        next.deleted.append(next.entries.remove(at: index))
        try commit(next)
    }

    func undoDelete() throws {
        var next = library
        guard var entry = next.deleted.popLast() else { return }
        entry.name = uniqueName(entry.name, entries: next.entries)
        next.entries.append(entry)
        try commit(next)
    }

    func restoreDefault(_ id: String) throws {
        guard let original = defaults.first(where: { $0.id == id }) else { return }
        var next = library
        next.entries.removeAll { $0.id == id }
        next.entries.append(original)
        next.deleted.removeAll { $0.id == id }
        try commit(next)
    }

    func restoreAllDefaults() throws {
        var next = library
        let ids = Set(defaults.map(\.id))
        next.entries.removeAll { ids.contains($0.id) }
        next.entries.append(contentsOf: defaults)
        next.deleted.removeAll { ids.contains($0.id) }
        try commit(next)
    }

    private func managed(_ design: LabelPreset) throws -> LabelPreset {
        var result = design
        let assets = directory.appendingPathComponent("Assets", isDirectory: true)
        try fm.createDirectory(at: assets, withIntermediateDirectories: true)
        for index in result.elements.indices {
            let keys: [WritableKeyPath<ElementInfo, String?>] = [\ElementInfo.image_path, \ElementInfo.file_path]
            for key in keys {
                guard let path = result.elements[index][keyPath: key], !path.isEmpty else { continue }
                let data = try Data(contentsOf: URL(fileURLWithPath: path))
                let digest = SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
                let ext = URL(fileURLWithPath: path).pathExtension
                let target = assets.appendingPathComponent(digest).appendingPathExtension(ext.isEmpty ? "img" : ext)
                if !fm.fileExists(atPath: target.path) { try data.write(to: target, options: .atomic) }
                result.elements[index][keyPath: key] = target.path
            }
        }
        return result
    }

    private func uniqueName(_ base: String, entries: [PresetEntry]) -> String {
        var name = base
        var count = 2
        while entries.contains(where: { $0.name == name }) { name = "\(base) (\(count))"; count += 1 }
        return name
    }

    private func commit(_ next: PresetLibrary) throws {
        let data = try JSONEncoder().encode(next)
        // A previous valid catalog is kept for recovery; writes replace the catalog atomically.
        if fm.fileExists(atPath: catalogURL.path) {
            try Data(contentsOf: catalogURL).write(to: directory.appendingPathComponent("library.backup"), options: .atomic)
        }
        try data.write(to: catalogURL, options: .atomic)
        library = next
    }
}
