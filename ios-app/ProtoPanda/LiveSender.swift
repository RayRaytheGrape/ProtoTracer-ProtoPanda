import Foundation
import Network

/// Sends 64x32 frames the phone made (camera, drawing, text, visualizer, converted clips) straight
/// to the panels. Uses UDP port 5006 in 4 chunks (fast, no lag build-up); if the Pi doesn't count
/// any UDP frames arriving (older Pi, Wi-Fi that blocks it) it switches to HTTP by itself.
final class LiveSender: ObservableObject {
    enum Transport: String { case udp = "Wi-Fi (UDP)", http = "HTTP" }

    @Published private(set) var transport: Transport = .udp
    @Published private(set) var fps: Double = 0
    @Published private(set) var sending = false

    private let api: HeadAPI
    private let queue = DispatchQueue(label: "protopanda.live")
    private var connection: NWConnection?
    private var frameID: UInt16 = 0
    private var httpBusy = false
    private var pendingHTTP: [UInt8]?
    private var sentSinceCheck = 0
    private var lastUDPCount = -1
    private var checkTimer: Timer?
    private var sentTimes: [Date] = []
    private var lastSend = Date.distantPast
    var maxFPS: Double = 24

    init(api: HeadAPI) {
        self.api = api
    }

    deinit {
        connection?.cancel()
        checkTimer?.invalidate()
    }

    func begin() {
        guard !sending else { return }
        sending = true
        openUDP()
        checkTimer?.invalidate()
        checkTimer = Timer.scheduledTimer(withTimeInterval: 2.0, repeats: true) { [weak self] _ in self?.check() }
    }

    func end() {
        sending = false
        checkTimer?.invalidate()
        checkTimer = nil
        queue.async { [weak self] in
            self?.connection?.cancel()
            self?.connection = nil
        }
        DispatchQueue.main.async { self.fps = 0 }
    }

    /// Send one frame (6144 bytes). Frames faster than maxFPS are dropped, never queued.
    func send(_ rgb: [UInt8]) {
        guard sending, rgb.count == FrameKit.byteCount else { return }
        queue.async { [weak self] in
            guard let self = self else { return }
            let now = Date()
            if now.timeIntervalSince(self.lastSend) < 1.0 / self.maxFPS { return }
            self.lastSend = now
            self.sentTimes.append(now)
            self.sentTimes.removeAll { now.timeIntervalSince($0) > 1 }
            let rate = Double(self.sentTimes.count)
            DispatchQueue.main.async { self.fps = rate }
            self.sentSinceCheck += 1
            if self.transport == .udp { self.sendUDP(rgb) } else { self.sendHTTP(rgb) }
        }
    }

    // MARK: UDP
    private func openUDP() {
        queue.async { [weak self] in
            guard let self = self else { return }
            self.connection?.cancel()
            guard let host = self.api.base.host, let port = NWEndpoint.Port(rawValue: 5006) else { return }
            let params = NWParameters.udp
            params.serviceClass = .interactiveVideo
            let c = NWConnection(host: NWEndpoint.Host(host), port: port, using: params)
            c.start(queue: self.queue)
            self.connection = c
        }
    }

    private func sendUDP(_ rgb: [UInt8]) {
        guard let c = connection else { return }
        frameID &+= 1
        let chunks = 4, size = FrameKit.byteCount / chunks
        for i in 0..<chunks {
            var packet = Data([0x50, 0x50, 0x4C, 0x31, UInt8(frameID >> 8), UInt8(frameID & 0xFF), UInt8(i), UInt8(chunks)])
            packet.append(contentsOf: rgb[(i * size)..<((i + 1) * size)])
            c.send(content: packet, completion: .idempotent)
        }
    }

    // MARK: HTTP fallback: one request in flight, only the newest frame waits
    private func sendHTTP(_ rgb: [UInt8]) {
        if httpBusy { pendingHTTP = rgb; return }
        httpBusy = true
        Task { [weak self] in
            guard let self = self else { return }
            _ = await self.api.postData("/api/live", Data(rgb), timeout: 3)
            self.queue.async {
                self.httpBusy = false
                if let next = self.pendingHTTP {
                    self.pendingHTTP = nil
                    self.sendHTTP(next)
                }
            }
        }
    }

    // MARK: is anything arriving?
    private func check() {
        Task { [weak self] in
            guard let self = self else { return }
            let r = await self.api.get("/api/live", timeout: 2)
            self.queue.async {
                guard r.ok else {
                    // an older Pi without /api/live: only UDP to localhost exists there, so use HTTP... which it
                    // also lacks; stay on UDP and let the page show nothing rather than spamming errors
                    return
                }
                let udp = r.json["udp"] as? Int ?? 0
                if self.transport == .udp && self.lastUDPCount >= 0 && self.sentSinceCheck >= 8 && udp == self.lastUDPCount {
                    DispatchQueue.main.async { self.transport = .http }
                }
                self.lastUDPCount = udp
                self.sentSinceCheck = 0
            }
        }
    }
}
