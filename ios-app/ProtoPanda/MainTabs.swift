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
            screen("Remote", RemoteView()).tabItem { Label("Remote", systemImage: "hand.tap") }.tag("remote")
            screen("Live", LiveView()).tabItem { Label("Live", systemImage: "paintbrush") }.tag("live")
            GamesTab(base: base).tabItem { Label("Games", systemImage: "gamecontroller") }.tag("games")
            screen("More", MoreView(base: base)).tabItem { Label("More", systemImage: "ellipsis.circle") }.tag("more")
        }
        .tint(.ppTint)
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
                            Image(systemName: store.online ? "wifi" : "wifi.exclamationmark")
                                .foregroundColor(store.online ? .ppTint : .orange)
                                .accessibilityLabel(store.online ? "Connected" : "Not connected")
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
                HStack(spacing: 14) {
                    CatPicture(size: 56)
                    VStack(alignment: .leading, spacing: 2) {
                        Text("ProtoPanda").font(.headline)
                        Text(store.online ? "Connected to \(base.host ?? "the head")" : "Not connected")
                            .font(.subheadline).foregroundColor(.ppDim)
                    }
                }
                .padding(.vertical, 4)
            }
            Section {
                NavigationLink(destination: ConvertView().background(Color.ppBackground.ignoresSafeArea()).navigationTitle("Convert media")) {
                    Label("Convert media", systemImage: "photo")
                }
                NavigationLink(destination: UpdateView().background(Color.ppBackground.ignoresSafeArea()).navigationTitle("Updates")) {
                    Label("Updates", systemImage: "arrow.down.circle")
                }
                NavigationLink(destination: BluetoothRemoteView().navigationTitle("Bluetooth")) {
                    Label("Bluetooth remote", systemImage: "antenna.radiowaves.left.and.right")
                }
                NavigationLink(destination: HeadWebView(base: base, path: "/", onLost: { head.search() }, onSearch: { head.search() },
                                                        onChangeAddress: { head.state = .notFound })
                        .navigationTitle("All controls").navigationBarTitleDisplayMode(.inline)) {
                    Label("All controls", systemImage: "slider.horizontal.3")
                }
            } footer: {
                Text("Bluetooth works without Wi-Fi. All controls is the Pi's own page: media library, radio, lights and more.")
            }
            Section {
                LayoutPicker()
                    .padding(.vertical, 4)
            } header: {
                Text("Panels")
            }
            Section {
                Text("Say \"Random face on ProtoPanda\" or \"Change expression on ProtoPanda\". The Shortcuts app also has Set Expression, Set Head Brightness, Show Text on Head and Back to the Face, for automations like an NFC tag.")
                    .font(.footnote).foregroundColor(.ppDim)
            } header: {
                Text("Siri & Shortcuts")
            }
            Section {
                HStack { Text("Address"); Spacer(); Text(base.host ?? "").foregroundColor(.ppDim) }
                HStack { Text("Firmware"); Spacer(); Text(store.firmware).foregroundColor(.ppDim) }
                Button("Find the head again") { head.search() }
                Button("Use a different address") { head.state = .notFound }
            } header: {
                Text("Head")
            }
        }
        .listStyle(.insetGrouped)
        .ppListBackground()
    }
}
