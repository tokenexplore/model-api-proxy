import Foundation

struct GatewayMetadata: Decodable {
    struct Server: Decodable {
        let host: String
        let port: Int
        let api_key_env: String

        var baseURL: URL? {
            let displayHost = ["0.0.0.0", "::", "[::]"].contains(host) ? "127.0.0.1" : host
            var components = URLComponents()
            components.scheme = "http"
            components.host = displayHost.contains(":") && !displayHost.hasPrefix("[") ? "[\(displayHost)]" : displayHost
            components.port = port
            return components.url
        }
    }
    struct Provider: Decodable, Identifiable {
        let name: String
        let adapter: String
        let base_url: String?
        let api_key_env: String?
        var id: String { name }
    }
    struct Model: Decodable, Identifiable {
        let id: String
        let owned_by: String
        let upstream_model: String
        let endpoints: [String]
    }
    let server: Server
    let providers: [Provider]
    let models: [Model]

    var credentialNames: [String] {
        Array(Set([server.api_key_env] + providers.compactMap(\.api_key_env))).sorted()
    }
}

struct CommandResult {
    let status: Int32
    let output: String
}

enum RuntimeError: LocalizedError {
    case unavailable(String)
    var errorDescription: String? {
        switch self {
        case .unavailable(let message): return message
        }
    }
}

struct GatewayRuntime {
    let workspace: URL
    let python: URL
    let backend: URL
    let pythonHome: URL?
    let sample: URL

    static func discover(bundle: Bundle = .main) throws -> GatewayRuntime {
        let resource = bundle.resourceURL ?? URL(fileURLWithPath: FileManager.default.currentDirectoryPath)
        let infoPath = resource.appendingPathComponent("runtime.json")
        let info: [String: String]
        if let data = try? Data(contentsOf: infoPath),
           let value = try? JSONDecoder().decode([String: String].self, from: data) {
            info = value
        } else {
            info = [:]
        }
        let workspace = URL(fileURLWithPath: ProcessInfo.processInfo.environment["MODEL_PROXY_WORKSPACE"] ?? info["workspace"] ?? FileManager.default.currentDirectoryPath)
        let bundledHome = resource.appendingPathComponent("python")
        let bundledPython = bundledHome.appendingPathComponent("bin/python3")
        if FileManager.default.isExecutableFile(atPath: bundledPython.path) {
            return GatewayRuntime(workspace: workspace, python: bundledPython,
                                  backend: resource.appendingPathComponent("backend"), pythonHome: bundledHome,
                                  sample: resource.appendingPathComponent("gateway.example.toml"))
        }
        let python = workspace.appendingPathComponent(".venv/bin/python")
        guard FileManager.default.isExecutableFile(atPath: python.path) else {
            throw RuntimeError.unavailable("未找到 Python 运行时，请先运行 desktop/build.py 构建应用。")
        }
        return GatewayRuntime(workspace: workspace, python: python, backend: workspace, pythonHome: nil,
                              sample: workspace.appendingPathComponent("gateway.example.toml"))
    }

    func environment(credentials: [String: String]) -> [String: String] {
        var env = ProcessInfo.processInfo.environment
        // Do not inherit a Python environment from a shell or another application.
        env.removeValue(forKey: "VIRTUAL_ENV")
        env.removeValue(forKey: "PYTHONHOME")
        env["PYTHONPATH"] = backend.path
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONNOUSERSITE"] = "1"
        env["PYTHONSAFEPATH"] = "1"
        if let pythonHome { env["PYTHONHOME"] = pythonHome.path }
        for (key, value) in credentials where !value.isEmpty { env[key] = value }
        return env
    }

    func process(command: String, config: URL, credentials: [String: String]) -> Process {
        let process = Process()
        process.executableURL = python
        process.arguments = ["-m", "codex_api_proxy.gateway.cli", command, "--config", config.path]
        process.environment = environment(credentials: credentials)
        process.currentDirectoryURL = workspace
        return process
    }

    func run(command: String, config: URL, credentials: [String: String]) throws -> CommandResult {
        let process = process(command: command, config: config, credentials: credentials)
        let pipe = Pipe()
        process.standardOutput = pipe
        process.standardError = pipe
        try process.run()
        let data = pipe.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        return CommandResult(status: process.terminationStatus, output: String(decoding: data, as: UTF8.self))
    }

    static func redact(_ text: String, credentials: [String: String]) -> String {
        var result = text
        for value in credentials.values.sorted(by: { $0.count > $1.count }) where !value.isEmpty {
            result = result.replacingOccurrences(of: value, with: "<redacted>")
        }
        return result
    }
}
