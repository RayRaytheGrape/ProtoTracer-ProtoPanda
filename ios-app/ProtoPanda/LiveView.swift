import Combine
import SwiftUI
import UIKit

/// Things the phone makes itself and sends straight to the panels.
struct LiveView: View {
    enum Mode: String, CaseIterable, Identifiable {
        case draw = "Draw", camera = "Camera", text = "Text", music = "Music", screen = "Screen"
        var id: String { rawValue }
        var icon: String {
            switch self {
            case .draw: return "paintbrush.pointed"
            case .camera: return "camera"
            case .text: return "textformat"
            case .music: return "waveform"
            case .screen: return "rectangle.on.rectangle"
            }
        }
    }

    @EnvironmentObject var store: HeadStore
    @StateObject private var sender: LiveSenderBox = LiveSenderBox()
    @State private var mode: Mode = .draw
    @State private var live = false

    var body: some View {
        ScrollView {
            VStack(spacing: 16) {
                Picker("Mode", selection: $mode) {
                    ForEach(Mode.allCases) { m in Text(m.rawValue).tag(m) }
                }
                .pickerStyle(.segmented)

                if mode != .screen {
                    Card {
                        Toggle(isOn: $live) {
                            VStack(alignment: .leading, spacing: 2) {
                                Text("Show on the head").font(.headline)
                                Text(live ? "\(Int(sender.live?.fps ?? 0)) fps over \(sender.live?.transport.rawValue ?? "")" : "Off: only the preview here changes")
                                    .font(.caption).foregroundColor(.ppDim)
                            }
                        }
                        MirroredHint()
                    }
                }

                switch mode {
                case .draw: DrawPad(send: send)
                case .camera: CameraPanel(send: send)
                case .text: TextPanel(send: send)
                case .music: MusicPanel(send: send)
                case .screen: ScreenPanel()
                }
            }
            .padding(.horizontal, 16).padding(.vertical, 8)
        }
        .onAppear { sender.attach(store.api) }
        .onChange(of: live) { on in
            Haptics.tap()
            if on { sender.live?.begin() } else { stopLive() }
        }
        .onChange(of: mode) { _ in if live { live = false } }
        .onDisappear { if live { live = false; stopLive() } }
    }

    private func send(_ rgb: [UInt8]) {
        if live { sender.live?.send(rgb) }
    }

    private func stopLive() {
        sender.live?.end()
        Task { await store.api.post("/api/media/stop", [:], key: "live-stop") }   // back to the face straight away
    }
}

/// Keeps one LiveSender per screen, created once the API is known.
final class LiveSenderBox: ObservableObject {
    @Published var live: LiveSender?
    private var relay: Any?
    func attach(_ api: HeadAPI) {
        guard live == nil else { return }
        let s = LiveSender(api: api)
        relay = s.objectWillChange.sink { [weak self] _ in self?.objectWillChange.send() }
        live = s
    }
}

// MARK: - Drawing pad

struct DrawPad: View {
    enum Tool: String, CaseIterable, Identifiable { case pen = "Pen", erase = "Erase", fill = "Fill"; var id: String { rawValue } }
    let send: ([UInt8]) -> Void
    @EnvironmentObject var store: HeadStore
    @State private var px = FrameKit.blank()
    @State private var color = Color(red: 0.220, green: 0.776, blue: 1.0)
    @State private var tool: Tool = .pen
    @State private var brush = 1
    @State private var mirror = false          // symmetry: whatever you draw on one half appears flipped on the other
    @State private var undo: [[UInt8]] = []
    @State private var stroking = false
    @State private var saving = false
    private let swatches: [Color] = [.white, .red, .orange, .yellow, .green, Color(red: 0.220, green: 0.776, blue: 1.0), .blue,
                                     Color(red: 0.792, green: 0.459, blue: 1.0), .pink]

    var body: some View {
        VStack(spacing: 12) {
            GeometryReader { g in
                PanelPreview(rgb: px)
                    .overlay(grid(g.size))
                    .gesture(DragGesture(minimumDistance: 0)
                        .onChanged { v in
                            if !stroking { stroking = true; pushUndo() }
                            paint(at: v.location, in: g.size)
                        }
                        .onEnded { _ in stroking = false })
            }
            .aspectRatio(2, contentMode: .fit)

            Card {
                Picker("Tool", selection: $tool) { ForEach(Tool.allCases) { Text($0.rawValue).tag($0) } }.pickerStyle(.segmented)
                HStack(spacing: 6) {
                    ForEach(swatches.indices, id: \.self) { i in
                        Circle().fill(swatches[i]).frame(width: 26, height: 26)
                            .overlay(Circle().stroke(Color.primary, lineWidth: 2).padding(-3).opacity(UIColor(swatches[i]) == UIColor(color) ? 1 : 0))
                            .overlay(Circle().stroke(Color.primary.opacity(0.15), lineWidth: 1))
                            .onTapGesture { color = swatches[i]; if tool == .erase { tool = .pen } }
                    }
                    ColorPicker("", selection: $color, supportsOpacity: false).labelsHidden()
                }
                HStack {
                    Text("Brush").font(.subheadline).foregroundColor(.ppDim)
                    Picker("Brush", selection: $brush) { Text("1").tag(1); Text("2").tag(2); Text("3").tag(3) }.pickerStyle(.segmented)
                }
                Toggle("Symmetry (draw both halves at once)", isOn: $mirror).font(.subheadline)
                HStack(spacing: 8) {
                    TapButton(action: { if let last = undo.popLast() { px = last; send(px) } }) { Label("Undo", systemImage: "arrow.uturn.backward") }
                    TapButton(action: { pushUndo(); px = FrameKit.blank(); send(px) }) { Label("Clear", systemImage: "trash") }
                    TapButton(prominent: true, action: save) { Label("Save", systemImage: "square.and.arrow.down") }
                }
                Text("Save puts the drawing in the Pi's media library. Leave Symmetry off when you write words.")
                    .font(.caption).foregroundColor(.ppDim)
            }
        }
        .onAppear { send(px) }
    }

    private func grid(_ size: CGSize) -> some View {
        Canvas { ctx, sz in
            let cw = sz.width / 64, ch = sz.height / 32
            var p = Path()
            for x in 1..<64 { p.move(to: CGPoint(x: CGFloat(x) * cw, y: 0)); p.addLine(to: CGPoint(x: CGFloat(x) * cw, y: sz.height)) }
            for y in 1..<32 { p.move(to: CGPoint(x: 0, y: CGFloat(y) * ch)); p.addLine(to: CGPoint(x: sz.width, y: CGFloat(y) * ch)) }
            ctx.stroke(p, with: .color(.white.opacity(0.06)), lineWidth: 0.5)
            if mirror {
                var m = Path(); m.move(to: CGPoint(x: sz.width / 2, y: 0)); m.addLine(to: CGPoint(x: sz.width / 2, y: sz.height))
                ctx.stroke(m, with: .color(.white.opacity(0.25)), style: StrokeStyle(lineWidth: 1, dash: [3, 3]))
            }
        }
        .allowsHitTesting(false)
    }

    private func pushUndo() {
        undo.append(px)
        if undo.count > 30 { undo.removeFirst() }
    }

    private var rgb: (UInt8, UInt8, UInt8) {
        var r: CGFloat = 0, g: CGFloat = 0, b: CGFloat = 0, a: CGFloat = 0
        UIColor(color).getRed(&r, green: &g, blue: &b, alpha: &a)
        return (UInt8(max(0, min(1, r)) * 255), UInt8(max(0, min(1, g)) * 255), UInt8(max(0, min(1, b)) * 255))
    }

    private func paint(at p: CGPoint, in size: CGSize) {
        let x = Int(p.x / size.width * 64), y = Int(p.y / size.height * 32)
        guard x >= 0, x < 64, y >= 0, y < 32 else { return }
        let c = tool == .erase ? (UInt8(0), UInt8(0), UInt8(0)) : rgb
        var out = px
        if tool == .fill {
            flood(&out, x, y, c)
            if mirror { flood(&out, 63 - x, y, c) }
        } else {
            for dy in 0..<brush {
                for dx in 0..<brush {
                    put(&out, x + dx - brush / 2, y + dy - brush / 2, c)
                    if mirror { put(&out, 63 - (x + dx - brush / 2), y + dy - brush / 2, c) }
                }
            }
        }
        if out != px { px = out; send(px) }
    }

    private func put(_ a: inout [UInt8], _ x: Int, _ y: Int, _ c: (UInt8, UInt8, UInt8)) {
        guard x >= 0, x < 64, y >= 0, y < 32 else { return }
        let i = (y * 64 + x) * 3
        a[i] = c.0; a[i + 1] = c.1; a[i + 2] = c.2
    }

    private func flood(_ a: inout [UInt8], _ x: Int, _ y: Int, _ c: (UInt8, UInt8, UInt8)) {
        let i0 = (y * 64 + x) * 3
        let target = (a[i0], a[i0 + 1], a[i0 + 2])
        if target == c { return }
        var stack = [(x, y)]
        while let (cx, cy) = stack.popLast() {
            guard cx >= 0, cx < 64, cy >= 0, cy < 32 else { continue }
            let i = (cy * 64 + cx) * 3
            guard (a[i], a[i + 1], a[i + 2]) == target else { continue }
            a[i] = c.0; a[i + 1] = c.1; a[i + 2] = c.2
            stack.append(contentsOf: [(cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)])
        }
    }

    private func save() async {
        guard let png = FrameKit.png(px) else { return }
        let f = DateFormatter()
        f.dateFormat = "MMdd-HHmmss"
        let name = "drawing-\(f.string(from: Date())).png"
        let r = await store.api.postData("/api/media/upload?name=\(name)", png, contentType: "image/png")
        if r.ok { Haptics.success(); store.show("Saved as \(name) in the media library") } else { store.report(r) }
    }
}

// MARK: - Camera

struct CameraPanel: View {
    let send: ([UInt8]) -> Void
    @StateObject private var cam = CameraFeed()
    @State private var front = true
    @State private var fit: FitMode = .fill
    @State private var enhance = true
    @State private var effect: CameraFeed.Effect = .none
    @State private var cutout = false
    @State private var flip = false
    @EnvironmentObject var store: HeadStore

    var body: some View {
        VStack(spacing: 12) {
            VisorPreview(rgb: cam.frame, mirrored: store.mediaLayout == "mirror")
            if cam.denied {
                Text("Camera access is off. Turn it on in Settings → ProtoPanda → Camera.").font(.subheadline).foregroundColor(.orange)
            }
            Card {
                Picker("Camera", selection: $front) { Text("Front").tag(true); Text("Back").tag(false) }.pickerStyle(.segmented)
                Picker("Fit", selection: $fit) { ForEach(FitMode.allCases) { Text($0.rawValue).tag($0) } }.pickerStyle(.segmented)
                HStack {
                    Text("Effect").font(.subheadline)
                    Spacer()
                    Picker("Effect", selection: $effect) {
                        ForEach(CameraFeed.Effect.allCases) { e in Text(e.rawValue).tag(e) }
                    }
                    .pickerStyle(.menu)
                }
                Toggle("Flip the picture (like a mirror)", isOn: $flip).font(.subheadline)
                Toggle("Boost colours", isOn: $enhance).font(.subheadline)
                Toggle("Cut out people (hides the background)", isOn: $cutout).font(.subheadline)
                Text("The camera picture, made into 64×32 on the phone. Leave Flip off so writing reads the right way.")
                    .font(.caption).foregroundColor(.ppDim)
            }
        }
        .onAppear {
            cam.onFrame = send
            apply()
            cam.start()
        }
        .onDisappear { cam.stop(); cam.onFrame = nil }
        .onChange(of: front) { v in cam.front = v }
        .onChange(of: fit) { _ in apply() }
        .onChange(of: enhance) { _ in apply() }
        .onChange(of: effect) { _ in apply() }
        .onChange(of: cutout) { _ in apply() }
        .onChange(of: flip) { _ in apply() }
    }

    private func apply() {
        cam.mirror = flip
        cam.fit = fit
        cam.enhance = enhance
        cam.effect = effect
        cam.cutout = cutout
        if cam.front != front { cam.front = front }
    }
}

// MARK: - Text

struct TextPanel: View {
    let send: ([UInt8]) -> Void
    @StateObject private var scroller = TextScroller()
    @AppStorage("liveText") private var text = "Hello!"
    @EnvironmentObject var store: HeadStore
    @State private var font: TextScroller.Font = .bold
    @State private var color = Color(red: 0.220, green: 0.776, blue: 1.0)
    @State private var speed: Double = 30
    @State private var rainbow = false

    var body: some View {
        VStack(spacing: 12) {
            VisorPreview(rgb: scroller.frame, mirrored: store.mediaLayout == "mirror")
            Card {
                TextField("Type something (emoji work too)", text: $text)
                    .textFieldStyle(.roundedBorder)
                Picker("Font", selection: $font) { ForEach(TextScroller.Font.allCases) { Text($0.rawValue).tag($0) } }.pickerStyle(.segmented)
                ColorPicker("Colour", selection: $color, supportsOpacity: false).font(.subheadline).disabled(rainbow)
                Toggle("Rainbow", isOn: $rainbow).font(.subheadline)
                HStack {
                    Text("Speed").font(.subheadline)
                    Slider(value: $speed, in: 5...90)
                }
            }
        }
        .onAppear {
            scroller.onFrame = send
            rebuild()
            scroller.start()
        }
        .onDisappear { scroller.stop(); scroller.onFrame = nil }
        .onChange(of: text) { _ in rebuild() }
        .onChange(of: font) { _ in rebuild() }
        .onChange(of: color) { _ in rebuild() }
        .onChange(of: rainbow) { _ in rebuild() }
        .onChange(of: speed) { v in scroller.speed = v }
    }

    private func rebuild() {
        scroller.speed = speed
        scroller.rainbow = rainbow
        scroller.set(text: text, font: font, color: UIColor(color))
    }
}

// MARK: - Music visualizer

struct MusicPanel: View {
    let send: ([UInt8]) -> Void
    @StateObject private var viz = MicVisualizer()
    @State private var style: MicVisualizer.Style = .bars
    @State private var sensitivity: Double = 1
    @EnvironmentObject var store: HeadStore

    var body: some View {
        VStack(spacing: 12) {
            VisorPreview(rgb: viz.frame, mirrored: store.mediaLayout == "mirror")
            if viz.denied {
                Text("Microphone access is off. Turn it on in Settings → ProtoPanda → Microphone.").font(.subheadline).foregroundColor(.orange)
            }
            Card {
                Picker("Style", selection: $style) { ForEach(MicVisualizer.Style.allCases) { Text($0.rawValue).tag($0) } }.pickerStyle(.segmented)
                HStack {
                    Text("Sensitivity").font(.subheadline)
                    Slider(value: $sensitivity, in: 0.4...2.5)
                }
                Text("Listens with the phone's microphone and draws the sound. Nothing is recorded or saved.")
                    .font(.caption).foregroundColor(.ppDim)
            }
        }
        .onAppear { viz.onFrame = send; viz.style = style; viz.start() }
        .onDisappear { viz.stop(); viz.onFrame = nil }
        .onChange(of: style) { s in viz.style = s }
        .onChange(of: sensitivity) { v in viz.sensitivity = Float(v) }
    }
}
