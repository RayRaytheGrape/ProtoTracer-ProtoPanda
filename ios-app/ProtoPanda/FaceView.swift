import SwiftUI

struct FaceView: View {
    @EnvironmentObject var store: HeadStore
    @EnvironmentObject var motion: PhoneMotion
    @AppStorage("shakeRandom") private var shakeRandom = true
    @State private var favSlot: Int?
    @State private var filter = ""

    private let cols = [GridItem(.flexible(), spacing: 8), GridItem(.flexible(), spacing: 8), GridItem(.flexible(), spacing: 8)]

    var body: some View {
        ScrollView {
            VStack(spacing: 16) {
                header
                favourites
                Card(title: favSlot == nil ? "Expressions" : "Pick the expression for that favourite") {
                    if store.faces.isEmpty {
                        Text(store.online ? "Waiting for the head…" : "Not connected").foregroundColor(.ppDim)
                    } else if store.faces.count > 12 {
                        TextField("Search", text: $filter)
                            .textFieldStyle(.roundedBorder)
                            .textInputAutocapitalization(.never)
                            .disableAutocorrection(true)
                    }
                    LazyVGrid(columns: cols, spacing: 8) {
                        ForEach(Array(store.faces.enumerated()), id: \.offset) { i, name in
                            if filter.isEmpty || name.localizedCaseInsensitiveContains(filter) {
                                TapButton(selected: i == store.face, action: { await tapFace(i) }) {
                                    Text(name).font(.subheadline).lineLimit(1)
                                }
                            }
                        }
                    }
                }
                Card(title: "Panels") {
                    SendingSlider(title: "Brightness", range: 10...255, current: store.brightness,
                                  format: { "\(Int($0 / 255 * 100))%" }) { v in await store.send(["cmd": "bright", "v": Int(v)], key: "bright") }
                    Divider()
                    Toggle("Mic mouth", isOn: Binding(get: { store.mic }, set: { v in Task { await store.setSwitch("mic", v) } }))
                        .font(.subheadline)
                    if store.mic {
                        HStack {
                            Text("Mic level").font(.subheadline).foregroundColor(.ppDim).frame(width: 86, alignment: .leading)
                            ProgressView(value: min(1, max(0, store.micLevel)))
                        }
                    }
                    Toggle("Boop", isOn: Binding(get: { store.boop }, set: { v in Task { await store.setSwitch("boop", v) } }))
                        .font(.subheadline)
                    Toggle("Shake the phone for a random face", isOn: $shakeRandom)
                        .font(.subheadline)
                    Divider()
                    LayoutPicker()
                }
                if let cmp = store.compassState, cmp != "none" {
                    compassCard(cmp)
                }
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 8)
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
                ProgressView(value: min(1, max(0, cov)))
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
            HStack(alignment: .center) {
                VStack(alignment: .leading, spacing: 4) {
                    Text(store.faceName.isEmpty ? "–" : store.faceName).font(.title2.bold()).lineLimit(1)
                    Text(subtitle).font(.subheadline).foregroundColor(.ppDim)
                }
                Spacer()
                HStack(spacing: 5) {
                    Circle().fill(statusColor).frame(width: 8, height: 8)
                    Text(store.online ? (store.espConnected ? "Online" : "Pi only") : "Offline")
                        .font(.caption).foregroundColor(.ppDim)
                }
            }
        }
    }

    private var statusColor: Color {
        if !store.online { return .red }
        return store.espConnected ? .green : .orange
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
                    TapButton(prominent: true, height: 50, action: { await store.randomFace() }) { Text("Random").fontWeight(.semibold) }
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
                Text(favSlot == nil ? "Change a favourite" : "Now tap an expression below").font(.subheadline)
            }
        }
    }

    private func favButton(_ k: Int, _ title: String) -> some View {
        TapButton(selected: k < store.favourites.count && store.favourites[k] == store.face, height: 50, action: {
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
}
