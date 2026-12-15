import AppKit
import Darwin
import Foundation

@main
enum DesktopEntryPoint {
    @MainActor static func main() {
        if CommandLine.arguments.contains("--self-test") {
            Task { @MainActor in
                do {
                    try await DesktopSelfTests.run()
                    print("Desktop self-tests passed: metadata, IPv4/IPv6, credentials, real CLI start/stop/restart")
                    exit(0)
                } catch {
                    fputs("Desktop self-test failed: \(error.localizedDescription)\n", stderr)
                    exit(1)
                }
            }
            RunLoop.main.run()
        } else {
            ModelProxyApp.main()
        }
    }
}

enum DesktopSelfTests {
    private static func expect(_ value: Bool, _ description: String) throws {
        guard value else { throw RuntimeError.unavailable(description) }
    }

    private static func unusedPort() throws -> UInt16 {
        let descriptor = socket(AF_INET, SOCK_STREAM, 0)
        guard descriptor >= 0 else { throw RuntimeError.unavailable("Cannot create test socket") }
        defer { close(descriptor) }
        var address = sockaddr_in()
        address.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        address.sin_family = sa_family_t(AF_INET)
        address.sin_addr.s_addr = inet_addr("127.0.0.1")
        let bound = withUnsafePointer(to: &address) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { bind(descriptor, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) }
        }
        guard bound == 0 else { throw RuntimeError.unavailable("Cannot bind test socket") }
        var length = socklen_t(MemoryLayout<sockaddr_in>.size)
        _ = withUnsafeMutablePointer(to: &address) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { getsockname(descriptor, $0, &length) }
        }
        return UInt16(bigEndian: address.sin_port)
    }

    @MainActor static func run() async throws {
        let data = Data("""
        {"server":{"host":"127.0.0.1","port":8766,"api_key_env":"LOCAL_KEY"},
         "providers":[{"name":"a","adapter":"openai","base_url":"https://example.test/v1","api_key_env":"REMOTE_KEY"},
                      {"name":"b","adapter":"codex","base_url":null,"api_key_env":null}],
         "models":[{"id":"fast","owned_by":"a","upstream_model":"org/model","endpoints":["chat/completions"]}]}
        """.utf8)
        let metadata = try JSONDecoder().decode(GatewayMetadata.self, from: data)
        try expect(metadata.server.baseURL?.absoluteString == "http://127.0.0.1:8766", "Incorrect endpoint URL")
        try expect(metadata.models[0].upstream_model == "org/model", "Incorrect model metadata")
        try expect(metadata.credentialNames == ["LOCAL_KEY", "REMOTE_KEY"], "Incorrect credential metadata")
        let publicServer = GatewayMetadata.Server(host: "0.0.0.0", port: 9000, api_key_env: "KEY")
        try expect(publicServer.baseURL?.absoluteString == "http://127.0.0.1:9000", "Public bind must connect via loopback")
        let ipv6 = GatewayMetadata.Server(host: "::1", port: 9000, api_key_env: "KEY")
        try expect(ipv6.baseURL != nil, "IPv6 URL must be valid")
        try expect(GatewayRuntime.redact("token abc123 and abc", credentials: ["A": "abc", "B": "abc123"]) == "token <redacted> and <redacted>", "Credential redaction failed")
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        let runtime = GatewayRuntime(workspace: root, python: root.appendingPathComponent(".venv/bin/python"), backend: root,
                                     pythonHome: nil, sample: root.appendingPathComponent("gateway.example.toml"))
        let env = runtime.environment(credentials: ["REMOTE_KEY": "secret"])
        try expect(env["PYTHONPATH"] == root.path && env["REMOTE_KEY"] == "secret", "Runtime environment failed")
        try expect(env["PYTHONSAFEPATH"] == "1" && env["PYTHONNOUSERSITE"] == "1", "Bundled runtime must not import from cwd or user site")
        let process = runtime.process(command: "serve", config: URL(fileURLWithPath: "/tmp/config with spaces.toml"), credentials: [:])
        try expect(process.arguments?.last == "/tmp/config with spaces.toml", "Config paths must not be shell-split")
        let directory = root.appendingPathComponent(".runtime/desktop-tests/\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: directory) }
        let config = directory.appendingPathComponent("test.toml")
        try """
        [server]
        port = \(try unusedPort())
        api_key_env = "TEST_SWIFT_KEY"
        [providers.local]
        adapter = "openai"
        base_url = "http://127.0.0.1:1/v1"
        [models.test]
        provider = "local"
        model = "test-model"
        """.write(to: config, atomically: true, encoding: .utf8)
        let store = GatewayStore(runtime: runtime, config: config)
        store.credentials["TEST_SWIFT_KEY"] = "test-swift-secret"
        defer { store.shutdown() }
        for index in 0..<2 {
            if index == 0 {
                let first = Task { await store.start() }
                let second = Task { await store.start() }
                await first.value
                await second.value
            } else { await store.start() }
            try expect(store.state == .running, store.notice + "\n" + store.logs)
            try expect(store.metadata?.models.first?.id == "test", "Desktop model metadata missing")
            try expect(store.readiness["local"] == true, "Desktop readiness missing")
            store.stop()
            for _ in 0..<100 where store.state == .stopping {
                try await Task.sleep(nanoseconds: 50_000_000)
            }
            try expect(store.state == .stopped, "Desktop failed to stop gateway\n" + store.logs)
        }
        try expect(!store.logs.contains("test-swift-secret"), "Credential leaked to logs")
    }
}
