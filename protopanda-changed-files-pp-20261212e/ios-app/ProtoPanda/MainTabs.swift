import SwiftUI

/// The app once the head is found: native screens, plus every other control from the Pi's page.
struct MainTabs: View {
    let base: URL
    @EnvironmentObject var head: HeadFinder
    @Environment(\.scenePhase) private var phase
    @StateObject private var store: HeadStore
    @StateObject private var motion = PhoneMotion()
    @AppStorage("tab") private var tab = "face"

    init(base: URL) {
        self.base = base
        _store = StateObject(wrappedValue: HeadStore(base: base))
    }

    var body: some View {
        TabView(selection: $tab) {
            screen("Face", FaceView()).tabItem { Label("Face", systemImage: "face.smiling") }.tag("face")
            screen("Remote", RemoteView()).tabItem { Label("Remote", systemImage: "hand.draw") }.tag("remote")
            screen("Live", LiveView()).tabItem { Label("Live", systemImage: "dot.radiowaves.left.and.right") }.tag("live")
            HeadWebView(base: base, path: "/app/games.html",
                        onLost: { head.search() }, onSearch: { head.search() }, onChangeAddress: { head.state = .notFound })
                .background(Color.ppBackground)
                .tabItem { Label("Games", systemImage: "gamecontroller") }.tag("games")
            screen("More", MoreView(base: base)).tabItem { Label("More", systemImage: "ellipsis.circle") }.tag("more")
        }
        .tint(.ppAccent)
        .environmentObject(store)
        .environmentObject(motion)
        .overlay(alignment: .bottom) {
            if let t = store.toast {
                Toast(text: t).padding(.bottom, 70).onTapGesture { store.toast = nil }
            }
        }
        .animation(.easeOut(duration: 0.2), value: store.toast)
        .onAppear { store.start() }
        .onDisappear { store.stop() }
        .onChange(of: phase) { p in
            if p == .active { Task { await store.refresh() } }
        }
    }

    private func screen<V: View>(_ title: String, _ content: V) -> some View {
        NavigationView {
            content
                .background(Color.ppBackground.ignoresSafeArea())
                .navigationTitle(title)
                .toolbar {
                    ToolbarItem(placement: .navigationBarTrailing) {
                        Menu {
                            Label(store.online ? "Connected to \(base.host ?? "")" : "Not connected", systemImage: store.online ? "wifi" : "wifi.slash")
                            Button { head.search() } label: { Label("Find the head again", systemImage: "arrow.clockwise") }
                            Button { head.state = .notFound } label: { Label("Use a different address", systemImage: "network") }
                        } label: {
                            Image(systemName: store.online ? "checkmark.circle.fill" : "exclamationmark.triangle.fill")
                                .foregroundColor(store.online ? .ppAccent : .orange)
                        }
                    }
                }
        }
        .navigationViewStyle(.stack)
    }
}

struct MoreView: View {
    let base: URL
    @EnvironmentObject var head: HeadFinder
    @EnvironmentObject var store: HeadStore

    var body: some View {
        List {
            Section {
                NavigationLink(destination: ConvertView().background(Color.ppBackground.ignoresSafeArea()).navigationTitle("Convert media")) {
                    Label("Convert media on the phone", systemImage: "wand.and.stars")
                }
                NavigationLink(destination: UpdateView().background(Color.ppBackground.ignoresSafeArea()).navigationTitle("Updates")) {
                    Label("Updates (head and app)", systemImage: "arrow.down.circle")
                }
                NavigationLink(destination: BluetoothRemoteView().navigationTitle("Bluetooth")) {
                    Label("Bluetooth remote (works without Wi-Fi)", systemImage: "dot.radiowaves.left.and.right")
                }
                NavigationLink(destination: HeadWebView(base: base, path: "/", onLost: { head.search() }, onSearch: { head.search() },
                                                        onChangeAddress: { head.state = .notFound })
                        .navigationTitle("All controls").navigationBarTitleDisplayMode(.inline)) {
                    Label("All controls (media library, radio, LEDs…)", systemImage: "slider.horizontal.3")
                }
            }
            Section("Siri & Shortcuts") {
                Text("Say \"Random face on ProtoPanda\" or \"Change expression on ProtoPanda\". In the Shortcuts app you'll also find Set Expression, Set Head Brightness, Show Text on Head and Back to the Face, for automations like an NFC tag.")
                    .font(.footnote).foregroundColor(.ppDim)
            }
            Section("Head") {
                HStack { Text("Address"); Spacer(); Text(base.host ?? "").foregroundColor(.ppDim) }
                HStack { Text("Firmware"); Spacer(); Text(store.firmware).foregroundColor(.ppDim) }
                Button("Find the head again") { head.search() }
                Button("Use a different address") { head.state = .notFound }
            }
        }
        .listStyle(.insetGrouped)
    }
}
