import AppKit
import Foundation
import SwiftUI

@MainActor
final class GatewayStore: ObservableObject {
    enum State: String {
        case stopped = "已停止", starting = "启动中", running = "运行中", stopping = "停止中", failed = "启动失败"
    }

    @Published var state: State = .stopped
    @Published var metadata: GatewayMetadata?
    @Published var configText = ""
    @Published var savedText = ""
    @Published var configPath = ""
    @Published var credentials: [String: String] = [:]
    @Published var logs = ""
    @Published var notice = ""
    @Published var isValidating = false
    @Published var readiness: [String: Bool] = [:]
    @Published var uptime = "—"
    @Published var requestCount = 0
    @Published var selectedPage = "overview"
    private var runtime: GatewayRuntime?
    private var child: Process?
    private var outputPipe: Pipe?
    private var monitor: Task<Void, Never>?
    private var operation = UUID()

    var isActive: Bool { [.starting, .running, .stopping].contains(state) }
    var dirty: Bool { configText != savedText }
    var baseURL: String { metadata?.server.baseURL?.absoluteString ?? "http://127.0.0.1:8766" }
    var availableCredentialNames: [String] { metadata?.credentialNames ?? ["MODEL_PROXY_API_KEY"] }

    init(runtime: GatewayRuntime? = nil, config: URL? = nil) {
        do {
            self.runtime = try runtime ?? GatewayRuntime.discover()
            guard let runtime = self.runtime else { return }
            let directory = runtime.workspace.appendingPathComponent(".runtime/desktop", isDirectory: true)
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
            var selected = config
            if selected == nil, let index = CommandLine.arguments.firstIndex(of: "--config"), index + 1 < CommandLine.arguments.count {
                selected = URL(fileURLWithPath: CommandLine.arguments[index + 1])
            }
            let preferences = directory.appendingPathComponent("preferences.json")
            if selected == nil, let data = try? Data(contentsOf: preferences),
               let stored = try? JSONDecoder().decode([String: String].self, from: data), let path = stored["config"],
               FileManager.default.fileExists(atPath: path) { selected = URL(fileURLWithPath: path) }
            let path = selected ?? runtime.workspace.appendingPathComponent("gateway.local.toml")
            if !FileManager.default.fileExists(atPath: path.path) {
                try FileManager.default.copyItem(at: runtime.sample, to: path)
                try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: path.path)
            }
            configPath = path.path
            configText = try String(contentsOf: path, encoding: .utf8)
            savedText = configText
            Task { await inspect() }
        } catch { notice = error.localizedDescription }
    }

    private func append(_ text: String) {
        let safe = GatewayRuntime.redact(text, credentials: credentials)
        logs += safe
        if logs.count > 150_000 { logs = String(logs.suffix(100_000)) }
    }

    func clearLogs() { logs = "" }

    func save() {
        guard !isActive else { return }
        do {
            try configText.write(toFile: configPath, atomically: true, encoding: .utf8)
            try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: configPath)
            savedText = configText
            notice = "配置已保存"
            Task { await inspect() }
        } catch { notice = error.localizedDescription }
    }

    func chooseConfig() {
        guard !isActive, !dirty else { notice = "请先保存当前配置"; return }
        let panel = NSOpenPanel()
        panel.title = "选择网关配置"
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = false
        guard panel.runModal() == .OK, let url = panel.url else { return }
        do {
            let text = try String(contentsOf: url, encoding: .utf8)
            configPath = url.path
            configText = text
            savedText = text
            if let runtime {
                let data = try JSONEncoder().encode(["config": configPath])
                try data.write(to: runtime.workspace.appendingPathComponent(".runtime/desktop/preferences.json"), options: .atomic)
            }
            Task { await inspect() }
        } catch { notice = error.localizedDescription }
    }

    func inspect() async {
        guard let runtime else { return }
        let url = URL(fileURLWithPath: configPath)
        let environment = credentials
        do {
            let result = try await Task.detached { try runtime.run(command: "inspect", config: url, credentials: environment) }.value
            guard url.path == configPath else { return }
            guard result.status == 0 else {
                metadata = nil
                notice = GatewayRuntime.redact(result.output, credentials: credentials)
                return
            }
            metadata = try JSONDecoder().decode(GatewayMetadata.self, from: Data(result.output.utf8))
        } catch { notice = error.localizedDescription }
    }

    func validate() async {
        guard let runtime, !isActive else { return }
        if dirty { save() }
        guard !dirty else { return }
        isValidating = true
        defer { isValidating = false }
        do {
            let url = URL(fileURLWithPath: configPath)
            let environment = credentials
            let result = try await Task.detached { try runtime.run(command: "check", config: url, credentials: environment) }.value
            append("\n[配置检查]\n" + result.output)
            notice = result.status == 0 ? "配置和本地凭据检查通过" : "检查未通过，请查看日志并补充配置或凭据"
            await inspect()
        } catch { notice = error.localizedDescription }
    }

    func start() async {
        guard !isActive, let runtime else { return }
        if dirty { save() }
        guard !dirty else { return }
        let token = UUID()
        operation = token
        state = .starting
        readiness = [:]
        notice = "正在启动网关…"
        await inspect()
        guard operation == token, state == .starting else { return }
        guard let url = metadata?.server.baseURL else { state = .failed; notice = "请先修正配置"; return }
        // Refuse to attach to a service that the app did not start.
        if await healthData(url: url) != nil {
            state = .failed
            notice = "该地址已有服务，请修改端口；应用不会接管已有进程"
            return
        }
        guard operation == token, state == .starting else { return }
        let process = runtime.process(command: "serve", config: URL(fileURLWithPath: configPath), credentials: credentials)
        let pipe = Pipe()
        process.standardOutput = pipe
        process.standardError = pipe
        process.standardInput = FileHandle.nullDevice
        outputPipe = pipe
        pipe.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            guard !data.isEmpty else { return }
            let text = String(decoding: data, as: UTF8.self)
            Task { @MainActor [weak self] in self?.append(text) }
        }
        process.terminationHandler = { [weak self] process in
            let status = process.terminationStatus
            Task { @MainActor [weak self] in
                guard let self, self.operation == token else { return }
                let stopping = self.state == .stopping
                self.state = stopping || status == 0 ? .stopped : .failed
                self.notice = stopping ? "网关已停止" : "服务已退出（\(status)），详情见日志"
                self.child = nil
                self.outputPipe?.fileHandleForReading.readabilityHandler = nil
                self.outputPipe = nil
                self.readiness = [:]
                self.uptime = "—"
                self.monitor?.cancel()
            }
        }
        do {
            try process.run()
            child = process
            append("\n[启动] \(url.absoluteString) · PID \(process.processIdentifier)\n")
            for _ in 0..<60 {
                guard operation == token, process.isRunning, state == .starting else { return }
                if let data = await healthData(url: url), data["service"] as? String == "model-api-proxy" {
                    guard process.isRunning, operation == token, state == .starting else { return }
                    state = .running
                    notice = "网关已启动"
                    await refreshStatus()
                    notice = readiness.values.allSatisfy({ $0 }) && !readiness.isEmpty
                        ? "网关已启动，本地凭据检查通过" : "网关已启动，部分供应商凭据待配置"
                    monitor = Task { [weak self] in
                        while !Task.isCancelled {
                            try? await Task.sleep(nanoseconds: 2_000_000_000)
                            guard !Task.isCancelled else { return }
                            await self?.refreshStatus()
                        }
                    }
                    return
                }
                try? await Task.sleep(nanoseconds: 150_000_000)
            }
            notice = "启动超时，请查看日志"
            stop()
        } catch {
            state = .failed
            notice = error.localizedDescription
            pipe.fileHandleForReading.readabilityHandler = nil
            outputPipe = nil
        }
    }

    func stop() {
        monitor?.cancel()
        guard let process = child, process.isRunning else {
            operation = UUID()
            state = .stopped
            return
        }
        state = .stopping
        process.terminate()
        Task { [weak self] in
            try? await Task.sleep(nanoseconds: 5_000_000_000)
            guard let self, self.child === process, process.isRunning else { return }
            kill(process.processIdentifier, SIGKILL)
        }
    }

    func shutdown() {
        monitor?.cancel()
        if let process = child, process.isRunning {
            process.terminate()
            let deadline = Date().addingTimeInterval(3)
            while process.isRunning && Date() < deadline { Thread.sleep(forTimeInterval: 0.05) }
            if process.isRunning { kill(process.processIdentifier, SIGKILL) }
        }
    }

    private func healthData(url: URL) async -> [String: Any]? {
        var request = URLRequest(url: url.appendingPathComponent("health"))
        request.timeoutInterval = 0.6
        guard let (data, _) = try? await URLSession.shared.data(for: request) else { return nil }
        // Even a non-gateway HTTP response means the port is already in use.
        return (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:]
    }

    func refreshStatus() async {
        guard let url = metadata?.server.baseURL, state == .running else { return }
        if let health = await healthData(url: url), let seconds = health["uptime_seconds"] as? Double {
            uptime = seconds < 60 ? "\(Int(seconds)) 秒" : "\(Int(seconds / 60)) 分钟"
        }
        let keyName = metadata?.server.api_key_env ?? "MODEL_PROXY_API_KEY"
        let key = credentials[keyName].flatMap { $0.isEmpty ? nil : $0 } ?? ProcessInfo.processInfo.environment[keyName]
        for path in ["ready", "metrics"] {
            var request = URLRequest(url: url.appendingPathComponent(path))
            request.timeoutInterval = 2
            if let key { request.setValue("Bearer \(key)", forHTTPHeaderField: "Authorization") }
            guard let (data, _) = try? await URLSession.shared.data(for: request),
                  let object = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else { continue }
            guard state == .running else { return }
            if path == "ready" { readiness = object["providers"] as? [String: Bool] ?? [:] }
            else { requestCount = object["requests_total"] as? Int ?? 0 }
        }
    }

    func copyEndpoint() {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(baseURL + "/v1", forType: .string)
        notice = "API 地址已复制"
    }
}
