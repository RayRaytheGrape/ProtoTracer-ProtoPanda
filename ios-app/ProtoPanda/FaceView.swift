import SwiftUI

struct FaceView: View {
    @EnvironmentObject var store: HeadStore
    @EnvironmentObject var motion: PhoneMotion
    @AppStorage("shakeRandom") private var shakeRandom = true
    @State private var favSlot: Int?

    private let cols = [GridItem(.flexible(), spacing: 8), GridItem(.flexible(), spacing: 8), GridItem(.flexible(), spacing: 8)]

    var body: some View {
        ScrollView {
            VStack(spacing: 12) {
                header
                favourites
                Card(title: favSlot == nil ? "Expressions" : "Tap the face for that favourite") {
                    if store.faces.isEmpty {
                        Text(store.online ? "Waiting for the head…" : "Not connected").foregroundColor(.ppDim)
                    }
                    LazyVGrid(columns: cols, spacing: 8) {
                        ForEach(Array(store.faces.enumerated()), id: \.offset) { i, name in
                            TapButton(selected: i == store.face, action: { await tapFace(i) }) {
                                Text(name).font(.subheadline).lineLimit(1)
                            }
                        }
                    }
                }
                Card(title: "Panels") {
                    SendingSlider(title: "Brightness", range: 10...255, current: store.brightness,
                                  format: { "\(Int($0 / 255 * 100))%" }) { v in await store.send(["cmd": "bright", "v": Int(v)], key: "bright") }
                    toggleRow("Mic mouth", on: store.mic) { on in await store.send(["cmd": "mic", "on": on]) }
                    HStack {
                        Text("Mic level").font(.subheadline).foregroundColor(.ppDim).frame(width: 86, alignment: .leading)
                        GeometryReader { g in
                            ZStack(alignment: .leading) {
                                Capsule().fill(Color.black.opacity(0.4))
                                Capsule().fill(Color.ppAccent).frame(width: g.size.width * min(1, max(0, store.micLevel)))
                            }
                        }.frame(height: 10)
                    }
                    toggleRow("Boop", on: store.boop) { on in await store.send(["cmd": "boop", "on": on]) }
                    Toggle("Shake the phone for a random face", isOn: $shakeRandom)
                        .font(.subheadline).tint(.ppAccent)
                }
                if let cmp = store.compassState, cmp != "none" {
                    compassCard(cmp)
                }
            }
            .padding(.horizontal, 14)
            .padding(.bottom, 20)
        }
        .onAppear { if shakeRandom { startShake() } }
        .onDisappear { if shakeRandom { motion.stop() } }
        .onChange(of: shakeRandom) { on in if on { startShake() } else { motion.stop() } }
    }

    private func compassCard(_ cmp: String) -> some View {
        Card(title: "Head compass") {
            let hdg = (store.imu["hdg"] as? Double).map { "\(Int($0.rounded()))°" } ?? "–"
            let state: String = {
                switch cmp {
                case "ok": return "Heading \(hdg) from the compass"
                case "bad": return "Heading \(hdg), gyro only: the field looks wrong here"
                default: return "Not calibrated yet"
                }
            }()
            Text(state).font(.subheadline)
            let cal = store.magcal
            let calState = cal["state"] as? String ?? ""
            if store.calibrating {
                let cov = cal["cov"] as? Double ?? 0
                Text("Slowly turn your head every way: look up and down, tip ear to shoulder both sides, and turn all the way round.")
                    .font(.caption).foregroundColor(.ppDim)
                ProgressView(value: min(1, max(0, cov))).tint(.ppAccent)
                Text("\(Int(cov * 100))% of directions · \(cal["t"] as? Int ?? 0) s").font(.caption).foregroundColor(.ppDim)
                HStack(spacing: 8) {
                    TapButton(prominent: true, height: 40, action: { await store.compass("magcal_finish") }) { Text("Finish now") }
                    TapButton(height: 40, action: { await store.compass("magcal_cancel") }) { Text("Cancel") }
                }
            } else {
                if calState == "done", let f = cal["field"] as? Double, let e = cal["rms"] as? Double {
                    Text("Calibrated: \(Int(f)) µT, error \(String(format: "%.1f", e * 100))%").font(.caption).foregroundColor(.ppDim)
                } else if calState == "failed" {
                    Text("Didn't work: \(cal["why"] as? String ?? "try again")").font(.caption).foregroundColor(.red)
                }
                HStack(spacing: 8) {
                    TapButton(prominent: cmp == "uncal", height: 40, action: { await store.compass("magcal_start") }) { Text("Calibrate") }
                    TapButton(height: 40, action: { await store.compass("north") }) { Text("I'm facing north") }
                }
            }
        }
    }

    private func startShake() {
        let s = store
        motion.start(onShake: { [weak s] in
            Haptics.heavy()
            Task { await s?.randomFace() }
        })
    }

    private var header: some View {
        Card {
            HStack(alignment: .top) {
                VStack(alignment: .leading, spacing: 4) {
                    Text(store.faceName.isEmpty ? "–" : store.faceName).font(.title.bold()).lineLimit(1)
                    Text(subtitle).font(.subheadline).foregroundColor(.ppDim)
                }
                Spacer()
                Text(store.online ? (store.espConnected ? "online" : "Pi only") : "offline")
                    .font(.caption.weight(.semibold))
                    .padding(.horizontal, 9).padding(.vertical, 4)
                    .background(store.online ? Color.ppAccent : Color.red)
                    .foregroundColor(store.online ? .black : .white)
                    .clipShape(Capsule())
            }
        }
    }

    private var subtitle: String {
        if !store.mediaPlaying.isEmpty { return "Showing: \(store.mediaPlaying)" }
        guard let n = store.status["faces"] as? Int, store.face >= 0 else { return store.online ? "" : "Looking for the head…" }
        let fps = (store.status["fps"] as? Double).map { " · \(Int($0)) fps" } ?? ""
        return "Expression \(store.face + 1) of \(n)\(fps)"
    }

    private var favourites: some View {
        Card(title: "Favourites") {
            let fav = store.favourites
            let name: (Int) -> String = { k in
                guard k < fav.count else { return "–" }
                return store.faces.indices.contains(fav[k]) ? store.faces[fav[k]] : "#\(fav[k] + 1)"
            }
            VStack(spacing: 8) {
                HStack(spacing: 8) { Spacer().frame(maxWidth: .infinity); favButton(0, name(0)); Spacer().frame(maxWidth: .infinity) }
                HStack(spacing: 8) {
                    favButton(3, name(3))
                    TapButton(prominent: true, action: { await store.randomFace() }) { Text("Random").fontWeight(.semibold) }
                    favButton(1, name(1))
                }
                HStack(spacing: 8) { Spacer().frame(maxWidth: .infinity); favButton(2, name(2)); Spacer().frame(maxWidth: .infinity) }
            }
            Menu {
                ForEach(0..<4) { k in
                    Button(["Up", "Right", "Down", "Left"][k] + ": " + name(k)) { favSlot = k }
                }
                if favSlot != nil { Button("Cancel", role: .cancel) { favSlot = nil } }
            } label: {
                Label(favSlot == nil ? "Change a favourite" : "Now tap an expression below", systemImage: "star")
                    .font(.subheadline)
            }
        }
    }

    private func favButton(_ k: Int, _ title: String) -> some View {
        TapButton(selected: k < store.favourites.count && store.favourites[k] == store.face, height: 54, action: {
            if k < store.favourites.count { await store.setFace(store.favourites[k]) }
        }) { Text(title).font(.subheadline).lineLimit(1) }
    }

    private func tapFace(_ i: Int) async {
        if let slot = favSlot {
            favSlot = nil
            await store.setFavourite(slot: slot, face: i)
        } else {
            await store.setFace(i)
        }
    }

    private func toggleRow(_ title: String, on: Bool, _ set: @escaping (Bool) async -> Void) -> some View {
        HStack {
            Text(title).font(.subheadline).foregroundColor(.ppDim).frame(width: 86, alignment: .leading)
            TapButton(selected: on, height: 38, action: { await set(true) }) { Text("On") }
            TapButton(selected: !on, height: 38, action: { await set(false) }) { Text("Off") }
        }
    }
}

struct RemoteView: View {
    @EnvironmentObject var store: HeadStore
    @EnvironmentObject var motion: PhoneMotion
    @State private var tiltSteer = false
    @State private var repeatTask: Task<Void, Never>?

    var body: some View {
        ScrollView {
            VStack(spacing: 12) {
                Card(title: "Games") {
                    HStack(spacing: 8) {
                        game("snake", "🐍 Snake"); game("breakout", "🧱 Breakout")
                    }
                    HStack(spacing: 8) {
                        game("tetris", "🟦 Tetris"); game("slots", "🎰 Slots")
                    }
                    Text(store.game.isEmpty ? "Not playing" : "\(store.game): score \(store.score)")
                        .font(.subheadline).foregroundColor(.ppDim)
                }
                Card(title: "Remote") {
                    VStack(spacing: 8) {
                        HStack(spacing: 8) { pad("back", "Back"); pad("up", "▲"); Color.clear.frame(maxWidth: .infinity, minHeight: 74) }
                        HStack(spacing: 8) { pad("left", "◀"); pad("ok", "OK", prominent: true); pad("right", "▶") }
                        HStack(spacing: 8) {
                            Color.clear.frame(maxWidth: .infinity, minHeight: 74)
                            pad("down", "▼")
                            TapButton(height: 74, action: { await store.send(["cmd": "game", "stop": true]) }) { Text("Stop").foregroundColor(.red) }
                        }
                    }
                    Toggle("Tilt the phone to steer", isOn: $tiltSteer).font(.subheadline).tint(.ppAccent)
                        .disabled(!motion.available)
                    if tiltSteer {
                        Text("Tilt: \(motion.tilt.rawValue)").font(.caption).foregroundColor(.ppDim)
                    }
                    Text("Works like the Bluetooth remote, so it drives the OLED menu too.").font(.caption).foregroundColor(.ppDim)
                }
            }
            .padding(.horizontal, 14).padding(.bottom, 20)
        }
        .onChange(of: tiltSteer) { on in
            if on { motion.start() } else { motion.stop(); repeatTask?.cancel() }
        }
        .onChange(of: motion.tilt) { t in steer(t) }
        .onDisappear { if tiltSteer { tiltSteer = false } }
    }

    private func steer(_ t: PhoneMotion.Tilt) {
        repeatTask?.cancel()
        guard tiltSteer, t != .none else { return }
        repeatTask = Task {
            while !Task.isCancelled {
                Haptics.tap()
                await store.send(["cmd": "button", "b": t.rawValue], key: UUID().uuidString)
                try? await Task.sleep(nanoseconds: 280_000_000)
            }
        }
    }

    private func game(_ id: String, _ title: String) -> some View {
        TapButton(selected: store.game == id, action: { await store.send(["cmd": "game", "name": id]) }) { Text(title) }
    }

    private func pad(_ b: String, _ title: String, prominent: Bool = false) -> some View {
        TapButton(prominent: prominent, rapid: true, height: 74, action: {
            await store.send(["cmd": "button", "b": b], key: UUID().uuidString)      // every press counts
        }) { Text(title).font(.title2.weight(.semibold)) }
    }
}
