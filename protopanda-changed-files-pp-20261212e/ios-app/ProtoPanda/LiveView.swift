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
            VStack(spacing: 12) {
                Picker("Mode", selection: $mode) {
                    ForEach(Mode.allCases) { m in Label(m.rawValue, systemImage: m.icon).tag(m) }
                }
                .pickerStyle(.segmented)

                if mode != .screen {
                Card {
                    HStack {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(live ? "Live on the panels" : "Preview only").font(.headline)
                            Text(live ? "\(Int(sender.live?.fps ?? 0)) fps over \(sender.live?.transport.rawValue ?? "")" : "Made on this phone, sent as you go")
                                .font(.caption).foregroundColor(.ppDim)
                        }
                        Spacer()
                        Toggle("", isOn: $live).labelsHidden().tint(.ppAccent)
                    }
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
            .padding(.horizontal, 14).padding(.bottom, 20)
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
    @State private var color = Color(red: 0.23, green: 0.84, blue: 0.77)
    @State private var tool: Tool = .pen
    @State private var brush = 1
    @State private var mirror = true
    @State private var undo: [[UInt8]] = []
    @State private var stroking = false
    @State private var saving = false
    private let swatches: [Color] = [.white, .red, .orange, .yellow, .green, Color(red: 0.23, green: 0.84, blue: 0.77), .blue, .purple, .pink]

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
                            .overlay(Circle().stroke(Color.white, lineWidth: 2).opacity(UIColor(swatches[i]) == UIColor(color) ? 1 : 0))
                            .onTapGesture { color = swatches[i]; if tool == .erase { tool = .pen } }
                    }
                    ColorPicker("", selection: $color, supportsOpacity: false).labelsHidden()
                }
                HStack {
                    Text("Brush").font(.subheadline).foregroundColor(.ppDim)
                    Picker("Brush", selection: $brush) { Text("1").tag(1); Text("2").tag(2); Text("3").tag(3) }.pickerStyle(.segmented)
                }
                Toggle("Mirror left ↔ right (both eyes at once)", isOn: $mirror).font(.subheadline).tint(.ppAccent)
                HStack(spacing: 8) {
                    TapButton(action: { if let last = undo.popLast() { px = last; send(px) } }) { Label("Undo", systemImage: "arrow.uturn.backward") }
                    TapButton(action: { pushUndo(); px = FrameKit.blank(); send(px) }) { Label("Clear", systemImage: "trash") }
                    TapButton(prominent: true, action: save) { Label("Save", systemImage: "square.and.arrow.down") }
                }
                Text("Save puts it in the Pi's media library as a picture, ready to play or copy onto the head.")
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

    var body: some View {
        VStack(spacing: 12) {
            PanelPreview(rgb: cam.frame)
            if cam.denied {
                Text("Camera access is off. Turn it on in Settings → ProtoPanda → Camera.").font(.subheadline).foregroundColor(.orange)
            }
            Card {
                Picker("Camera", selection: $front) { Text("Selfie").tag(true); Text("Back").tag(false) }.pickerStyle(.segmented)
                Picker("Fit", selection: $fit) { ForEach(FitMode.allCases) { Text($0.rawValue).tag($0) } }.pickerStyle(.segmented)
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 6) {
                        ForEach(CameraFeed.Effect.allCases) { e in
                            Button(e.rawValue) { effect = e; Haptics.tap() }
                                .font(.subheadline)
                                .padding(.horizontal, 12).padding(.vertical, 8)
                                .background(effect == e ? Color.ppAccent : Color.black.opacity(0.3))
                                .foregroundColor(effect == e ? .black : .white)
                                .clipShape(Capsule())
                        }
                    }
                }
                Toggle("Boost colours", isOn: $enhance).font(.subheadline).tint(.ppAccent)
                Toggle("Cut out people (on-phone AI, hides the background)", isOn: $cutout).font(.subheadline).tint(.ppAccent)
                Text("Your face, mirrored onto the visor, made into 64×32 on the phone.").font(.caption).foregroundColor(.ppDim)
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
    }

    private func apply() {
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
    @AppStorage("liveText") private var text = "Hello! 👋"
    @State private var font: TextScroller.Font = .bold
    @State private var color = Color(red: 0.23, green: 0.84, blue: 0.77)
    @State private var speed: Double = 30
    @State private var rainbow = false

    var body: some View {
        VStack(spacing: 12) {
            PanelPreview(rgb: scroller.frame)
            Card {
                TextField("Type anything, emoji too", text: $text)
                    .padding(12).background(Color.black.opacity(0.3)).clipShape(RoundedRectangle(cornerRadius: 12))
                Picker("Font", selection: $font) { ForEach(TextScroller.Font.allCases) { Text($0.rawValue).tag($0) } }.pickerStyle(.segmented)
                HStack {
                    ColorPicker("Colour", selection: $color, supportsOpacity: false).font(.subheadline).disabled(rainbow)
                    Toggle("Rainbow", isOn: $rainbow).font(.subheadline).tint(.ppAccent)
                }
                HStack {
                    Text("Speed").font(.subheadline).foregroundColor(.ppDim)
                    Slider(value: $speed, in: 5...90).tint(.ppAccent)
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

    var body: some View {
        VStack(spacing: 12) {
            PanelPreview(rgb: viz.frame)
            if viz.denied {
                Text("Microphone access is off. Turn it on in Settings → ProtoPanda → Microphone.").font(.subheadline).foregroundColor(.orange)
            }
            Card {
                Picker("Style", selection: $style) { ForEach(MicVisualizer.Style.allCases) { Text($0.rawValue).tag($0) } }.pickerStyle(.segmented)
                HStack {
                    Text("Sensitivity").font(.subheadline).foregroundColor(.ppDim)
                    Slider(value: $sensitivity, in: 0.4...2.5).tint(.ppAccent)
                }
                Text("Listens with the phone's microphone (music around you, or what's playing on the phone) and draws it on the phone. Nothing is recorded or saved.")
                    .font(.caption).foregroundColor(.ppDim)
            }
        }
        .onAppear { viz.onFrame = send; viz.style = style; viz.start() }
        .onDisappear { viz.stop(); viz.onFrame = nil }
        .onChange(of: style) { s in viz.style = s }
        .onChange(of: sensitivity) { v in viz.sensitivity = Float(v) }
    }
}
