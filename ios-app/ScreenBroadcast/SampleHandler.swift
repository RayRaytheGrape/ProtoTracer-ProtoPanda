import CoreMedia
import Foundation
import ImageIO
import Network
import ReplayKit

/// "ProtoPanda Screen": mirrors the phone's screen onto the visor. Each frame is shrunk to 64x32 on the phone
/// (ScreenShrinker) and sent over UDP 5006, or over HTTP when UDP doesn't get through.
/// Where the head is comes from the app (ScreenLink.swift), asked over the phone's own loopback address, because
/// a sideloaded extension can't share settings with its app. Without an answer the usual addresses are tried.
final class SampleHandler: RPBroadcastSampleHandler {
    private let queue = DispatchQueue(label: "protopanda.broadcast")
    private var app: NWConnection?
    private var udp: NWConnection?
    private var base: URL?
    private var searching = false
    private var useHTTP = false
    private var httpBusy = false
    private var newest: [UInt8]?
    private var lastSent = Date.distantPast
    private var started = Date()
    private var frameID: UInt16 = 0
    private var sent = 0
    private var sentAtCheck = 0
    private var arrivedAtCheck = -1
    private var timer: DispatchSourceTimer?
    private var stopped = false
    private lazy var session: URLSession = {
        let c = URLSessionConfiguration.ephemeral
        c.timeoutIntervalForRequest = 3
        c.urlCache = nil
        return URLSession(configuration: c)
    }()

    // only touched from ReplayKit's own thread
    private var lastShrunk = Date.distantPast

    override func broadcastStarted(withSetupInfo setupInfo: [String: NSObject]?) {
        queue.async {
            self.started = Date()
            self.askApp()
            let t = DispatchSource.makeTimerSource(queue: self.queue)
            t.schedule(deadline: .now() + 0.5, repeating: 0.5)
            t.setEventHandler { [weak self] in self?.tick() }
            t.resume()
            self.timer = t
        }
    }

    override func broadcastFinished() {
        queue.async {
            self.stopped = true
            self.timer?.cancel()
            self.timer = nil
            self.udp?.cancel()
            self.app?.cancel()
        }
    }

    override func processSampleBuffer(_ sampleBuffer: CMSampleBuffer, with sampleBufferType: RPSampleBufferType) {
        guard sampleBufferType == .video else { return }
        let now = Date()
        guard now.timeIntervalSince(lastShrunk) > 1.0 / 24, let pixels = CMSampleBufferGetImageBuffer(sampleBuffer) else { return }
        lastShrunk = now
        var orientation = CGImagePropertyOrientation.up
        if let n = CMGetAttachment(sampleBuffer, key: RPVideoSampleOrientationKey as CFString, attachmentModeOut: nil) as? NSNumber,
           let o = CGImagePropertyOrientation(rawValue: n.uint32Value) {
            orientation = o
        }
        guard let rgb = ScreenShrinker.shrink(pixels, orientation: orientation) else { return }
        queue.async {
            self.newest = rgb
            self.send(rgb)
        }
    }

    // MARK: finding the head

    /// The app answers with one line of JSON: {"hosts": ["http://192.168.1.20", ...]}
    private func askApp() {
        guard let port = NWEndpoint.Port(rawValue: 47831) else { return }
        let c = NWConnection(host: "127.0.0.1", port: port, using: .tcp)
        app = c
        c.receive(minimumIncompleteLength: 1, maximumLength: 4096) { [weak self] data, _, _, _ in
            guard let self = self else { return }
            var hosts: [String] = []
            if let d = data, let j = (try? JSONSerialization.jsonObject(with: d)) as? [String: Any] {
                hosts = j["hosts"] as? [String] ?? []
            }
            self.search(hosts)
        }
        c.start(queue: queue)
        queue.asyncAfter(deadline: .now() + 1.5) { [weak self] in self?.search([]) }     // no app around
    }

    private func search(_ hosts: [String]) {
        guard !searching, base == nil, !stopped else { return }
        searching = true
        tell("Looking for the head…")
        var all = hosts
        for h in ["http://proto.local", "http://10.42.0.1"] where !all.contains(h) { all.append(h) }
        var left = all.count
        for h in all {
            guard let url = URL(string: h) else { left -= 1; continue }
            session.dataTask(with: url.appendingPathComponent("api/live")) { [weak self] _, response, _ in
                let ok = (response as? HTTPURLResponse)?.statusCode == 200
                guard let self = self else { return }
                self.queue.async {
                    left -= 1
                    if ok && self.base == nil { self.found(url) }
                    if left > 0 || self.base != nil { return }
                    self.searching = false
                    if Date().timeIntervalSince(self.started) > 12 {
                        self.fail("Can't reach the head. Open ProtoPanda, check it's connected, then start the broadcast from Live → Screen. If iPhone asked about your local network, it has to be allowed.")
                    } else {
                        self.queue.asyncAfter(deadline: .now() + 1) { self.search(hosts) }
                    }
                }
            }.resume()
        }
    }

    private func found(_ url: URL) {
        base = url
        searching = false
        guard let host = url.host, let port = NWEndpoint.Port(rawValue: 5006) else { return }
        let params = NWParameters.udp
        params.serviceClass = .interactiveVideo
        let c = NWConnection(host: NWEndpoint.Host(host), port: port, using: params)
        c.start(queue: queue)
        udp = c
        tell("Connected to \(host)")
        if let rgb = newest { send(rgb) }
    }

    private func fail(_ why: String) {
        guard !stopped else { return }
        stopped = true
        tell(why)
        finishBroadcastWithError(NSError(domain: "ProtoPanda", code: 1, userInfo: [NSLocalizedDescriptionKey: why]))
    }

    // MARK: sending

    private var ticks = 0

    private func tick() {
        ticks += 1
        // iOS sends no new frames while nothing on the screen moves, and the head goes back to the face
        // after 2.5 s without any: repeat the last one.
        if let rgb = newest, Date().timeIntervalSince(lastSent) > 0.45 { send(rgb) }
        if ticks % 4 == 0 && base != nil { check() }
    }

    private func send(_ rgb: [UInt8]) {
        guard !stopped, base != nil else { return }
        lastSent = Date()
        sent += 1
        if useHTTP { sendHTTP(rgb) } else { sendUDP(rgb) }
    }

    private func sendUDP(_ rgb: [UInt8]) {
        guard let c = udp else { return }
        frameID &+= 1
        let chunks = 4
        let size = rgb.count / chunks
        for i in 0..<chunks {
            var packet = Data([0x50, 0x50, 0x4C, 0x31, UInt8(frameID >> 8), UInt8(frameID & 0xFF), UInt8(i), UInt8(chunks)])
            packet.append(contentsOf: rgb[(i * size)..<((i + 1) * size)])
            c.send(content: packet, completion: .idempotent)
        }
    }

    private func sendHTTP(_ rgb: [UInt8]) {
        guard !httpBusy, let url = base?.appendingPathComponent("api/live") else { return }
        httpBusy = true
        var r = URLRequest(url: url)
        r.httpMethod = "POST"
        r.setValue("application/octet-stream", forHTTPHeaderField: "Content-Type")
        r.httpBody = Data(rgb)
        session.dataTask(with: r) { [weak self] _, _, _ in
            guard let self = self else { return }
            self.queue.async { self.httpBusy = false }
        }.resume()
    }

    /// Every 2 s: do the frames arrive? If not, change to HTTP.
    private func check() {
        guard let url = base?.appendingPathComponent("api/live") else { return }
        let sentNow = sent
        session.dataTask(with: url) { [weak self] data, _, _ in
            guard let self = self else { return }
            self.queue.async {
                guard let d = data, let j = (try? JSONSerialization.jsonObject(with: d)) as? [String: Any] else {
                    self.tell("Lost the head, still trying…")
                    return
                }
                let arrived = j[self.useHTTP ? "http" : "udp"] as? Int ?? 0
                let fresh = sentNow - self.sentAtCheck
                if !self.useHTTP && self.arrivedAtCheck >= 0 && fresh >= 3 && arrived == self.arrivedAtCheck {
                    self.useHTTP = true
                    self.arrivedAtCheck = -1
                } else {
                    self.arrivedAtCheck = arrived
                }
                self.sentAtCheck = sentNow
                self.tell(self.newest == nil ? "Connected, waiting for the first picture" : "On the visor (\(sentNow) pictures sent)")
            }
        }.resume()
    }

    /// A line for the app's Screen page, if it is open.
    private func tell(_ line: String) {
        guard let c = app else {
            if !stopped { askApp() }            // the app was asleep: say hello again, the next line gets through
            return
        }
        c.send(content: Data((line + "\n").utf8), completion: .contentProcessed { [weak self] error in
            if error != nil, let self = self, self.app === c {
                c.cancel()
                self.app = nil
            }
        })
    }
}
