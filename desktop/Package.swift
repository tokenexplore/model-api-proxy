// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "ModelProxyDesktop",
    platforms: [.macOS(.v13)],
    products: [.executable(name: "ModelProxyDesktop", targets: ["ModelProxyDesktop"])],
    targets: [
        .executableTarget(name: "ModelProxyDesktop"),
    ]
)
