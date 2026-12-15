import AppKit
import SwiftUI

private let accent = Color(red: 0.48, green: 0.91, blue: 0.77)
private let canvas = Color(red: 0.065, green: 0.078, blue: 0.09)
private let panel = Color(red: 0.10, green: 0.12, blue: 0.135)
private let muted = Color(red: 0.59, green: 0.65, blue: 0.67)

final class AppDelegate: NSObject, NSApplicationDelegate {
    weak var store: GatewayStore?
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
    func applicationWillTerminate(_ notification: Notification) {
        MainActor.assumeIsolated { store?.shutdown() }
    }
}

struct ModelProxyApp: App {
    @StateObject private var store = GatewayStore()
    @NSApplicationDelegateAdaptor(AppDelegate.self) var delegate

    var body: some Scene {
        WindowGroup("Model API Proxy") {
            WorkspaceView(store: store)
                .onAppear { delegate.store = store; NSApp.activate(ignoringOtherApps: true) }
                .preferredColorScheme(.dark)
                .frame(minWidth: 1060, minHeight: 740)
        }
        .defaultSize(width: 1180, height: 820)
        .windowStyle(.hiddenTitleBar)
        .commands {
            CommandGroup(after: .saveItem) {
                Button("保存配置") { store.save() }.keyboardShortcut("s").disabled(store.isActive)
                Button(store.isActive ? "停止网关" : "启动网关") {
                    if store.isActive { store.stop() } else { Task { await store.start() } }
                }.keyboardShortcut(.return, modifiers: .command)
            }
        }
    }
}

struct WorkspaceView: View {
    @ObservedObject var store: GatewayStore
    private let pages = [("overview", "总览", "square.grid.2x2"), ("models", "模型路由", "arrow.triangle.branch"),
                         ("config", "配置与凭据", "slider.horizontal.3"), ("logs", "运行日志", "terminal")]

    var body: some View {
        HStack(spacing: 0) {
            VStack(alignment: .leading, spacing: 0) {
                HStack(spacing: 10) {
                    Image(systemName: "arrow.triangle.branch").font(.system(size: 23, weight: .semibold)).foregroundColor(accent)
                        .frame(width: 42, height: 42).background(accent.opacity(0.10)).cornerRadius(12)
                    VStack(alignment: .leading, spacing: 3) {
                        Text("MODEL PROXY").font(.system(size: 13, weight: .bold, design: .monospaced)).tracking(0.7)
                        Text("模型中转工作台").font(.system(size: 11)).foregroundColor(muted)
                    }
                }.padding(.top, 42).padding(.bottom, 38)
                Text("工作空间").font(.system(size: 10, weight: .semibold)).foregroundColor(muted).padding(.bottom, 14)
                ForEach(pages, id: \.0) { page in
                    Button { store.selectedPage = page.0 } label: {
                        HStack(spacing: 11) {
                            Image(systemName: page.2).frame(width: 17)
                            Text(page.1).font(.system(size: 13, weight: .medium))
                            Spacer()
                            if page.0 == "models" {
                                Text("\(store.metadata?.models.count ?? 0)").font(.system(size: 10, design: .monospaced))
                            }
                        }.foregroundColor(store.selectedPage == page.0 ? accent : muted)
                            .padding(.horizontal, 13).padding(.vertical, 13)
                            .background(store.selectedPage == page.0 ? accent.opacity(0.09) : .clear).cornerRadius(9)
                    }.buttonStyle(.plain).padding(.bottom, 5)
                }
                Spacer()
                VStack(alignment: .leading, spacing: 9) {
                    HStack(spacing: 7) { Circle().fill(store.state == .running ? accent : muted).frame(width: 6, height: 6); Text(store.state.rawValue).font(.system(size: 11, weight: .medium)) }
                    Text("本地运行 · 凭据由你掌控").font(.system(size: 10)).foregroundColor(muted)
                }.padding(14).frame(maxWidth: .infinity, alignment: .leading).background(panel).cornerRadius(10)
                Text("v0.2.0  /  macOS").font(.system(size: 10, design: .monospaced)).foregroundColor(muted.opacity(0.7)).padding(.top, 14)
            }.padding(.horizontal, 20).padding(.bottom, 24).frame(width: 218).background(Color(red: 0.045, green: 0.057, blue: 0.065))
            Rectangle().fill(Color.white.opacity(0.06)).frame(width: 1)
            VStack(alignment: .leading, spacing: 0) {
                header
                Divider().overlay(Color.white.opacity(0.03))
                Group {
                    switch store.selectedPage {
                    case "models": models
                    case "config": configuration
                    case "logs": logs
                    default: overview
                    }
                }.frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                HStack(spacing: 8) {
                    Image(systemName: "info.circle").foregroundColor(accent.opacity(0.7))
                    Text(store.notice.isEmpty ? "配置模型路由，启动后将客户端连接到统一 API 地址。" : store.notice)
                        .font(.system(size: 11)).foregroundColor(muted).lineLimit(2)
                    Spacer()
                }.padding(.horizontal, 28).padding(.vertical, 13).background(Color.black.opacity(0.12))
            }.background(canvas)
        }.tint(accent)
    }

    private var header: some View {
        HStack {
            VStack(alignment: .leading, spacing: 6) {
                Text(pages.first(where: { $0.0 == store.selectedPage })?.1 ?? "总览").font(.system(size: 21, weight: .semibold))
                Text("MODEL API PROXY").font(.system(size: 9, weight: .medium, design: .monospaced)).tracking(1.5).foregroundColor(muted)
            }
            Spacer()
            if store.state == .running {
                Label("运行中", systemImage: "circle.fill").font(.system(size: 10, weight: .medium)).foregroundColor(accent)
                    .padding(.horizontal, 12).padding(.vertical, 7).background(accent.opacity(0.08)).clipShape(Capsule())
            }
            Button { Task { await store.validate() } } label: {
                Label(store.isValidating ? "检查中" : "检查配置", systemImage: "checkmark.shield")
            }.buttonStyle(SecondaryButton()).disabled(store.isActive || store.isValidating)
            Button {
                if store.isActive { store.stop() } else { Task { await store.start() } }
            } label: {
                Label(store.isActive ? "停止网关" : "启动网关", systemImage: store.isActive ? "stop.fill" : "play.fill")
            }.buttonStyle(PrimaryButton()).disabled(store.state == .stopping || store.isValidating)
                .accessibilityIdentifier("gatewayToggle")
        }.padding(.horizontal, 28).padding(.top, 32).padding(.bottom, 23)
    }

    private var overview: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 22) {
                VStack(alignment: .leading, spacing: 11) {
                    Text("ONE ENDPOINT. EVERY MODEL.").font(.system(size: 10, weight: .semibold, design: .monospaced)).tracking(1).foregroundColor(accent)
                    Text("把模型，接到同一个入口。").font(.system(size: 28, weight: .semibold))
                    Text("按模型选择上游，让协议差异留在网关里。").font(.system(size: 13)).foregroundColor(muted)
                    HStack {
                        Text(store.baseURL + "/v1").font(.system(size: 15, weight: .medium, design: .monospaced)).textSelection(.enabled)
                        Spacer()
                        Button { store.copyEndpoint() } label: { Label("复制地址", systemImage: "doc.on.doc") }.buttonStyle(SecondaryButton())
                    }.padding(16).background(Color.black.opacity(0.22)).cornerRadius(10).padding(.top, 10)
                }.padding(24).frame(maxWidth: .infinity, alignment: .leading)
                    .background(LinearGradient(colors: [Color(red: 0.11, green: 0.19, blue: 0.18), panel], startPoint: .topLeading, endPoint: .bottomTrailing))
                    .cornerRadius(15).overlay(RoundedRectangle(cornerRadius: 15).stroke(accent.opacity(0.13), lineWidth: 1))
                HStack(spacing: 14) {
                    stat("已配置供应商", value: "\(store.metadata?.providers.count ?? 0)", icon: "server.rack")
                    stat("模型别名", value: "\(store.metadata?.models.count ?? 0)", icon: "arrow.triangle.branch")
                    stat("中转请求", value: "\(store.requestCount)", icon: "arrow.left.arrow.right")
                    stat("运行时间", value: store.uptime, icon: "clock")
                }
                VStack(alignment: .leading, spacing: 16) {
                    HStack { Text("供应商连接").font(.system(size: 15, weight: .semibold)); Spacer(); Text("本地凭据状态").font(.system(size: 10)).foregroundColor(muted) }
                    ForEach(store.metadata?.providers ?? []) { provider in
                        HStack(spacing: 12) {
                            Image(systemName: provider.adapter == "codex" ? "terminal" : "network").foregroundColor(accent)
                                .frame(width: 34, height: 34).background(accent.opacity(0.07)).cornerRadius(9)
                            VStack(alignment: .leading, spacing: 4) {
                                Text(provider.name).font(.system(size: 13, weight: .semibold))
                                Text(provider.adapter == "codex" ? "Codex 本地登录" : provider.base_url ?? provider.adapter)
                                    .font(.system(size: 10, design: .monospaced)).foregroundColor(muted).lineLimit(1)
                            }
                            Spacer()
                            Text(provider.adapter.uppercased()).font(.system(size: 9, design: .monospaced)).foregroundColor(muted)
                            let ready = store.readiness[provider.name]
                            Text(ready == nil ? "待检查" : ready! ? "可用" : "凭据缺失")
                                .font(.system(size: 10, weight: .medium)).foregroundColor(ready == true ? accent : muted)
                                .frame(width: 64).padding(.vertical, 6).background(Color.white.opacity(0.04)).clipShape(Capsule())
                        }.padding(.vertical, 4)
                    }
                    if store.metadata == nil { Text("请先检查或修正配置。").foregroundColor(muted).font(.system(size: 12)) }
                }.padding(22).background(panel).cornerRadius(13)
                HStack(spacing: 10) {
                    Image(systemName: "lock.shield").foregroundColor(accent)
                    Text("上游密钥与本地访问密钥分离。就绪检查仅验证本地凭据，不调用模型。").font(.system(size: 11)).foregroundColor(muted)
                }.padding(.horizontal, 3)
            }.padding(28)
        }
    }

    private func stat(_ title: String, value: String, icon: String) -> some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack { Text(title).font(.system(size: 10)).foregroundColor(muted); Spacer(); Image(systemName: icon).font(.system(size: 12)).foregroundColor(muted) }
            Text(value).font(.system(size: 23, weight: .medium, design: .rounded))
        }.padding(18).frame(maxWidth: .infinity, alignment: .leading).background(panel).cornerRadius(12)
    }

    private var models: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                Text("从模型名，到上游能力").font(.system(size: 23, weight: .semibold))
                Text("别名固定路由；也可直接使用 provider/model 调用任意上游型号。").font(.system(size: 12)).foregroundColor(muted)
                ForEach(store.metadata?.models ?? []) { model in
                    VStack(alignment: .leading, spacing: 16) {
                        HStack {
                            Text(model.id).font(.system(size: 18, weight: .semibold, design: .monospaced)).foregroundColor(accent)
                            Image(systemName: "arrow.right").foregroundColor(muted).padding(.horizontal, 5)
                            Text(model.upstream_model).font(.system(size: 13, design: .monospaced)).textSelection(.enabled)
                            Spacer()
                            Text(model.owned_by).font(.system(size: 11)).foregroundColor(muted)
                        }
                        Text(model.endpoints.map { "/v1/" + $0 }.joined(separator: "   ·   "))
                            .font(.system(size: 10, design: .monospaced)).foregroundColor(muted).textSelection(.enabled)
                    }.padding(22).background(panel).cornerRadius(12)
                }
                if store.metadata?.models.isEmpty != false {
                    Label("还没有模型别名，请在配置中添加 [models.别名]。", systemImage: "plus.circle")
                        .font(.system(size: 13)).foregroundColor(muted).padding(24)
                }
                Button { store.selectedPage = "config" } label: { Label("编辑模型配置", systemImage: "slider.horizontal.3") }.buttonStyle(SecondaryButton())
            }.padding(28)
        }
    }

    private var configuration: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack {
                VStack(alignment: .leading, spacing: 5) {
                    Text("网关配置").font(.system(size: 16, weight: .semibold))
                    Text(store.configPath).font(.system(size: 10, design: .monospaced)).foregroundColor(muted).lineLimit(1).truncationMode(.middle).help(store.configPath)
                }
                Spacer()
                if store.dirty { Text("未保存").font(.system(size: 10)).foregroundColor(.orange) }
                Button("打开配置…") { store.chooseConfig() }.buttonStyle(SecondaryButton()).disabled(store.isActive || store.dirty)
                Button("保存") { store.save() }.buttonStyle(PrimaryButton()).disabled(store.isActive || !store.dirty)
            }
            TextEditor(text: $store.configText).font(.system(size: 12, design: .monospaced))
                .scrollContentBackground(.hidden).padding(12).background(Color.black.opacity(0.2)).cornerRadius(10)
                .disabled(store.isActive).accessibilityIdentifier("configEditor")
            VStack(alignment: .leading, spacing: 10) {
                HStack { Text("会话凭据").font(.system(size: 13, weight: .semibold)); Text("仅保存在内存，退出后清除").font(.system(size: 10)).foregroundColor(muted); Spacer() }
                ForEach(store.availableCredentialNames, id: \.self) { name in
                    HStack {
                        Text(name).font(.system(size: 10, design: .monospaced)).frame(width: 225, alignment: .leading)
                        SecureField("留空则沿用进程环境变量", text: Binding(get: { store.credentials[name] ?? "" }, set: { store.credentials[name] = $0 }))
                            .textFieldStyle(.roundedBorder).disabled(store.isActive)
                    }
                }
                Text("Codex 复用 ~/.codex/auth.json；其他供应商按配置中的 api_key_env 填入。修改配置后保存以更新凭据项。")
                    .font(.system(size: 10)).foregroundColor(muted)
            }.padding(16).background(panel).cornerRadius(10)
            if store.isActive { Text("停止网关后可修改配置和凭据。").font(.system(size: 11)).foregroundColor(muted) }
        }.padding(28)
    }

    private var logs: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack {
                Text("实时运行日志").font(.system(size: 17, weight: .semibold))
                Spacer()
                Text("最多保留约 150 KB").font(.system(size: 10)).foregroundColor(muted)
                Button("清空") { store.clearLogs() }.buttonStyle(SecondaryButton())
            }
            ScrollViewReader { proxy in
                ScrollView {
                    VStack(alignment: .leading) {
                        Text(store.logs.isEmpty ? "启动服务或检查配置后，日志会显示在这里。" : store.logs)
                            .font(.system(size: 11, design: .monospaced)).foregroundColor(Color.white.opacity(0.75))
                            .textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
                        Color.clear.frame(height: 1).id("logBottom")
                    }.padding(16)
                }.background(Color.black.opacity(0.22)).cornerRadius(12)
                    .onChange(of: store.logs) { _ in proxy.scrollTo("logBottom", anchor: .bottom) }
            }
            Text("日志来自应用管理的服务进程。密钥输入会被遮蔽；请谨慎启用 debug 日志。").font(.system(size: 10)).foregroundColor(muted)
        }.padding(28)
    }
}

private struct PrimaryButton: ButtonStyle {
    @Environment(\.isEnabled) private var enabled
    func makeBody(configuration: Configuration) -> some View {
        configuration.label.font(.system(size: 11, weight: .semibold)).padding(.horizontal, 15).padding(.vertical, 10)
            .foregroundColor(canvas).background(accent.opacity(configuration.isPressed ? 0.7 : 1)).cornerRadius(8).opacity(enabled ? 1 : 0.35)
    }
}

private struct SecondaryButton: ButtonStyle {
    @Environment(\.isEnabled) private var enabled
    func makeBody(configuration: Configuration) -> some View {
        configuration.label.font(.system(size: 11, weight: .medium)).padding(.horizontal, 12).padding(.vertical, 9)
            .foregroundColor(muted).background(Color.white.opacity(configuration.isPressed ? 0.09 : 0.04)).cornerRadius(8)
            .overlay(RoundedRectangle(cornerRadius: 8).stroke(Color.white.opacity(0.07)))
            .opacity(enabled ? 1 : 0.35)
    }
}
