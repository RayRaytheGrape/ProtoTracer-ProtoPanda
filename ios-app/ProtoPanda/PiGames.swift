import Foundation
import GameController
import Network
import SwiftUI

// Games that run on the head's Raspberry Pi (emulators and game packs), shown on the visor.
// GET /api/pigames lists systems and games; POST /api/pigames starts/stops/pauses them;
// POST /api/pigames/upload adds a file; buttons go over UDP port 5007 ("PPG1" + 16 button bits).

/// The game pad buttons, one bit each, the same on the phone, a Bluetooth controller and the Pi.
enum PadBit {
    static let up: UInt16 = 1 << 0
    static let down: UInt16 = 1 << 1
    static let left: UInt16 = 1 << 2
    static let right: UInt16 = 1 << 3
    static let a: UInt16 = 1 << 4
    static let b: UInt16 = 1 << 5
    static let x: UInt16 = 1 << 6
    static let y: UInt16 = 1 << 7
    static let l: UInt16 = 1 << 8
    static let r: UInt16 = 1 << 9
    static let start: UInt16 = 1 << 10
    static let select: UInt16 = 1 << 11

    /// Names in bit order, for the HTTP fallback ({"keys": ["up", "a"]}).
    static let names = ["up", "down", "left", "right", "a", "b", "x", "y", "l", "r", "start", "select"]

    static func keys(_ mask: UInt16) -> [String] {
        names.indices.filter { (mask & (UInt16(1) << UInt16($0))) != 0 }.map { names[$0] }
    }
}

private func number(_ v: Any?) -> Double {
    if let n = v as? NSNumber { return n.doubleValue }
    if let s = v as? String { return Double(s) ?? 0 }
    return 0
}

struct PiSystem: Identifiable {
    let id: String
    let name: String
    let exts: [String]
    let ready: Bool
    let core: String
    let note: String

    init?(json d: [String: Any]) {
        guard let id = d["id"] as? String else { return nil }
        self.id = id
        name = d["name"] as? String ?? id
        exts = d["exts"] as? [String] ?? []
        ready = d["ready"] as? Bool ?? false
        core = d["core"] as? String ?? ""
        note = d["note"] as? String ?? ""
    }
}

struct PiGame: Identifiable {
    let id: String
    let name: String
    let kind: String          // "rom" or "pack"
    let system: String
    let size: Int
    let builtin: Bool

    init?(json d: [String: Any]) {
        guard let id = d["id"] as? String else { return nil }
        self.id = id
        name = d["name"] as? String ?? id
        kind = d["kind"] as? String ?? "rom"
        system = d["system"] as? String ?? ""
        size = Int(number(d["size"]))
        builtin = d["builtin"] as? Bool ?? false
    }
}

struct PiRunning {
    let id: String
    let name: String
    let system: String
    let fps: Double
    let paused: Bool
    let error: String

    init?(json: [String: Any]?) {
        guard let d = json else { return nil }
        id = d["id"] as? String ?? ""
        name = d["name"] as? String ?? (d["id"] as? String ?? "Game")
        system = d["system"] as? String ?? ""
        fps = number(d["fps"])
        paused = d["paused"] as? Bool ?? false
        error = d["error"] as? String ?? ""
    }
}

// MARK: - The library

@MainActor
final class PiGamesModel: ObservableObject {
    enum Phase: Equatable { case loading, ready, notUpdated, offline }

    @Published var phase: Phase = .loading
    @Published var systems: [PiSystem] = []
    @Published var games: [PiGame] = []
    @Published var view = "fit"
    @Published var views: [String] = ["fit", "fill", "zoom"]
    @Published var map = false

    static let viewNames = ["near": "Follow", "close": "Follow close", "fit": "Whole screen", "fill": "Fill", "zoom": "Middle"]
    /// The ways this Pi can show a game, best first (an older Pi can't follow the character).
    var viewChoices: [String] { ["near", "close", "fit", "fill", "zoom"].filter { views.contains($0) } }
    var canFollow: Bool { views.contains("near") }
    @Published var coresHint = ""
    @Published var uploading: String?
    private(set) var pad: PiPadSender?
    private weak var store: HeadStore?

    static let maxUpload = 64 * 1024 * 1024

    /// Hooks the model to the head (once) and routes Bluetooth controllers to the game.
    func attach(_ store: HeadStore) {
        guard self.store == nil else { return }
        self.store = store
        let sender = PiPadSender(api: store.api)
        pad = sender
        takeControllers()
        GameControllers.shared.start()
    }

    /// Bluetooth controllers drive the Pi game (again), after the head's own games borrowed them.
    func takeControllers() {
        GameControllers.shared.onMask = { [weak pad] mask in pad?.set(mask, from: .controller) }
    }

    func systemName(_ id: String) -> String {
        systems.first(where: { $0.id == id })?.name ?? id.uppercased()
    }

    func load() async {
        guard let store = store else { return }
        let r = await store.api.get("/api/pigames", timeout: 6)
        if r.status == 404 { phase = .notUpdated; return }
        guard r.ok else {
            if phase != .ready { phase = .offline }
            return
        }
        systems = (r.json["systems"] as? [[String: Any]] ?? []).compactMap { PiSystem(json: $0) }
        games = (r.json["games"] as? [[String: Any]] ?? []).compactMap { PiGame(json: $0) }
        view = r.json["view"] as? String ?? "fit"
        views = r.json["views"] as? [String] ?? ["fit", "fill", "zoom"]
        map = r.json["map"] as? Bool ?? false
        coresHint = r.json["cores_hint"] as? String ?? ""
        store.piGame = r.json["running"] as? [String: Any]
        phase = .ready
    }

    /// POST /api/pigames. Shows what went wrong and returns false if it didn't work.
    @discardableResult
    private func action(_ body: [String: Any]) async -> Bool {
        guard let store = store else { return false }
        let r = await store.api.post("/api/pigames", body, timeout: 15)
        if r.ok && (r.json["ok"] as? Bool) != false {
            if let run = r.json["running"] as? [String: Any] { store.piGame = run }
            return true
        }
        if r.status == 404 { phase = .notUpdated; return false }
        if !r.busy { store.show(r.error ?? "Didn't work (\(r.status))") }
        return false
    }

    func start(_ game: PiGame) async -> Bool {
        guard await action(["action": "start", "id": game.id]) else { return false }
        if (store?.piGame?["id"] as? String) != game.id {
            store?.piGame = ["id": game.id, "name": game.name, "system": game.system, "paused": false]
        }
        return true
    }

    @discardableResult
    func stop() async -> Bool {
        guard await action(["action": "stop"]) else { return false }
        store?.piGame = nil
        return true
    }

    func pause() async {
        let wasPaused = (store?.piGame?["paused"] as? Bool) ?? false
        guard await action(["action": "pause"]) else { return }
        // flip it at once unless the reply already said
        if var g = store?.piGame, ((g["paused"] as? Bool) ?? false) == wasPaused {
            g["paused"] = !wasPaused
            store?.piGame = g
        }
    }

    func reset() async {
        if await action(["action": "reset"]) { store?.show("Restarted") }
    }

    func delete(_ game: PiGame) async {
        guard !game.builtin else { return }
        games.removeAll { $0.id == game.id }
        await action(["action": "delete", "id": game.id])
        await load()
    }

    func setView(_ v: String) async {
        let old = view
        view = v
        if !(await action(["action": "view", "view": v])) { view = old }
    }

    /// The next useful view, for the button on the game pad.
    func nextView() async {
        let order = ["near", "close", "fit"]
        let at = order.firstIndex(of: view) ?? 2
        let next = order[(at + 1) % order.count]
        await setView(next)
        store?.show(Self.viewNames[view] ?? view)
    }

    func setMap(_ on: Bool) async {
        map = on
        if !(await action(["action": "map", "on": on])) { map = !on }
    }

    /// Sends a file picked in Files (a ROM or a game pack .zip) to the Pi.
    func upload(_ url: URL) async {
        guard let store = store else { return }
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        let name = url.lastPathComponent
        let size = (try? url.resourceValues(forKeys: [.fileSizeKey]))?.fileSize ?? 0
        if size > Self.maxUpload {
            store.show("That file is bigger than 64 MB")
            return
        }
        uploading = name
        defer { uploading = nil }
        let data: Data? = await Task.detached(priority: .userInitiated) {
            try? Data(contentsOf: url, options: .mappedIfSafe)
        }.value
        guard let body = data, !body.isEmpty else {
            store.show("Couldn't read that file")
            return
        }
        guard body.count <= Self.maxUpload else {
            store.show("That file is bigger than 64 MB")
            return
        }
        let r = await store.api.postData("/api/pigames/upload?name=" + Self.queryEscape(name), body, timeout: 600)
        try? FileManager.default.removeItem(at: url)          // the picker's copy
        if r.ok && (r.json["ok"] as? Bool) != false {
            Haptics.success()
            store.show("Added \(r.json["name"] as? String ?? name)")
            await load()
        } else if r.status == 404 {
            phase = .notUpdated
        } else {
            store.show(r.error ?? "Couldn't send it (\(r.status))")
        }
    }

    /// Plain ASCII percent-encoding: safe for any file name (spaces, &, +, accents...).
    nonisolated static func queryEscape(_ s: String) -> String {
        let allowed = CharacterSet(charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
        return s.addingPercentEncoding(withAllowedCharacters: allowed) ?? "game"
    }
}

// MARK: - Buttons to the Pi

/// Sends the held buttons to the Pi: a 6-byte UDP packet to port 5007 on every change, and again every
/// 0.5 s while anything is held (the Pi lets go after 3 s of silence). If UDP can't be used it falls back to
/// POST /api/pigames/input {"keys": [...]}. The touch pad and Bluetooth controllers each set their own
/// buttons; the Pi gets both combined. Everything runs on one serial queue.
final class PiPadSender {
    enum Source: Hashable { case touch, controller }

    private let api: HeadAPI
    private let queue = DispatchQueue(label: "protopanda.pigame.input")
    private var connection: NWConnection?
    private var useHTTP = false
    private var masks: [Source: UInt16] = [:]
    private var sent: UInt16 = 0
    private var users = 0
    private var timer: DispatchSourceTimer?
    private var httpBusy = false
    private var httpPending: UInt16?

    init(api: HeadAPI) {
        self.api = api
    }

    deinit {
        timer?.cancel()
        connection?.cancel()
    }

    /// Screens that can drive a game call begin() when they appear and end() when they go.
    func begin() {
        queue.async {
            self.users += 1
            if self.users == 1 { self.open() }
        }
    }

    func end() {
        queue.async {
            guard self.users > 0 else { return }
            self.users -= 1
            if self.users == 0 { self.close() }
        }
    }

    func set(_ mask: UInt16, from source: Source) {
        queue.async {
            self.masks[source] = mask
            self.push()
        }
    }

    // MARK: on the queue

    private func push() {
        guard users > 0 else { return }
        let total = masks.values.reduce(UInt16(0)) { $0 | $1 }
        if total != sent {
            sent = total
            transmit(total)
        }
        if sent != 0 && timer == nil {
            let t = DispatchSource.makeTimerSource(queue: queue)
            t.schedule(deadline: .now() + 0.5, repeating: 0.5)
            t.setEventHandler { [weak self] in
                guard let self = self else { return }
                if self.sent == 0 {
                    self.timer?.cancel()
                    self.timer = nil
                } else {
                    self.transmit(self.sent)
                }
            }
            t.resume()
            timer = t
        } else if sent == 0, let t = timer {
            t.cancel()
            timer = nil
        }
    }

    private func open() {
        connection?.cancel()
        connection = nil
        useHTTP = false
        guard let host = api.base.host, let port = NWEndpoint.Port(rawValue: 5007) else {
            useHTTP = true
            return
        }
        let params = NWParameters.udp
        params.serviceClass = .interactiveVoice
        let c = NWConnection(host: NWEndpoint.Host(host), port: port, using: params)
        c.stateUpdateHandler = { [weak self] state in
            switch state {
            case .failed(_), .waiting(_):
                self?.useHTTP = true
            default:
                break
            }
        }
        c.start(queue: queue)
        connection = c
    }

    private func close() {
        masks.removeAll()
        if sent != 0 {
            sent = 0
            transmit(0)                 // let go of everything
        }
        timer?.cancel()
        timer = nil
        if let c = connection {
            connection = nil
            queue.asyncAfter(deadline: .now() + 0.3) { c.cancel() }
        }
    }

    private func transmit(_ bits: UInt16) {
        if !useHTTP, let c = connection {
            var packet = Data([0x50, 0x50, 0x47, 0x31])          // "PPG1"
            packet.append(UInt8(bits & 0xFF))
            packet.append(UInt8(bits >> 8))
            c.send(content: packet, completion: .contentProcessed { [weak self] error in
                if error != nil { self?.useHTTP = true }
            })
            return
        }
        sendHTTP(bits)
    }

    /// One request in flight; only the newest state waits.
    private func sendHTTP(_ bits: UInt16) {
        if httpBusy {
            httpPending = bits
            return
        }
        httpBusy = true
        let api = self.api
        let keys = PadBit.keys(bits)
        Task { [weak self] in
            _ = await api.post("/api/pigames/input", ["keys": keys], key: "pigame-input-" + UUID().uuidString, timeout: 3)
            self?.queue.async {
                guard let self = self else { return }
                self.httpBusy = false
                if let next = self.httpPending {
                    self.httpPending = nil
                    self.sendHTTP(next)
                }
            }
        }
    }
}

// MARK: - Bluetooth game controllers (Xbox, PlayStation, MFi)

/// Any controller paired to the phone in Settings → Bluetooth drives the Pi games, mapped to the same
/// buttons as the touch pad: d-pad or left stick, A B X Y by their labels, shoulders and triggers as L/R,
/// Menu as Start and Options/Share as Select.
@MainActor
final class GameControllers: ObservableObject {
    static let shared = GameControllers()

    @Published private(set) var names: [String] = []
    var onMask: ((UInt16) -> Void)?
    private var started = false
    private var observers: [NSObjectProtocol] = []

    func start() {
        guard !started else { return }
        started = true
        let center = NotificationCenter.default
        for name in [Notification.Name.GCControllerDidConnect, Notification.Name.GCControllerDidDisconnect] {
            observers.append(center.addObserver(forName: name, object: nil, queue: .main) { [weak self] _ in
                Task { @MainActor in self?.refresh() }
            })
        }
        refresh()
    }

    private func refresh() {
        let list = GCController.controllers()
        names = list.filter { $0.extendedGamepad != nil }.map { $0.vendorName ?? "Game controller" }
        for c in list {
            c.extendedGamepad?.valueChangedHandler = { [weak self] _, _ in
                Task { @MainActor in self?.readAll() }
            }
        }
        readAll()
    }

    /// All controllers' buttons combined.
    private func readAll() {
        var m: UInt16 = 0
        for c in GCController.controllers() {
            guard let p = c.extendedGamepad else { continue }
            let lx = p.leftThumbstick.xAxis.value, ly = p.leftThumbstick.yAxis.value
            if p.dpad.up.isPressed || ly > 0.5 { m |= PadBit.up }
            if p.dpad.down.isPressed || ly < -0.5 { m |= PadBit.down }
            if p.dpad.left.isPressed || lx < -0.5 { m |= PadBit.left }
            if p.dpad.right.isPressed || lx > 0.5 { m |= PadBit.right }
            if p.buttonA.isPressed { m |= PadBit.a }
            if p.buttonB.isPressed { m |= PadBit.b }
            if p.buttonX.isPressed { m |= PadBit.x }
            if p.buttonY.isPressed { m |= PadBit.y }
            if p.leftShoulder.isPressed || p.leftTrigger.isPressed { m |= PadBit.l }
            if p.rightShoulder.isPressed || p.rightTrigger.isPressed { m |= PadBit.r }
            if p.buttonMenu.isPressed { m |= PadBit.start }
            if p.buttonOptions?.isPressed == true { m |= PadBit.select }
        }
        onMask?(m)
    }
}
