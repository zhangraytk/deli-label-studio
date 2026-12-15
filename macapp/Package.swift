// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "DeliLabelStudio",
    platforms: [.macOS(.v13)],
    products: [.executable(name: "DeliLabelStudio", targets: ["DeliLabelStudio"])],
    targets: [.executableTarget(name: "DeliLabelStudio")]
)
