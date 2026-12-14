import Foundation
import SwiftUI

/// Live state of the head (current face, list of faces, brightness, ...) from the Pi's event stream.
@MainActor
final class HeadStore: ObservableObject {
    let api: HeadAPI
    @Published var faces: [String] = []
    @Published var status: [String: Any] = [:]
    @Published var online = false
    @Published var espConnected = true
    @Published var mediaPlaying = ""
    @Published var library: [String] = []
    @Published var toast: String?
    @Published var imu: [String: Any] = [:]       // heading/pitch/roll + compass state ("cmp") from the head
    @Published var magcal: [String: Any] = [:]    // compass calibration progress / result
    /// The Pi game that is running (from GET /api/pigames and the "pigame" event), nil when none.
    @Published var piGame: [String: Any]?
    private var loop: Task<Void, Never>?
    private var toastTask: Task<Void, Never>?

    init(base: URL) {
        api = HeadAPI(base: base)
    }

    var face: Int { status["face"] as? Int ?? -1 }
    var faceName: String { status["faceName"] as? String ?? "" }
    var favourites: [Int] { status["fav"] as? [Int] ?? [] }
    var brightness: Double { Double(status["bright"] as? Int ?? 128) }
    var mic: Bool { status["mic"] as? Bool ?? false }
    var boop: Bool { status["boop"] as? Bool ?? false }
    var micLevel: Double { status["micLevel"] as? Double ?? 0 }
    var game: String { status["game"] as? String ?? "" }
    var score: Int { status["score"] as? Int ?? 0 }
    var firmware: String { status["fw"] as? String ?? "?" }
    /// "none" (MPU6050), "uncal", "ok" (compass steering the heading), "bad" (field looks wrong: gyro only), nil = no IMU seen
    var compassState: String? { imu["cmp"] as? String }
    var calibrating: Bool { let s = magcal["state"] as? String; return s == "run" || s == "starting" }
    /// How the right panel shows pictures, text, live frames and games: "copy" (same way round) or
    /// "mirror". Older firmware doesn't say, and always mirrors.
    var mediaLayout: String { status["layout"] as? String ?? "mirror" }
    var layoutSupported: Bool { status["layout"] is String }

    func start() {
        guard loop == nil else { return }
        loop = Task { [weak self] in
            while !Task.isCancelled {
                guard let self = self else { return }
                await self.refresh()
                do {
                    for try await (event, data) in self.api.events() {
                        self.handle(event, data)
                    }
                } catch {}
                if Task.isCancelled { return }
                self.online = false
                try? await Task.sleep(nanoseconds: 2_000_000_000)
            }
        }
    }

    func stop() {
        loop?.cancel()
        loop = nil
    }

    func refresh() async {
        let r = await api.get("/api/state", timeout: 4)
        guard r.ok else { online = false; return }
        online = true
        espConnected = r.json["connected"] as? Bool ?? false
        if let s = r.json["status"] as? [String: Any] { status = s }
        if let f = r.json["faces"] as? [String] { faces = f }
        let m = await api.get("/api/media", timeout: 4)
        if m.ok { applyMedia(m.json) }
    }

    private func handle(_ event: String, _ data: Data) {
        let obj = try? JSONSerialization.jsonObject(with: data)
        switch event {
        case "status":
            if let s = obj as? [String: Any] { status = s; online = true; espConnected = true }
        case "faces":
            if let f = obj as? [String] { faces = f }
        case "media":
            if let m = obj as? [String: Any] { applyMedia(m) }
        case "link":
            if let l = obj as? [String: Any] { espConnected = l["connected"] as? Bool ?? false }
        case "imu":
            // ~4 a second: only redraw when something visible changed
            if let d = obj as? [String: Any] {
                let old = imu["hdg"] as? Double ?? -999, new = d["hdg"] as? Double ?? -999
                if (d["cmp"] as? String) != (imu["cmp"] as? String) || abs(new - old) >= 1 { imu = d }
            }
        case "magcal":
            if let d = obj as? [String: Any] { magcal = d }
        case "pigame":
            piGame = obj as? [String: Any]          // null (nothing running) parses to nil
        case "media_error":
            if let e = (obj as? [String: Any])?["error"] as? String { show(e) }
        default:
            break
        }
    }

    private func applyMedia(_ m: [String: Any]) {
        mediaPlaying = m["playing"] as? String ?? ""
        if let lib = m["library"] as? [[String: Any]] { library = lib.compactMap { $0["name"] as? String } }
    }

    func show(_ message: String) {
        toast = message
        toastTask?.cancel()
        toastTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: 2_600_000_000)
            if !Task.isCancelled { self?.toast = nil }
        }
    }

    // MARK: actions (optimistic: the screen changes at once, the Pi confirms through the event stream)
    func setFace(_ i: Int) async {
        status["face"] = i
        if faces.indices.contains(i) { status["faceName"] = faces[i] }
        report(await cmd(["cmd": "face", "i": i]))
    }

    /// A head command over Wi-Fi (through the Pi); if the Pi can't be reached, straight over Bluetooth.
    func cmd(_ body: [String: Any], key: String? = nil) async -> HeadAPI.Reply {
        let r = await api.cmd(body, key: key)
        if r.status == 0 && HeadBLE.shared.send(body) {
            return HeadAPI.Reply(ok: true, status: 200, json: ["via": "bluetooth"])
        }
        return r
    }

    /// "copy" or "mirror" for the right panel (media, text, live, games). The face stays mirrored.
    func setLayout(_ mode: String) async {
        guard mode == "copy" || mode == "mirror" else { return }
        let old = status["layout"]
        status["layout"] = mode
        let r = await cmd(["cmd": "layout", "media": mode])
        if !r.ok && !r.busy { status["layout"] = old }
        report(r)
    }

    /// On/off switches (mic, boop): the switch moves at once, the head confirms.
    func setSwitch(_ key: String, _ on: Bool) async {
        status[key] = on
        report(await cmd(["cmd": key, "on": on]))
    }

    func randomFace() async {
        guard !faces.isEmpty else { return }
        var i = Int.random(in: 0..<faces.count)
        if faces.count > 1 && i == face { i = (i + 1) % faces.count }
        await setFace(i)
    }

    func setFavourite(slot: Int, face: Int) async {
        let r = await cmd(["cmd": "fav", "slot": slot, "i": face])
        report(r)
        if r.ok { show("Favourite saved") }
    }

    /// Compass buttons: magcal_start / magcal_finish / magcal_cancel / magcal_clear / north
    func compass(_ action: String) async {
        if action == "magcal_start" { magcal = ["state": "starting"] }
        let r = await api.post("/api/sdr", ["action": action])
        report(r)
        if r.ok, let c = r.json["compass"] as? [String: Any], let cal = c["cal"] as? [String: Any] { magcal = cal }
        if r.ok && action == "north" { show("North set") }
    }

    func send(_ body: [String: Any], key: String? = nil) async {
        report(await cmd(body, key: key))
    }

    func report(_ r: HeadAPI.Reply) {
        if !r.ok && !r.busy { show(r.error ?? "Failed (\(r.status))") }
    }
}
