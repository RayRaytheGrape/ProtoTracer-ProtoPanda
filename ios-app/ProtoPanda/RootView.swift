import SwiftUI

struct RootView: View {
    @EnvironmentObject var head: HeadFinder
    @ObservedObject private var ble = HeadBLE.shared
    /// While only Bluetooth works, look for the Pi again now and then (Wi-Fi may come back).
    private let retry = Timer.publish(every: 20, on: .main, in: .common).autoconnect()

    var body: some View {
        ZStack {
            Color.ppBackground.ignoresSafeArea()
            switch head.state {
            case .found(let url):
                MainTabs(base: url).id(url)
            case .searching:
                if ble.connected {
                    bluetoothOnly("Looking for the Pi on Wi-Fi. Meanwhile the head is controlled over Bluetooth.")
                } else {
                    SearchingView()
                }
            case .notFound:
                if ble.connected {
                    bluetoothOnly("Can't reach the Pi on Wi-Fi, so this talks to the head over Bluetooth. Faces, brightness and lights work; media and the radio come back with Wi-Fi.")
                } else {
                    NotFoundView()
                }
            }
        }
        .task {
            head.search()
            ble.start()
        }
        .onReceive(retry) { _ in
            if head.state == .notFound && ble.connected { head.search() }
        }
    }

    private func bluetoothOnly(_ text: String) -> some View {
        NavigationView {
            BluetoothRemoteView(banner: text, onRetryWifi: { head.search() })
                .navigationTitle("Bluetooth")
        }
        .navigationViewStyle(.stack)
    }
}

struct SearchingView: View {
    var body: some View {
        VStack(spacing: 16) {
            CatPicture(size: 140)
            ProgressView()
            Text("Looking for your head…")
                .foregroundColor(.ppDim)
        }
        .padding()
    }
}

struct NotFoundView: View {
    @EnvironmentObject var head: HeadFinder
    @State private var address = ""
    @State private var showBluetooth = false

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                HStack {
                    Spacer()
                    CatPicture(glup: true, size: 170)
                    Spacer()
                }
                .padding(.top, 24)
                Text("Can't find your head")
                    .font(.title.bold())

                Card(title: "Things to check") {
                    tip(1, "Turn the head on and give the Pi about 30 seconds to start.")
                    tip(2, "Join the same Wi-Fi as the Pi, or its own hotspot called \"ProtoPanda\" in Settings → Wi-Fi.")
                    tip(3, "If iPhone asked to find devices on your local network, allow it (Settings → ProtoPanda → Local Network).")
                }

                Button(action: { head.search() }) {
                    Text("Try again")
                        .fontWeight(.semibold)
                        .frame(maxWidth: .infinity, minHeight: 48)
                        .background(Color.ppAccent)
                        .foregroundColor(.ppOnAccent)
                        .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                }
                .buttonStyle(PressStyle())

                Card(title: "Or type the Pi's address") {
                    HStack {
                        TextField("proto.local or 192.168.1.50", text: $address)
                            .keyboardType(.URL)
                            .textInputAutocapitalization(.never)
                            .disableAutocorrection(true)
                            .submitLabel(.go)
                            .onSubmit(connect)
                            .textFieldStyle(.roundedBorder)
                        Button("Connect", action: connect)
                            .buttonStyle(.bordered)
                            .disabled(address.trimmingCharacters(in: .whitespaces).isEmpty)
                    }
                    Text("Tried: " + head.candidates.joined(separator: ", "))
                        .font(.caption)
                        .foregroundColor(.ppDim)
                }

                Card(title: "No Wi-Fi?") {
                    Button(action: { showBluetooth = true }) {
                        Label("Control the head over Bluetooth", systemImage: "dot.radiowaves.left.and.right")
                    }
                    Text("The phone talks to the head directly when it's within about 10 m.")
                        .font(.caption)
                        .foregroundColor(.ppDim)
                }
            }
            .padding(20)
        }
        .onAppear { address = head.customHost }
        .sheet(isPresented: $showBluetooth) {
            NavigationView {
                BluetoothRemoteView().navigationTitle("Bluetooth")
                    .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { showBluetooth = false } } }
            }
            .navigationViewStyle(.stack)
        }
    }

    private func connect() {
        head.useCustomHost(address)
    }

    private func tip(_ n: Int, _ text: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Text("\(n).").font(.subheadline.weight(.semibold)).foregroundColor(.ppDim)
            Text(text).font(.subheadline)
        }
    }
}
