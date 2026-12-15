// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "DeliLabelStudio",
    platforms: [.macOS(.v13)],
    products: [.executable(name: "DeliLabelStudio", targets: ["DeliLabelStudio"])],
    // The AppKit @main delegate lives in main.swift; suppress implicit script entry.
    targets: [.executableTarget(name: "DeliLabelStudio", swiftSettings: [.unsafeFlags(["-parse-as-library"])])]
)
