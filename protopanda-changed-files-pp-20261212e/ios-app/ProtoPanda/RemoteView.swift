import SwiftUI

/// The remote: a touchpad (swipe = arrows, hold after a swipe = keep going, tap = OK, long press = Back)
/// or big buttons with hold-to-repeat, plus quick face, brightness and media controls.
struct RemoteView: View {
    @EnvironmentObject var store: HeadStore
    @EnvironmentObject var motion: PhoneMotion
    @AppStorage("remoteStyle") private var style = "pad"
    @State private var tiltSteer = false
    @State private var tiltTask: Task<Void, Never>?

    var body: some View {
        ScrollView {
            VStack(spacing: 12) {
                nowStrip
                Picker("Style", selection: $style) {
                    Text("Touchpad").tag("pad")
                    Text("Buttons").tag("buttons")
                }
                .pickerStyle(.segmented)

                if style == "pad" {
                    TouchPad { b in press(b) }
                        .frame(height: 300)
                } else {
                    VStack(spacing: 8) {
                        HStack(spacing: 8) { HoldButton(label: "Back", small: true) { press("back") }; HoldButton(label: "▲") { press("up") }; Color.clear.frame(maxWidth: .infinity, minHeight: 80) }
                        HStack(spacing: 8) { HoldButton(label: "◀") { press("left") }; HoldButton(label: "OK", prominent: true, repeats: false) { press("ok") }; HoldButton(label: "▶") { press("right") } }
                        HStack(spacing: 8) { Color.clear.frame(maxWidth: .infinity, minHeight: 80); HoldButton(label: "▼") { press("down") }; Color.clear.frame(maxWidth: .infinity, minHeight: 80) }
                    }
                }

                Card(title: "Quick") {
                    SendingSlider(title: "Brightness", range: 10...255, current: store.brightness,
                                  format: { "\(Int($0 / 255 * 100))%" }) { v in await store.send(["cmd": "bright", "v": Int(v)], key: "bright") }
                    HStack(spacing: 8) {
                        TapButton(selected: store.mic, height: 42, action: { await store.send(["cmd": "mic", "on": !store.mic]) }) { Label("Mic", systemImage: store.mic ? "mic.fill" : "mic.slash") }
                        TapButton(selected: store.boop, height: 42, action: { await store.send(["cmd": "boop", "on": !store.boop]) }) { Label("Boop", systemImage: "hand.point.up.left") }
                        TapButton(height: 42, action: {
                            let r = await store.api.post("/api/media/stop", [:], key: "stop")
                            store.report(r)
                        }) { Label("Face", systemImage: "face.smiling") }
                    }
                }

                Card(title: "Games on the head") {
                    HStack(spacing: 8) { game("snake", "🐍 Snake"); game("breakout", "🧱 Breakout") }
                    HStack(spacing: 8) { game("tetris", "🟦 Tetris"); game("slots", "🎰 Slots") }
                    HStack {
                        Text(store.game.isEmpty ? "Not playing" : "\(store.game): score \(store.score)").font(.subheadline).foregroundColor(.ppDim)
                        Spacer()
                        if !store.game.isEmpty {
                            Button("Stop") { Task { await store.send(["cmd": "game", "stop": true]) } }.foregroundColor(.red)
                        }
                    }
                    Toggle("Tilt the phone to steer", isOn: $tiltSteer).font(.subheadline).tint(.ppAccent).disabled(!motion.available)
                    Text("The remote drives the OLED menu too, just like the Bluetooth remote. Phone games (Flappy, Pong, Duel…) are in the Games tab.")
                        .font(.caption).foregroundColor(.ppDim)
                }
            }
            .padding(.horizontal, 14).padding(.bottom, 20)
        }
        .onChange(of: tiltSteer) { on in if on { motion.start() } else { motion.stop(); tiltTask?.cancel() } }
        .onChange(of: motion.tilt) { t in steer(t) }
        .onDisappear { if tiltSteer { tiltSteer = false } }
    }

    private var nowStrip: some View {
        Card {
            HStack(spacing: 10) {
                stepFace(-1, "chevron.left")
                VStack(spacing: 2) {
                    Text(store.faceName.isEmpty ? "–" : store.faceName).font(.headline).lineLimit(1)
                    Text(store.mediaPlaying.isEmpty ? "Expression \(store.face + 1)" : store.mediaPlaying).font(.caption).foregroundColor(.ppDim).lineLimit(1)
                }
                .frame(maxWidth: .infinity)
                stepFace(1, "chevron.right")
                Button { Haptics.tap(); Task { await store.randomFace() } } label: {
                    Image(systemName: "shuffle").font(.title3).frame(width: 44, height: 44).background(Color.ppAccent).foregroundColor(.black).clipShape(Circle())
                }
            }
        }
    }

    private func stepFace(_ d: Int, _ icon: String) -> some View {
        Button {
            guard !store.faces.isEmpty else { return }
            Haptics.tap()
            let n = store.faces.count
            Task { await store.setFace(((max(0, store.face) + d) % n + n) % n) }
        } label: {
            Image(systemName: icon).font(.title3.weight(.semibold)).frame(width: 44, height: 44).background(Color.black.opacity(0.3)).clipShape(Circle())
        }
        .foregroundColor(.white)
    }

    private func press(_ b: String) {
        Task { await store.send(["cmd": "button", "b": b], key: UUID().uuidString) }      // every press counts
    }

    private func steer(_ t: PhoneMotion.Tilt) {
        tiltTask?.cancel()
        guard tiltSteer, t != .none else { return }
        tiltTask = Task {
            while !Task.isCancelled {
                Haptics.tap()
                press(t.rawValue)
                try? await Task.sleep(nanoseconds: 280_000_000)
            }
        }
    }

    private func game(_ id: String, _ title: String) -> some View {
        TapButton(selected: store.game == id, height: 44, action: { await store.send(["cmd": "game", "name": id]) }) { Text(title) }
    }
}

/// Swipe for arrows; keep your finger down after a swipe to repeat; tap = OK; long press = Back.
struct TouchPad: View {
    let press: (String) -> Void
    @State private var start: Date?
    @State private var dir: String?
    @State private var moved = false
    @State private var repeatTask: Task<Void, Never>?
    @State private var flash: String?

    var body: some View {
        GeometryReader { g in
            ZStack {
                RoundedRectangle(cornerRadius: 22, style: .continuous)
                    .fill(LinearGradient(colors: [Color.ppCard, Color(red: 0.07, green: 0.1, blue: 0.16)], startPoint: .top, endPoint: .bottom))
                RoundedRectangle(cornerRadius: 22, style: .continuous).stroke(Color.white.opacity(0.08))
                VStack(spacing: 6) {
                    Image(systemName: icon).font(.system(size: 42, weight: .semibold)).foregroundColor(flash == nil ? .ppDim : .ppAccent)
                    Text(flash == nil ? "Swipe for arrows · tap = OK · hold = Back" : (flash ?? "").uppercased())
                        .font(.caption).foregroundColor(.ppDim)
                }
                .animation(.easeOut(duration: 0.12), value: flash)
            }
            .contentShape(Rectangle())
            .gesture(DragGesture(minimumDistance: 0)
                .onChanged { v in changed(v.translation) }
                .onEnded { _ in ended() })
            .frame(width: g.size.width, height: g.size.height)
        }
    }

    private var icon: String {
        switch flash {
        case "up": return "arrow.up.circle.fill"
        case "down": return "arrow.down.circle.fill"
        case "left": return "arrow.left.circle.fill"
        case "right": return "arrow.right.circle.fill"
        case "ok": return "checkmark.circle.fill"
        case "back": return "arrow.uturn.backward.circle.fill"
        default: return "hand.draw"
        }
    }

    private func fire(_ b: String) {
        press(b)
        Haptics.tap()
        flash = b
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) { if flash == b { flash = nil } }
    }

    private func changed(_ t: CGSize) {
        if start == nil { start = Date(); moved = false; dir = nil }
        let dist = (t.width * t.width + t.height * t.height).squareRoot()
        guard dist > 26 else {
            if dir != nil { dir = nil; repeatTask?.cancel() }      // back to the middle: stop repeating
            return
        }
        moved = true
        let d = abs(t.width) > abs(t.height) ? (t.width > 0 ? "right" : "left") : (t.height > 0 ? "down" : "up")
        guard d != dir else { return }
        dir = d
        fire(d)
        repeatTask?.cancel()
        repeatTask = Task {
            try? await Task.sleep(nanoseconds: 420_000_000)
            while !Task.isCancelled {
                fire(d)
                try? await Task.sleep(nanoseconds: 170_000_000)
            }
        }
    }

    private func ended() {
        repeatTask?.cancel()
        if let s = start, !moved {
            fire(Date().timeIntervalSince(s) > 0.45 ? "back" : "ok")
        }
        start = nil
        dir = nil
    }
}

/// A big button that repeats while held (after a short pause), like holding a key.
struct HoldButton: View {
    let label: String
    var prominent = false
    var small = false
    var repeats = true
    let action: () -> Void
    @State private var down = false
    @State private var task: Task<Void, Never>?

    var body: some View {
        Text(label)
            .font(small ? .headline : .title2.weight(.semibold))
            .frame(maxWidth: .infinity, minHeight: 80)
            .foregroundColor(prominent ? .black : .white)
            .background(prominent ? Color.ppAccent : (down ? Color(red: 0.16, green: 0.21, blue: 0.31) : Color(red: 0.114, green: 0.145, blue: 0.208)))
            .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
            .scaleEffect(down ? 0.95 : 1)
            .animation(.easeOut(duration: 0.08), value: down)
            .gesture(DragGesture(minimumDistance: 0)
                .onChanged { _ in
                    guard !down else { return }
                    down = true
                    Haptics.tap()
                    action()
                    guard repeats else { return }
                    task = Task {
                        try? await Task.sleep(nanoseconds: 400_000_000)
                        while !Task.isCancelled { Haptics.tap(); action(); try? await Task.sleep(nanoseconds: 160_000_000) }
                    }
                }
                .onEnded { _ in down = false; task?.cancel() })
    }
}
