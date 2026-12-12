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
            screen("Live", LiveView()).tabItem { Label("Live", systemImage: "dot.radiowaves.left.and.right") }.tag("live")
            screen("Convert", ConvertView()).tabItem { Label("Convert", systemImage: "wand.and.stars") }.tag("convert")
            screen("Remote", RemoteView()).tabItem { Label("Remote", systemImage: "gamecontroller") }.tag("remote")
            HeadWebView(base: base, path: "/",
                        onLost: { head.search() },
                        onSearch: { head.search() },
                        onChangeAddress: { head.state = .notFound })
                .background(Color.ppBackground)
                .tabItem { Label("All", systemImage: "slider.horizontal.3") }.tag("all")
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
