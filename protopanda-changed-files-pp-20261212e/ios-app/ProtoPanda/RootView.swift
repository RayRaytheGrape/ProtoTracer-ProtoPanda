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
                    bluetoothOnly("Looking for the Pi on Wi-Fi… Meanwhile the head is controlled over Bluetooth.")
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
        VStack(spacing: 18) {
            Image("Logo")
                .resizable()
                .interpolation(.none)
                .frame(width: 120, height: 120)
                .clipShape(RoundedRectangle(cornerRadius: 26, style: .continuous))
            ProgressView()
                .tint(.ppAccent)
            Text("Looking for your head…")
                .foregroundColor(.ppDim)
        }
    }
}

struct NotFoundView: View {
    @EnvironmentObject var head: HeadFinder
    @State private var address = ""
    @State private var showBluetooth = false

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                Image("Logo")
                    .resizable()
                    .interpolation(.none)
                    .frame(width: 84, height: 84)
                    .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
                    .padding(.top, 40)
                Text("Can't find your head")
                    .font(.largeTitle.bold())
                VStack(alignment: .leading, spacing: 10) {
                    tip("1.circle.fill", "Turn the head on and give the Pi about 30 seconds to start.")
                    tip("2.circle.fill", "Join the same Wi-Fi as the Pi, or its own hotspot called \"ProtoPanda\" in Settings → Wi-Fi.")
                    tip("3.circle.fill", "If iPhone asked to find devices on your local network, allow it (Settings → ProtoPanda → Local Network).")
                }
                .padding(14)
                .background(Color.ppCard)
                .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))

                Button(action: { head.search() }) {
                    Text("Try again")
                        .fontWeight(.semibold)
                        .frame(maxWidth: .infinity, minHeight: 50)
                }
                .buttonStyle(.borderedProminent)
                .tint(.ppAccent)
                .foregroundColor(.black)

                Text("Or type the Pi's address")
                    .font(.footnote)
                    .foregroundColor(.ppDim)
                    .padding(.top, 8)
                HStack {
                    TextField("proto.local or 192.168.1.50", text: $address)
                        .keyboardType(.URL)
                        .textInputAutocapitalization(.never)
                        .disableAutocorrection(true)
                        .submitLabel(.go)
                        .onSubmit(connect)
                        .padding(12)
                        .background(Color.ppCard)
                        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                    Button("Connect", action: connect)
                        .buttonStyle(.bordered)
                        .disabled(address.trimmingCharacters(in: .whitespaces).isEmpty)
                }
                Text("Tried: " + head.candidates.joined(separator: ", "))
                    .font(.caption)
                    .foregroundColor(.ppDim)

                Button(action: { showBluetooth = true }) {
                    Label("Control the head over Bluetooth", systemImage: "dot.radiowaves.left.and.right")
                        .frame(maxWidth: .infinity, minHeight: 46)
                }
                .buttonStyle(.bordered)
                .tint(.ppPurple)
                .padding(.top, 8)
                Text("No Wi-Fi needed: the phone talks to the head directly when it's within about 10 m.")
                    .font(.caption)
                    .foregroundColor(.ppDim)
            }
            .padding(20)
        }
        .onAppear { address = head.customHost }
        .sheet(isPresented: $showBluetooth) {
            NavigationView {
                BluetoothRemoteView().navigationTitle("Bluetooth")
                    .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { showBluetooth = false } } }
            }
        }
    }

    private func connect() {
        head.useCustomHost(address)
    }

    private func tip(_ icon: String, _ text: String) -> some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: icon).foregroundColor(.ppAccent)
            Text(text).font(.subheadline)
        }
    }
}
