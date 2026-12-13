import CoreImage
import Network
import ReplayKit

/// "ProtoPanda Screen": mirrors the phone's screen onto the visor. Each screen frame is shrunk to 64x32
/// on the phone and sent over UDP 5006 (same format as the app's live feeds). The extension can't read the
/// app's settings, so it sends to both places the head can be: proto.local (home Wi-Fi) and 10.42.0.1 (hotspot).
final class SampleHandler: RPBroadcastSampleHandler {
    private let queue = DispatchQueue(label: "protopanda.broadcast")
    private var connections: [NWConnection] = []
    private var last = Date.distantPast
    private var frameID: UInt16 = 0

    override func broadcastStarted(withSetupInfo setupInfo: [String: NSObject]?) {
        for host in ["proto.local", "10.42.0.1"] {
            let params = NWParameters.udp
            params.serviceClass = .interactiveVideo
            let c = NWConnection(host: NWEndpoint.Host(host), port: 5006, using: params)
            c.start(queue: queue)
            connections.append(c)
        }
    }

    override func broadcastFinished() {
        connections.forEach { $0.cancel() }
        connections = []
    }

    override func processSampleBuffer(_ sampleBuffer: CMSampleBuffer, with sampleBufferType: RPSampleBufferType) {
        guard sampleBufferType == .video else { return }
        let now = Date()
        guard now.timeIntervalSince(last) > 1.0 / 15, let pixels = CMSampleBufferGetImageBuffer(sampleBuffer) else { return }
        last = now
        var orientation = CGImagePropertyOrientation.up
        if let n = CMGetAttachment(sampleBuffer, key: RPVideoSampleOrientationKey as CFString, attachmentModeOut: nil) as? NSNumber,
           let o = CGImagePropertyOrientation(rawValue: n.uint32Value) {
            orientation = o
        }
        let image = CIImage(cvPixelBuffer: pixels).oriented(orientation)
        // landscape (videos, games) fits the 2:1 panels; portrait shows the middle band of the screen
        let landscape = image.extent.width > image.extent.height
        let rgb = autoreleasepool { FrameKit.render(image, fit: landscape ? .fit : .fill, enhance: true) }
        send(rgb)
    }

    private func send(_ rgb: [UInt8]) {
        frameID &+= 1
        let chunks = 4, size = FrameKit.byteCount / chunks
        for i in 0..<chunks {
            var packet = Data([0x50, 0x50, 0x4C, 0x31, UInt8(frameID >> 8), UInt8(frameID & 0xFF), UInt8(i), UInt8(chunks)])
            packet.append(contentsOf: rgb[(i * size)..<((i + 1) * size)])
            for c in connections { c.send(content: packet, completion: .idempotent) }
        }
    }
}
