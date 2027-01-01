// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "LDRProtocol",
    platforms: [.iOS(.v17), .macOS(.v13)],
    products: [.library(name: "LDRProtocol", targets: ["LDRProtocol"])],
    targets: [
        .target(name: "LDRProtocol"),
        .testTarget(name: "LDRProtocolTests", dependencies: ["LDRProtocol"]),
    ]
)
