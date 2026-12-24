import SwiftUI
import UIKit
import UniformTypeIdentifiers

/// The Games tab: games that run on the Pi (native screen), and the mini games page (ESP and phone games).
struct GamesTab: View {
    let base: URL
    @EnvironmentObject var head: HeadFinder
    @AppStorage("gamesSection") private var section = "pi"

    var body: some View {
        NavigationView {
            Group {
                if section == "pi" {
                    PiGamesView(controllers: GameControllers.shared)
                } else {
                    HeadWebView(base: base, path: "/app/games.html",
                                onLost: { head.search() }, onSearch: { head.search() }, onChangeAddress: { head.state = .notFound })
                        .background(Color.ppBackground.ignoresSafeArea())
                }
            }
            .navigationTitle("Games")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .principal) {
                    Picker("Games", selection: $section) {
                        Text("Pi games").tag("pi")
                        Text("Mini games").tag("mini")
                    }
                    .pickerStyle(.segmented)
                    .frame(width: 220)
                }
            }
        }
        .navigationViewStyle(.stack)
    }
}

/// Library of games on the Pi: play, add your own, delete, picture size, systems, controllers.
struct PiGamesView: View {
    @EnvironmentObject var store: HeadStore
    @ObservedObject var controllers: GameControllers
    @StateObject private var model = PiGamesModel()
    @State private var picking = false
    @State private var playing = false
    @State private var headPlaying = false

    var body: some View {
        List {
            switch model.phase {
            case .loading:
                Section {
                    HStack(spacing: 10) {
                        ProgressView()
                        Text("Loading games…").foregroundColor(.ppDim)
                    }
                }
            case .notUpdated:
                Section {
                    message(title: "The Pi doesn't have games yet",
                            text: "Update the head (More → Updates) to play games on the visor.")
                }
            case .offline:
                Section {
                    message(title: "Can't reach the Pi", text: "Check the phone is on the head's Wi-Fi, then try again.")
                    Button("Try again") { Task { await model.load() } }
                }
            case .ready:
                readySections
            }
        }
        .listStyle(.insetGrouped)
        .ppListBackground()
        .refreshable { await model.load() }
        .toolbar {
            ToolbarItem(placement: .navigationBarTrailing) {
                Button { picking = true } label: { Image(systemName: "plus") }
                    .accessibilityLabel("Add a game")
                    .disabled(model.phase != .ready || model.uploading != nil)
            }
        }
        .sheet(isPresented: $picking) {
            FilePicker { url in
                picking = false
                Task { await model.upload(url) }
            }
            .ignoresSafeArea()
        }
        .fullScreenCover(isPresented: $playing) {
            PlayView(model: model, controllers: controllers).environmentObject(store)
        }
        .fullScreenCover(isPresented: $headPlaying, onDismiss: { model.takeControllers() }) {
            HeadPlayView().environmentObject(store)
        }
        .onAppear {
            model.attach(store)
            model.takeControllers()
            model.pad?.begin()
            Task { await model.load() }
        }
        .onDisappear { model.pad?.end() }
    }

    @ViewBuilder private var readySections: some View {
        if let run = PiRunning(json: store.piGame) {
            Section("Playing now") {
                VStack(alignment: .leading, spacing: 2) {
                    Text(run.name).font(.headline)
                    Text(runningDetail(run)).font(.caption).foregroundColor(.ppDim)
                }
                if !run.error.isEmpty {
                    Text(run.error).font(.subheadline).foregroundColor(.red)
                }
                Button { playing = true } label: { Label("Open the game pad", systemImage: "gamecontroller") }
                Button { Task { await model.pause() } } label: {
                    Label(run.paused ? "Resume" : "Pause", systemImage: run.paused ? "play" : "pause")
                }
                Button { Task { await model.reset() } } label: { Label("Restart", systemImage: "arrow.counterclockwise") }
                Button(role: .destructive) { Task { await model.stop() } } label: { Label("Stop", systemImage: "stop") }
            }
        }

        Section {
            if model.games.isEmpty {
                Text("No games yet. Add one with the + button.").foregroundColor(.ppDim)
            }
            ForEach(model.games) { g in
                Button {
                    Task { if await model.start(g) { playing = true } }
                } label: {
                    gameRow(g, isRunning: PiRunning(json: store.piGame)?.id == g.id)
                }
                .deleteDisabled(g.builtin)
            }
            .onDelete { rows in
                let gone = rows.map { model.games[$0] }
                Task { for g in gone { await model.delete(g) } }
            }
            if let name = model.uploading {
                HStack(spacing: 10) {
                    ProgressView()
                    Text("Sending \(name)…").font(.subheadline).lineLimit(1)
                }
            } else {
                Button { picking = true } label: { Label("Add a game", systemImage: "plus") }
            }
        } header: {
            Text("Library")
        } footer: {
            Text("Add your own ROM files, or a game pack .zip, up to 64 MB. Swipe left on a game to delete it.")
        }

        Section {
            ForEach(["snake", "breakout", "tetris", "slots"], id: \.self) { id in
                Button {
                    Task {
                        await store.send(["cmd": "game", "name": id])
                        headPlaying = true
                    }
                } label: {
                    HStack {
                        Text(id == "tetris" ? "Blocks" : id.capitalized).foregroundColor(.primary)
                        Spacer()
                        Image(systemName: "play.circle").font(.title2).foregroundColor(.ppTint)
                    }
                }
            }
        } header: {
            Text("On the head itself")
        } footer: {
            Text("These run on the head, no files needed.")
        }

        Section {
            Picker("Picture", selection: Binding(get: { model.view }, set: { v in Task { await model.setView(v) } })) {
                ForEach(model.viewChoices, id: \.self) { v in
                    Text(PiGamesModel.viewNames[v] ?? v).tag(v)
                }
            }
            .pickerStyle(.menu)
            if model.view == "near" || model.view == "close" {
                Toggle("Whole screen on the right panel", isOn: Binding(get: { model.map }, set: { on in Task { await model.setMap(on) } }))
            }
        } header: {
            Text("Picture on the visor")
        } footer: {
            Text("Follow keeps a big view on your character. Whole screen shows everything, small. The eye button on the game pad switches while you play.")
        }

        if !model.systems.isEmpty {
            Section {
                ForEach(model.systems) { s in
                    HStack(alignment: .top) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(s.name)
                            if !s.exts.isEmpty {
                                Text(s.exts.joined(separator: " ")).font(.caption).foregroundColor(.ppDim)
                            }
                            if !s.note.isEmpty {
                                Text(s.note).font(.caption).foregroundColor(.ppDim)
                            }
                        }
                        Spacer()
                        Text(s.ready ? "Ready" : "Not installed")
                            .font(.caption)
                            .foregroundColor(s.ready ? .green : .orange)
                    }
                }
            } header: {
                Text("Systems")
            } footer: {
                if !model.coresHint.isEmpty { Text(model.coresHint) }
            }
        }

        Section {
            if controllers.names.isEmpty {
                Text("Pair an Xbox, PlayStation or MFi controller in Settings → Bluetooth and it works here too.")
                    .font(.subheadline).foregroundColor(.ppDim)
            } else {
                ForEach(Array(controllers.names.enumerated()), id: \.offset) { _, name in
                    Label(name, systemImage: "gamecontroller")
                }
            }
        } header: {
            Text("Controllers")
        }
    }

    private func gameRow(_ g: PiGame, isRunning: Bool) -> some View {
        HStack(spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                Text(g.name).foregroundColor(.primary).lineLimit(1)
                Text(gameDetail(g)).font(.caption).foregroundColor(.ppDim).lineLimit(1)
            }
            Spacer()
            Image(systemName: isRunning ? "play.circle.fill" : "play.circle")
                .font(.title2)
                .foregroundColor(.ppTint)
        }
    }

    private func gameDetail(_ g: PiGame) -> String {
        var parts = [model.systemName(g.system)]
        if g.kind == "pack" { parts.append("pack") }
        if g.size > 0 { parts.append(ByteCountFormatter.string(fromByteCount: Int64(g.size), countStyle: .file)) }
        if g.builtin { parts.append("built in") }
        return parts.joined(separator: " · ")
    }

    private func runningDetail(_ r: PiRunning) -> String {
        var parts: [String] = []
        if !r.system.isEmpty { parts.append(model.systemName(r.system)) }
        if r.paused { parts.append("paused") } else if r.fps > 0 { parts.append("\(Int(r.fps.rounded())) fps") }
        return parts.joined(separator: " · ")
    }

    private func message(title: String, text: String) -> some View {
        VStack(spacing: 10) {
            CatPicture(glup: true, size: 140)
            Text(title).font(.headline)
            Text(text).font(.subheadline).foregroundColor(.ppDim).multilineTextAlignment(.center)
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 8)
    }
}

/// Full screen game pad while a game runs on the Pi.
struct PlayView: View {
    @ObservedObject var model: PiGamesModel
    @ObservedObject var controllers: GameControllers
    @EnvironmentObject var store: HeadStore
    @Environment(\.dismiss) private var dismiss

    private var running: PiRunning? { PiRunning(json: store.piGame) }

    var body: some View {
        PadScreen(changed: { mask in model.pad?.set(mask, from: .touch) }) {
            PadBarButton(icon: "chevron.down", name: "Close") { dismiss() }
            VStack(alignment: .leading, spacing: 1) {
                Text(running?.name ?? "No game running").font(.headline).lineLimit(1)
                Text(subtitle).font(.caption).foregroundColor(.ppDim).lineLimit(1)
            }
            Spacer(minLength: 0)
            if let r = running {
                if model.canFollow && r.system != "pack" {
                    PadBarButton(icon: "eye", name: "Change the view") { Task { await model.nextView() } }
                }
                PadBarButton(icon: r.paused ? "play.fill" : "pause.fill", name: r.paused ? "Resume" : "Pause") {
                    Task { await model.pause() }
                }
                PadBarButton(icon: "stop.fill", name: "Stop") {
                    Task { if await model.stop() { dismiss() } }
                }
            }
        } info: {
            info
        }
        .onAppear { model.pad?.begin() }
        .onDisappear {
            model.pad?.set(0, from: .touch)
            model.pad?.end()
        }
    }

    private var info: some View {
        VStack(alignment: .leading, spacing: 6) {
            if let r = running, !r.error.isEmpty {
                Text(r.error).font(.subheadline).foregroundColor(.red)
            }
            if controllers.names.isEmpty {
                Text("Turn the phone sideways for a wider pad. The button at the top right changes its size and height.")
                    .font(.caption).foregroundColor(.ppDim)
            } else {
                Label(controllers.names.joined(separator: ", "), systemImage: "gamecontroller")
                    .font(.caption).foregroundColor(.ppDim)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private var subtitle: String {
        guard let r = running else { return "Pick a game in the library" }
        var parts: [String] = []
        if !r.system.isEmpty { parts.append(model.systemName(r.system)) }
        if model.canFollow && r.system != "pack" { parts.append(PiGamesModel.viewNames[model.view] ?? model.view) }
        if r.paused { parts.append("paused") } else if r.fps > 0 { parts.append("\(Int(r.fps.rounded())) fps") }
        if !controllers.names.isEmpty { parts.append("controller connected") }
        return parts.joined(separator: " · ")
    }
}

/// Files picker for any kind of file (ROMs have all sorts of extensions). Gives back a copy the app can read.
struct FilePicker: UIViewControllerRepresentable {
    let picked: (URL) -> Void

    func makeUIViewController(context: Context) -> UIDocumentPickerViewController {
        let vc = UIDocumentPickerViewController(forOpeningContentTypes: [UTType.item], asCopy: true)
        vc.allowsMultipleSelection = false
        vc.delegate = context.coordinator
        return vc
    }

    func updateUIViewController(_ vc: UIDocumentPickerViewController, context: Context) {
        context.coordinator.picked = picked
    }

    func makeCoordinator() -> Coordinator { Coordinator(picked) }

    final class Coordinator: NSObject, UIDocumentPickerDelegate {
        var picked: (URL) -> Void
        init(_ picked: @escaping (URL) -> Void) { self.picked = picked }

        func documentPicker(_ controller: UIDocumentPickerViewController, didPickDocumentsAt urls: [URL]) {
            if let u = urls.first { picked(u) }
        }
    }
}
