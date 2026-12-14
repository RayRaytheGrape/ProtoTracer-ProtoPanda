import SwiftUI

/// Controls the head straight over Bluetooth (HeadBLE), for when Wi-Fi or the Pi is out of reach.
/// Shown instead of "Can't find your head" while the Bluetooth link is up, and from the More tab.
struct BluetoothRemoteView: View {
    @ObservedObject var ble = HeadBLE.shared
    var banner: String? = nil
    var onRetryWifi: (() -> Void)? = nil
    @State private var filter = ""
    private let poll = Timer.publish(every: 3, on: .main, in: .common).autoconnect()

    private let cols = [GridItem(.flexible(), spacing: 8), GridItem(.flexible(), spacing: 8), GridItem(.flexible(), spacing: 8)]
    private let hues: [(String, Int)] = [("Red", 0), ("Orange", 30), ("Yellow", 55), ("Green", 120), ("Cyan", 190),
                                         ("Blue", 225), ("Purple", 275), ("Pink", 320)]

    private let menuButtons: [(String, String)] = [("back", "Back"), ("left", "◀"), ("up", "▲"), ("down", "▼"), ("right", "▶"), ("ok", "OK")]

    private var face: Int { ble.status["face"] as? Int ?? -1 }
    private var bright: Double { Double(ble.status["bright"] as? Int ?? 128) }
    private var mic: Bool { ble.status["mic"] as? Bool ?? false }
    private var boop: Bool { ble.status["boop"] as? Bool ?? false }
    private var fan: Int { ble.status["fan"] as? Int ?? 0 }
    private var favs: [Int] { ble.status["fav"] as? [Int] ?? [] }

    var body: some View {
        ScrollView {
            VStack(spacing: 12) {
                if let b = banner {
                    HStack(alignment: .top, spacing: 10) {
                        Image(systemName: "wifi.exclamationmark").foregroundColor(.orange)
                        Text(b).font(.subheadline)
                        Spacer(minLength: 0)
                    }
                    .padding(12)
                    .background(Color.orange.opacity(0.14))
                    .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                }
                linkCard
                if ble.connected {
                    if !favs.isEmpty && !ble.faces.isEmpty {
                        Card(title: "Favourites") {
                            HStack(spacing: 8) {
                                ForEach(Array(favs.enumerated()), id: \.offset) { _, i in
                                    if ble.faces.indices.contains(i) {
                                        TapButton(selected: i == face, height: 44, action: { setFace(i) }) {
                                            Text(ble.faces[i]).font(.subheadline).lineLimit(1)
                                        }
                                    }
                                }
                            }
                        }
                    }
                    Card(title: "Expressions") {
                        if ble.faces.isEmpty {
                            Text(ble.speaksPi ? "Loading faces…" : "Waiting for the head… (it needs firmware pp-20261212e or newer for this)")
                                .font(.subheadline).foregroundColor(.ppDim)
                        } else {
                            TextField("Search", text: $filter)
                                .textInputAutocapitalization(.never).disableAutocorrection(true)
                                .textFieldStyle(.roundedBorder)
                            LazyVGrid(columns: cols, spacing: 8) {
                                ForEach(Array(ble.faces.enumerated()), id: \.offset) { i, name in
                                    if filter.isEmpty || name.localizedCaseInsensitiveContains(filter) {
                                        TapButton(selected: i == face, action: { setFace(i) }) {
                                            Text(name).font(.subheadline).lineLimit(1)
                                        }
                                    }
                                }
                            }
                            TapButton(prominent: true, height: 44, action: { randomFace() }) { Text("Random") }
                        }
                    }
                    Card(title: "Panels") {
                        SendingSlider(title: "Brightness", range: 10...255, current: bright,
                                      format: { "\(Int($0 / 255 * 100))%" }) { v in send(["cmd": "bright", "v": Int(v)]) }
                        row("Mic mouth", on: mic) { ble.status["mic"] = $0; send(["cmd": "mic", "on": $0]) }
                        row("Boop", on: boop) { ble.status["boop"] = $0; send(["cmd": "boop", "on": $0]) }
                        SendingSlider(title: "Fan", range: 0...10, current: Double(fan),
                                      format: { "\(Int($0 * 10))%" }) { v in send(["cmd": "fan", "level": Int(v)]) }
                        HStack {
                            Text("Right panel").font(.subheadline)
                            Picker("Right panel", selection: Binding(get: { ble.status["layout"] as? String ?? "mirror" },
                                                                     set: { (v: String) in ble.status["layout"] = v; send(["cmd": "layout", "media": v]) })) {
                                Text("Same way round").tag("copy")
                                Text("Mirrored").tag("mirror")
                            }
                            .pickerStyle(.segmented)
                        }
                    }
                    Card(title: "LED strips") {
                        HStack(spacing: 8) {
                            ForEach(["off", "pride", "solid", "breathe", "audio"], id: \.self) { m in
                                TapButton(height: 38, action: { send(["cmd": "led", "side": "both", "mode": m]) }) {
                                    Text(m.capitalized).font(.caption)
                                }
                            }
                        }
                        LazyVGrid(columns: [GridItem(.adaptive(minimum: 40), spacing: 8)], spacing: 8) {
                            ForEach(0..<hues.count, id: \.self) { k in
                                let name = hues[k].0, h = hues[k].1
                                Button { Haptics.tap(); send(["cmd": "led", "side": "both", "mode": "solid", "hue": h]) } label: {
                                    Circle().fill(Color(hue: Double(h) / 360, saturation: 0.85, brightness: 1))
                                        .frame(width: 36, height: 36)
                                        .overlay(Circle().stroke(Color.primary.opacity(0.15), lineWidth: 1))
                                        .accessibilityLabel(name)
                                }
                            }
                            Button { Haptics.tap(); send(["cmd": "led", "side": "both", "mode": "solid", "hue": "white"]) } label: {
                                Circle().fill(Color.white).frame(width: 36, height: 36)
                                    .overlay(Circle().stroke(Color.primary.opacity(0.25), lineWidth: 1))
                                    .accessibilityLabel("White")
                            }
                        }
                    }
                    Card(title: "Head menu") {
                        HStack(spacing: 8) {
                            ForEach(0..<menuButtons.count, id: \.self) { k in
                                TapButton(rapid: true, height: 42, action: { send(["cmd": "button", "b": menuButtons[k].0]) }) { Text(menuButtons[k].1) }
                            }
                        }
                    }
                }
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 8)
        }
        .background(Color.ppBackground.ignoresSafeArea())
        .onAppear { ble.start(); ble.refresh() }
        .onReceive(poll) { _ in if ble.connected && (ble.faces.isEmpty || ble.status.isEmpty) { ble.refresh() } }
    }

    private var linkCard: some View {
        Card(title: "Bluetooth link") {
            HStack(spacing: 10) {
                Image(systemName: ble.connected ? "dot.radiowaves.left.and.right" : "antenna.radiowaves.left.and.right.slash")
                    .foregroundColor(ble.connected ? .ppTint : .ppDim)
                VStack(alignment: .leading, spacing: 2) {
                    Text(stateText).font(.subheadline.weight(.semibold))
                    Text(detailText).font(.caption).foregroundColor(.ppDim)
                }
                Spacer(minLength: 0)
            }
            if let retry = onRetryWifi {
                TapButton(height: 40, action: { retry() }) { Text("Look for the Pi on Wi-Fi again") }
            }
        }
    }

    private var stateText: String {
        switch ble.state {
        case .connected: return "Connected to \(ble.name)"
        case .connecting: return "Connecting to \(ble.name.isEmpty ? "the head" : ble.name)…"
        case .scanning: return "Looking for the head…"
        case .unauthorized: return "Bluetooth is not allowed"
        case .unsupported: return "This device has no Bluetooth LE"
        case .off: return "Bluetooth is off"
        }
    }

    private var detailText: String {
        switch ble.state {
        case .connected: return "Works without Wi-Fi or the Pi, up to about 10 m from the head."
        case .connecting: return "Reconnects by itself as soon as the head is in range."
        case .unauthorized: return "Settings → ProtoPanda → Bluetooth."
        case .off: return "Turn on Bluetooth in Control Centre."
        default: return "Turn the head on and keep the phone close."
        }
    }

    private func row(_ title: String, on: Bool, _ set: @escaping (Bool) -> Void) -> some View {
        Toggle(title, isOn: Binding(get: { on }, set: { (v: Bool) in set(v) }))
            .font(.subheadline)
    }

    private func send(_ body: [String: Any]) {
        if !ble.send(body) { Haptics.heavy() }
    }

    private func setFace(_ i: Int) {
        ble.status["face"] = i
        send(["cmd": "face", "i": i])
    }

    private func randomFace() {
        guard !ble.faces.isEmpty else { return }
        var i = Int.random(in: 0..<ble.faces.count)
        if ble.faces.count > 1 && i == face { i = (i + 1) % ble.faces.count }
        setFace(i)
    }
}
