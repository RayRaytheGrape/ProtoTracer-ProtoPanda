import ARKit
import SwiftUI

/// ProtoPuppet: a separate test app. Prop the phone up facing you (it needs the TrueDepth camera, iPhone X
/// or newer) and your real expressions drive a visor face: blinking, eyebrows, mouth open, smile, looking around.
/// The face is drawn on the phone and sent to the panels like the main app's live feeds.
@main
struct PuppetApp: App {
    var body: some Scene {
        WindowGroup { PuppetView().preferredColorScheme(.dark) }
    }
}

extension Color {
    static let ppBackground = Color(red: 0.043, green: 0.059, blue: 0.090)
    static let ppCard = Color(red: 0.082, green: 0.106, blue: 0.153)
    static let ppAccent = Color(red: 0.227, green: 0.839, blue: 0.769)
    static let ppDim = Color(red: 0.545, green: 0.592, blue: 0.678)
}

struct PuppetView: View {
    @StateObject private var head = HeadFinder()
    @StateObject private var puppet = FacePuppet()
    @State private var live = false
    @State private var sender: LiveSender?
    @State private var color = Color(red: 0.23, green: 0.84, blue: 0.77)

    var body: some View {
        ZStack {
            Color.ppBackground.ignoresSafeArea()
            ScrollView {
                VStack(spacing: 14) {
                    Text("ProtoPuppet").font(.largeTitle.bold()).frame(maxWidth: .infinity, alignment: .leading)
                    PanelPreview(rgb: puppet.frame)
                    if !ARFaceTrackingConfiguration.isSupported {
                        Text("This phone has no TrueDepth (Face ID) camera, so face tracking can't run.").foregroundColor(.orange)
                    } else if !puppet.tracking {
                        Text("Look at the phone so it can see your face.").foregroundColor(.ppDim)
                    }
                    VStack(alignment: .leading, spacing: 10) {
                        Text(status).font(.subheadline).foregroundColor(.ppDim)
                        Toggle("Send to the visor", isOn: $live).tint(.ppAccent).disabled(sender == nil)
                        ColorPicker("Face colour", selection: $color, supportsOpacity: false)
                        Toggle("Mirror (left eye follows your left eye)", isOn: $puppet.mirror).tint(.ppAccent)
                        Text("Test app: prop the phone up facing you. Blink, raise or frown your eyebrows, open your mouth, smile, look around.")
                            .font(.caption).foregroundColor(.ppDim)
                    }
                    .padding(14).background(Color.ppCard).clipShape(RoundedRectangle(cornerRadius: 16))
                }
                .padding(16)
            }
        }
        .onAppear {
            head.search()
            puppet.start()
            puppet.color = UIColor(color)
            puppet.onFrame = { rgb in if live { sender?.send(rgb) } }
        }
        .onDisappear { puppet.stop() }
        .onChange(of: head.state) { s in
            if case .found(let url) = s { sender = LiveSender(api: HeadAPI(base: url)) }
        }
        .onChange(of: live) { on in if on { sender?.begin() } else { sender?.end() } }
        .onChange(of: color) { c in puppet.color = UIColor(c) }
    }

    private var status: String {
        switch head.state {
        case .searching: return "Looking for the head…"
        case .notFound: return "Can't find the head (proto.local or 10.42.0.1). Join its Wi-Fi and reopen."
        case .found(let u): return "Head found at \(u.host ?? "")"
        }
    }
}

/// Tracks the face with ARKit and draws a visor face from the blend shapes.
final class FacePuppet: NSObject, ObservableObject, ARSessionDelegate {
    @Published private(set) var frame = FrameKit.blank()
    @Published private(set) var tracking = false
    @Published var mirror = true
    var color = UIColor(red: 0.23, green: 0.84, blue: 0.77, alpha: 1)
    var onFrame: (([UInt8]) -> Void)?
    private let session = ARSession()
    private var last = Date.distantPast

    func start() {
        guard ARFaceTrackingConfiguration.isSupported else { return }
        session.delegate = self
        let cfg = ARFaceTrackingConfiguration()
        cfg.maximumNumberOfTrackedFaces = 1
        session.run(cfg, options: [.resetTracking, .removeExistingAnchors])
    }

    func stop() { session.pause() }

    func session(_ session: ARSession, didUpdate anchors: [ARAnchor]) {
        guard let face = anchors.compactMap({ $0 as? ARFaceAnchor }).first else { return }
        let now = Date()
        guard now.timeIntervalSince(last) > 1.0 / 24 else { return }
        last = now
        let b = face.blendShapes
        func v(_ k: ARFaceAnchor.BlendShapeLocation) -> Float { b[k]?.floatValue ?? 0 }
        var s = Shapes()
        // ARKit's "left" is the user's left; on the visor the viewer sees it on the right unless mirrored
        let l = (blink: v(.eyeBlinkLeft), lookIn: v(.eyeLookInLeft), lookOut: v(.eyeLookOutLeft))
        let r = (blink: v(.eyeBlinkRight), lookIn: v(.eyeLookInRight), lookOut: v(.eyeLookOutRight))
        s.blinkL = mirror ? l.blink : r.blink
        s.blinkR = mirror ? r.blink : l.blink
        s.look = ((r.lookOut - r.lookIn) - (l.lookOut - l.lookIn)) / 2 * (mirror ? -1 : 1)
        s.lookUp = (v(.eyeLookUpLeft) + v(.eyeLookUpRight)) / 2 - (v(.eyeLookDownLeft) + v(.eyeLookDownRight)) / 2
        s.browUp = v(.browInnerUp)
        s.browDown = (v(.browDownLeft) + v(.browDownRight)) / 2
        s.jaw = v(.jawOpen)
        s.smile = (v(.mouthSmileLeft) + v(.mouthSmileRight)) / 2
        s.frown = (v(.mouthFrownLeft) + v(.mouthFrownRight)) / 2
        let rgb = draw(s)
        onFrame?(rgb)
        DispatchQueue.main.async {
            self.frame = rgb
            if !self.tracking { self.tracking = true }
        }
    }

    func session(_ session: ARSession, didRemove anchors: [ARAnchor]) {
        DispatchQueue.main.async { self.tracking = false }
    }

    struct Shapes {
        var blinkL: Float = 0, blinkR: Float = 0, look: Float = 0, lookUp: Float = 0
        var browUp: Float = 0, browDown: Float = 0, jaw: Float = 0, smile: Float = 0, frown: Float = 0
    }

    private func draw(_ s: Shapes) -> [UInt8] {
        var px = FrameKit.blank()
        var cr: CGFloat = 0, cg: CGFloat = 0, cb: CGFloat = 0, ca: CGFloat = 0
        color.getRed(&cr, green: &cg, blue: &cb, alpha: &ca)
        let c = (UInt8(cr * 255), UInt8(cg * 255), UInt8(cb * 255))
        func set(_ x: Int, _ y: Int) {
            guard x >= 0, x < 64, y >= 0, y < 32 else { return }
            let i = (y * 64 + x) * 3
            px[i] = c.0; px[i + 1] = c.1; px[i + 2] = c.2
        }
        // eyes: one on each half, open height follows the blink, shifted by where you look
        for (cx, blink, side) in [(16, s.blinkL, -1), (47, s.blinkR, 1)] {
            let open = max(0.08, 1 - blink * 1.15)
            let h = Int((7 * open).rounded())
            let shift = Int((s.look * 4).rounded()), up = Int((s.lookUp * -2).rounded())
            let top = 9 - h / 2 + up
            for y in 0..<max(1, h) {
                let w = h > 2 ? (y == 0 || y == h - 1 ? 6 : 8) : 8
                for x in 0..<w { set(cx - w / 2 + x + shift, top + y) }
            }
            // eyebrow: raised with browInnerUp, slanted down towards the middle when frowning
            let by = 3 - Int((s.browUp * 2).rounded())
            for x in 0..<9 {
                let inner = side < 0 ? x : 8 - x
                let slant = Int((Float(inner) / 8 * s.browDown * 3).rounded())
                if s.browUp > 0.15 || s.browDown > 0.15 { set(cx - 4 + x, by + slant) }
            }
        }
        // mouth: a zigzag across the bottom that opens with the jaw and curves with a smile or frown
        let open = Int((s.jaw * 6).rounded())
        for x in 4..<60 {
            let t = Float(x - 32) / 28
            let curve = Int(((s.frown - s.smile) * 3 * (1 - t * t)).rounded())
            let zig = (x / 3) % 2
            let y = 24 + zig + curve
            set(x, y)
            if open > 0 { set(x, y + open); if x == 4 || x == 59 { for k in 0...open { set(x, y + k) } } }
        }
        return px
    }
}
