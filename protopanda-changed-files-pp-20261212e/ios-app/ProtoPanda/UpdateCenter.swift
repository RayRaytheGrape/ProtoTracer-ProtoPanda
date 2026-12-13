import SwiftUI
import UIKit

/// Keeps everything up to date through the phone. On the ProtoPanda hotspot the head has no internet, but
/// the phone does (mobile data). So the phone downloads the update bundle (.ppu: Pi app and ESP firmware
/// in one file) from GitHub, keeps it, and pushes it to the head when it's connected.
@MainActor
final class UpdateCenter: NSObject, ObservableObject, URLSessionTaskDelegate, URLSessionDownloadDelegate {
    static let repo = "RayRaytheGrape/ProtoTracer-ProtoPanda"

    struct Release: Equatable {
        let tag: String
        let name: String
        let notes: String
        let url: URL
        let file: String
        let size: Int
    }

    @Published var latest: Release?
    @Published var appBuild: (build: Int, ipa: URL)?
    @Published var checkError: String?
    @Published var checking = false
    @Published var downloadPct: Double?
    @Published var uploadPct: Double?
    @Published var cached: Release?
    @Published var headInfo: [String: Any] = [:]
    @Published var message = ""

    private var downloadCont: CheckedContinuation<URL?, Never>?
    private lazy var session = URLSession(configuration: .default, delegate: self, delegateQueue: .main)

    var thisBuild: Int { Int(Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String ?? "0") ?? 0 }
    var appVersion: String { Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "?" }
    var piVersion: String { headInfo["pi"] as? String ?? "?" }
    var espVersion: String { headInfo["fw"] as? String ?? "?" }
    var headPhase: String { (headInfo["state"] as? [String: Any])?["phase"] as? String ?? "" }
    var headMessage: String {
        if let m = (headInfo["state"] as? [String: Any])?["msg"] as? String, !m.isEmpty { return m }
        return (headInfo["result"] as? [String: Any])?["msg"] as? String ?? ""
    }
    var headBusy: Bool {
        ["checking", "downloading", "staging", "installing", "flashing"].contains(headPhase) || (headInfo["applying"] as? Bool ?? false)
    }
    var headIsCurrent: Bool { latest != nil && latest?.tag == piVersion }
    var appUpdate: Bool { (appBuild?.build ?? 0) > thisBuild }

    private var folder: URL {
        let d = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0].appendingPathComponent("updates")
        try? FileManager.default.createDirectory(at: d, withIntermediateDirectories: true)
        return d
    }
    private var cachedFile: URL? {
        guard let c = cached else { return nil }
        let f = folder.appendingPathComponent(c.file)
        return FileManager.default.fileExists(atPath: f.path) ? f : nil
    }

    override init() {
        super.init()
        if let d = UserDefaults.standard.dictionary(forKey: "cachedRelease"), let r = Self.release(from: d) { cached = r }
    }

    // MARK: GitHub (over the phone's own internet)
    func checkGitHub() async {
        checking = true
        checkError = nil
        defer { checking = false }
        do {
            var req = URLRequest(url: URL(string: "https://api.github.com/repos/\(Self.repo)/releases/latest")!)
            req.setValue("application/vnd.github+json", forHTTPHeaderField: "Accept")
            req.timeoutInterval = 15
            let (data, resp) = try await URLSession.shared.data(for: req)
            guard (resp as? HTTPURLResponse)?.statusCode == 200,
                  let j = try JSONSerialization.jsonObject(with: data) as? [String: Any] else { throw URLError(.badServerResponse) }
            let assets = j["assets"] as? [[String: Any]] ?? []
            guard let a = assets.first(where: { ($0["name"] as? String ?? "").hasSuffix(".ppu") }),
                  let u = URL(string: a["browser_download_url"] as? String ?? "") else {
                checkError = "The latest release has no .ppu update file"
                return
            }
            latest = Release(tag: j["tag_name"] as? String ?? "", name: j["name"] as? String ?? (j["tag_name"] as? String ?? ""),
                             notes: String((j["body"] as? String ?? "").prefix(1500)), url: u,
                             file: a["name"] as? String ?? "update.ppu", size: a["size"] as? Int ?? 0)
        } catch {
            checkError = "Can't reach GitHub. On the hotspot, turn on mobile data (Settings → Mobile Data → ProtoPanda), or download at home."
        }
        await checkApp()
    }

    func checkApp() async {
        var req = URLRequest(url: URL(string: "https://api.github.com/repos/\(Self.repo)/releases/tags/ios-app-latest")!)
        req.timeoutInterval = 15
        guard let (data, _) = try? await URLSession.shared.data(for: req),
              let j = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else { return }
        let title = j["name"] as? String ?? ""
        let build = Int(title.components(separatedBy: CharacterSet.decimalDigits.inverted).filter { !$0.isEmpty }.last ?? "") ?? 0
        let ipa = (j["assets"] as? [[String: Any]] ?? []).first { ($0["name"] as? String ?? "").hasSuffix(".ipa") }
        if let s = ipa?["browser_download_url"] as? String, let u = URL(string: s) { appBuild = (build, u) }
    }

    func download() async {
        guard let r = latest, downloadPct == nil else { return }
        downloadPct = 0
        message = "Downloading \(r.file)…"
        let tmp: URL? = await withCheckedContinuation { cont in
            downloadCont = cont
            session.downloadTask(with: r.url).resume()
        }
        downloadPct = nil
        guard let t = tmp else { message = "Download failed. Try again when the phone has internet."; return }
        let dest = folder.appendingPathComponent(r.file)
        try? FileManager.default.removeItem(at: dest)
        do {
            try FileManager.default.moveItem(at: t, to: dest)
            // keep only the newest bundle
            for f in (try? FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)) ?? [] where f != dest {
                try? FileManager.default.removeItem(at: f)
            }
            cached = r
            UserDefaults.standard.set(Self.dict(r), forKey: "cachedRelease")
            message = "Saved on the phone. Install it whenever you're connected to the head."
            Haptics.success()
        } catch {
            message = "Couldn't save the download"
        }
    }

    nonisolated func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didFinishDownloadingTo location: URL) {
        // the file is deleted when this returns: move it somewhere safe first
        let keep = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString + ".ppu")
        let ok = (try? FileManager.default.moveItem(at: location, to: keep)) != nil
        let status = (downloadTask.response as? HTTPURLResponse)?.statusCode ?? 0
        Task { @MainActor in
            self.downloadCont?.resume(returning: ok && status == 200 ? keep : nil)
            self.downloadCont = nil
        }
    }

    nonisolated func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didWriteData: Int64,
                                totalBytesWritten: Int64, totalBytesExpectedToWrite: Int64) {
        guard totalBytesExpectedToWrite > 0 else { return }
        let p = Double(totalBytesWritten) / Double(totalBytesExpectedToWrite)
        Task { @MainActor in self.downloadPct = p }
    }

    nonisolated func urlSession(_ session: URLSession, task: URLSessionTask, didSendBodyData bytesSent: Int64,
                                totalBytesSent: Int64, totalBytesExpectedToSend: Int64) {
        guard totalBytesExpectedToSend > 0 else { return }
        let p = Double(totalBytesSent) / Double(totalBytesExpectedToSend)
        Task { @MainActor in self.uploadPct = p }
    }

    nonisolated func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        if error != nil, task is URLSessionDownloadTask {
            Task { @MainActor in
                self.downloadCont?.resume(returning: nil)
                self.downloadCont = nil
            }
        }
    }

    // MARK: the head
    func refreshHead(_ api: HeadAPI) async {
        let r = await api.get("/api/update", timeout: 5)
        if r.ok { headInfo = r.json }
    }

    /// Sends the bundle saved on the phone to the head, which installs it (Pi first, then it flashes the ESP).
    func install(_ api: HeadAPI, force: Bool) async {
        guard let file = cachedFile, let c = cached, uploadPct == nil else { return }
        uploadPct = 0
        message = "Sending \(c.file) to the head…"
        let q = c.file.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? "update.ppu"
        var req = URLRequest(url: api.url("/api/update/upload?name=\(q)&force=\(force ? 1 : 0)"))
        req.httpMethod = "POST"
        req.timeoutInterval = 600
        req.setValue("application/octet-stream", forHTTPHeaderField: "Content-Type")
        do {
            let (data, resp) = try await session.upload(for: req, fromFile: file)
            let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
            let j = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:]
            message = code == 200 ? "The head is installing it. It restarts by itself when it's done; keep it powered."
                                  : (j["error"] as? String ?? "The head refused the file (\(code))")
            if code == 200 { Haptics.success() }
        } catch {
            message = "Lost the head while sending. Check you're on its Wi-Fi and try again."
        }
        uploadPct = nil
        await refreshHead(api)
    }

    /// When the head itself has internet (home Wi-Fi), it can fetch the update on its own.
    func headOnline(_ api: HeadAPI, force: Bool) async {
        let r = await api.post("/api/update/online", ["force": force], timeout: 15)
        message = r.ok ? "The head is downloading the update itself…" : (r.error ?? "Failed")
        await refreshHead(api)
    }

    private static func dict(_ r: Release) -> [String: Any] {
        ["tag": r.tag, "name": r.name, "notes": r.notes, "url": r.url.absoluteString, "file": r.file, "size": r.size]
    }

    private static func release(from d: [String: Any]) -> Release? {
        guard let u = URL(string: d["url"] as? String ?? "") else { return nil }
        return Release(tag: d["tag"] as? String ?? "", name: d["name"] as? String ?? "", notes: d["notes"] as? String ?? "",
                       url: u, file: d["file"] as? String ?? "update.ppu", size: d["size"] as? Int ?? 0)
    }
}

struct UpdateView: View {
    @EnvironmentObject var store: HeadStore
    @StateObject private var up = UpdateCenter()
    @State private var force = false
    @State private var poll: Task<Void, Never>?

    static let sourceURL = "https://github.com/\(UpdateCenter.repo)/releases/download/ios-app-latest/source.json"

    var body: some View {
        ScrollView {
            VStack(spacing: 12) {
                Card(title: "The head") {
                    row("Pi", up.piVersion)
                    row("ESP firmware", up.espVersion)
                    if !up.headMessage.isEmpty {
                        Text(up.headMessage).font(.subheadline).foregroundColor(up.headBusy ? .ppAccent : .ppDim)
                    }
                    if let pct = (up.headInfo["state"] as? [String: Any])?["pct"] as? Double {
                        ProgressView(value: pct / 100).tint(.ppAccent)
                    }
                }
                Card(title: "Latest release") {
                    if let r = up.latest {
                        row(r.name, String(format: "%.1f MB", Double(r.size) / 1_048_576))
                        if up.headIsCurrent { Label("The head already has it", systemImage: "checkmark.seal.fill").foregroundColor(.ppAccent).font(.subheadline) }
                        if !r.notes.isEmpty { Text(r.notes).font(.caption).foregroundColor(.ppDim).lineLimit(6) }
                    } else if let e = up.checkError {
                        Text(e).font(.subheadline).foregroundColor(.orange)
                    } else {
                        Text(up.checking ? "Checking GitHub…" : "Not checked yet").foregroundColor(.ppDim)
                    }
                    TapButton(action: { await up.checkGitHub() }) { Label("Check GitHub", systemImage: "arrow.clockwise") }
                }
                Card(title: "Update the head") {
                    if let c = up.cached {
                        Label("On this phone: \(c.name)", systemImage: "iphone").font(.subheadline)
                    }
                    if let p = up.downloadPct { ProgressView(value: p) { Text("Downloading to the phone…").font(.caption) }.tint(.ppAccent) }
                    if let p = up.uploadPct { ProgressView(value: p) { Text("Sending to the head…").font(.caption) }.tint(.ppAccent) }
                    HStack(spacing: 8) {
                        TapButton(action: { await up.download() }) { Label("1. Download", systemImage: "arrow.down.circle") }
                            .disabled(up.latest == nil || up.latest == up.cached)
                        TapButton(prominent: true, action: { await up.install(store.api, force: force) }) { Label("2. Install", systemImage: "arrow.up.circle") }
                            .disabled(up.cached == nil || up.headBusy || !store.online)
                    }
                    TapButton(action: { await up.headOnline(store.api, force: force) }) { Label("Head has internet: let it download", systemImage: "wifi") }
                        .disabled(up.headBusy || !store.online)
                    Toggle("Reinstall even if it's the same version", isOn: $force).font(.subheadline).tint(.ppAccent)
                    if !up.message.isEmpty { Text(up.message).font(.subheadline).foregroundColor(.ppDim) }
                    Text("The phone downloads with its own internet (mobile data works while you're on the ProtoPanda hotspot), keeps the file, and installs it on the head without the head needing internet. One file updates the Pi and the ESP.")
                        .font(.caption).foregroundColor(.ppDim)
                }
                Card(title: "This app") {
                    row("Version", "\(up.appVersion) (build \(up.thisBuild))")
                    if up.appUpdate, let a = up.appBuild {
                        Label("Build \(a.build) is out", systemImage: "sparkles").foregroundColor(.ppAccent)
                        HStack(spacing: 8) {
                            TapButton(prominent: true, action: { open("sidestore://install?url=\(a.ipa.absoluteString)") }) { Text("SideStore") }
                            TapButton(action: { open("altstore://install?url=\(a.ipa.absoluteString)") }) { Text("AltStore") }
                        }
                        TapButton(action: { open(a.ipa.absoluteString) }) { Text("Download the .ipa (Sideloadly)") }
                    } else if up.appBuild != nil {
                        Label("Up to date", systemImage: "checkmark.seal.fill").foregroundColor(.ppAccent).font(.subheadline)
                    }
                    Text("Add the ProtoPanda source to SideStore or AltStore once, and it updates this app by itself whenever there's a new build:")
                        .font(.caption).foregroundColor(.ppDim)
                    HStack(spacing: 8) {
                        TapButton(action: { open("sidestore://source?url=\(Self.sourceURL)") }) { Text("Add to SideStore") }
                        TapButton(action: { open("altstore://source?url=\(Self.sourceURL)") }) { Text("Add to AltStore") }
                    }
                    Button("Copy source link") { UIPasteboard.general.string = Self.sourceURL; store.show("Copied") }.font(.caption)
                }
            }
            .padding(.horizontal, 14).padding(.bottom, 20)
        }
        .onAppear {
            Task { await up.refreshHead(store.api); await up.checkGitHub() }
            poll = Task {
                while !Task.isCancelled {
                    try? await Task.sleep(nanoseconds: 3_000_000_000)
                    await up.refreshHead(store.api)
                }
            }
        }
        .onDisappear { poll?.cancel() }
    }

    private func row(_ a: String, _ b: String) -> some View {
        HStack { Text(a).foregroundColor(.ppDim); Spacer(); Text(b).font(.subheadline.monospacedDigit()) }.font(.subheadline)
    }

    private func open(_ s: String) {
        guard let u = URL(string: s) else { return }
        UIApplication.shared.open(u) { ok in if !ok { Task { @MainActor in store.show("That app isn't installed") } } }
    }
}
