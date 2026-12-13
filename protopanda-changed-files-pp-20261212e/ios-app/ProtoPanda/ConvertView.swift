import AVFoundation
import ImageIO
import PhotosUI
import SwiftUI
import UniformTypeIdentifiers

/// Converts GIFs, photos and videos into 64x32 animations on the phone, so the upload is tiny
/// (a few hundred KB instead of a 50 MB video) and the Pi has nothing heavy left to do.
struct ConvertView: View {
    @EnvironmentObject var store: HeadStore
    @StateObject private var job = ConvertJob()
    @StateObject private var sender = LiveSenderBox()
    @State private var picking = false
    @State private var name = ""
    @State private var uploaded: String?
    @State private var streaming = false
    @State private var streamTask: Task<Void, Never>?

    var body: some View {
        ScrollView {
            VStack(spacing: 12) {
                Card {
                    Button { picking = true } label: {
                        Label(job.source == nil ? "Pick a GIF, photo or video" : "Pick another", systemImage: "photo.on.rectangle.angled")
                            .font(.body.weight(.semibold))
                            .frame(maxWidth: .infinity, minHeight: 50)
                            .background(LinearGradient(colors: [.ppAccent, Color(red: 0.47, green: 0.65, blue: 1)], startPoint: .leading, endPoint: .trailing))
                            .foregroundColor(.black)
                            .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                    }
                    .disabled(job.working)
                    Text("Everything is converted on this phone: resized to 64×32, colours boosted, trimmed, and made into a small GIF.")
                        .font(.caption).foregroundColor(.ppDim)
                }

                if job.source != nil || job.working {
                    Card(title: "Preview") {
                        AnimatedPanel(frames: job.frames, delays: job.delays)
                        if job.working {
                            ProgressView(value: job.progress) { Text(job.stage).font(.caption).foregroundColor(.ppDim) }.tint(.ppAccent)
                        } else if !job.frames.isEmpty {
                            Text("\(job.frames.count) frames · \(String(format: "%.1f", job.duration)) s · GIF \(job.gifSize / 1024) KB")
                                .font(.caption).foregroundColor(.ppDim)
                        }
                        if let e = job.error { Text(e).font(.caption).foregroundColor(.orange) }
                    }
                    Card(title: "Look") {
                        Picker("Fit", selection: $job.fit) { ForEach(FitMode.allCases) { Text($0.rawValue).tag($0) } }.pickerStyle(.segmented)
                        Toggle("Boost colours", isOn: $job.enhance).font(.subheadline).tint(.ppAccent)
                        Toggle("Cut out people (on-phone AI)", isOn: $job.cutout).font(.subheadline).tint(.ppAccent)
                        if job.isVideo {
                            HStack {
                                Text("Frames/s").font(.subheadline).foregroundColor(.ppDim)
                                Picker("FPS", selection: $job.fps) { Text("8").tag(8.0); Text("12").tag(12.0); Text("15").tag(15.0); Text("20").tag(20.0) }.pickerStyle(.segmented)
                            }
                            HStack {
                                Text("Length").font(.subheadline).foregroundColor(.ppDim)
                                Picker("Seconds", selection: $job.seconds) { Text("3 s").tag(3.0); Text("6 s").tag(6.0); Text("10 s").tag(10.0); Text("15 s").tag(15.0) }.pickerStyle(.segmented)
                            }
                            if job.videoLength > 1 {
                                HStack {
                                    Text("Start").font(.subheadline).foregroundColor(.ppDim)
                                    Slider(value: $job.start, in: 0...max(0.1, job.videoLength - 0.5)).tint(.ppAccent)
                                    Text(String(format: "%.1fs", job.start)).font(.caption.monospacedDigit()).foregroundColor(.ppDim)
                                }
                            }
                        }
                        TapButton(action: { await job.run() }) { Label("Apply", systemImage: "arrow.triangle.2.circlepath") }
                            .disabled(job.working)
                    }
                    Card(title: "Send") {
                        TextField("Name", text: $name)
                            .textInputAutocapitalization(.never)
                            .padding(12).background(Color.black.opacity(0.3)).clipShape(RoundedRectangle(cornerRadius: 12))
                        HStack(spacing: 8) {
                            TapButton(selected: streaming, action: { toggleStream() }) {
                                Label(streaming ? "Stop" : "Show live", systemImage: streaming ? "stop.fill" : "dot.radiowaves.left.and.right")
                            }
                            TapButton(prominent: true, action: upload) { Label("Add to library", systemImage: "square.and.arrow.up") }
                        }
                        .disabled(job.frames.isEmpty || job.working)
                        if let u = uploaded {
                            HStack(spacing: 8) {
                                TapButton(action: { await mpost("play", ["name": u, "fit": "stretch"]) }) { Label("Play on head", systemImage: "play.fill") }
                                TapButton(action: {
                                    let r = await store.api.post("/api/media/save", ["name": u, "fit": "stretch"], timeout: 15)
                                    store.report(r)
                                    if r.ok { store.show("Copying onto the head…") }
                                }) { Label("Save to head", systemImage: "externaldrive") }
                            }
                            Text("Save to head keeps it on the head's card, so it plays with the Pi off.").font(.caption).foregroundColor(.ppDim)
                        }
                    }
                }
            }
            .padding(.horizontal, 14).padding(.bottom, 20)
        }
        .sheet(isPresented: $picking) {
            MediaPicker { item in
                uploaded = nil
                Task {
                    if let n = await job.load(item) { name = n }
                    await job.run()
                }
            }
            .ignoresSafeArea()
        }
        .onAppear { sender.attach(store.api) }
        .onDisappear { stopStream() }
    }

    private func mpost(_ path: String, _ body: [String: Any]) async {
        let r = await store.api.post("/api/media/" + path, body, timeout: 15)
        store.report(r)
    }

    private func upload() async {
        guard let gif = job.gif else { return }
        var n = name.trimmingCharacters(in: .whitespacesAndNewlines)
        if n.isEmpty { n = "clip" }
        n = n.replacingOccurrences(of: "/", with: "-")
        if !n.lowercased().hasSuffix(".gif") { n += ".gif" }
        let q = n.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? "clip.gif"
        let r = await store.api.postData("/api/media/upload?name=\(q)", gif, contentType: "image/gif")
        if r.ok {
            uploaded = (r.json["name"] as? String) ?? n
            Haptics.success()
            store.show("Added \(uploaded ?? n) to the library")
        } else {
            store.report(r)
        }
    }

    private func toggleStream() {
        if streaming { stopStream(); return }
        guard let live = sender.live, !job.frames.isEmpty else { return }
        streaming = true
        live.begin()
        let frames = job.frames, delays = job.delays
        streamTask = Task {
            var i = 0
            while !Task.isCancelled {
                live.send(frames[i])
                let d = i < delays.count ? delays[i] : 0.1
                try? await Task.sleep(nanoseconds: UInt64(max(0.03, d) * 1_000_000_000))
                i = (i + 1) % frames.count
            }
        }
    }

    private func stopStream() {
        guard streaming else { return }
        streaming = false
        streamTask?.cancel()
        sender.live?.end()
        Task { await store.api.post("/api/media/stop", [:], key: "live-stop") }
    }
}

/// Plays converted frames in a loop.
struct AnimatedPanel: View {
    let frames: [[UInt8]]
    let delays: [Double]
    var body: some View {
        TimelineView(.animation) { ctx in
            PanelPreview(rgb: frame(at: ctx.date))
        }
    }
    private func frame(at date: Date) -> [UInt8] {
        guard !frames.isEmpty else { return FrameKit.blank() }
        let total = delays.prefix(frames.count).reduce(0, +)
        guard total > 0 else { return frames[0] }
        var t = date.timeIntervalSinceReferenceDate.truncatingRemainder(dividingBy: total)
        for (i, d) in delays.prefix(frames.count).enumerated() {
            if t < d { return frames[i] }
            t -= d
        }
        return frames[frames.count - 1]
    }
}

// MARK: - the conversion itself

@MainActor
final class ConvertJob: ObservableObject {
    enum Source { case image(Data), video(URL) }
    @Published var source: Source?
    @Published var frames: [[UInt8]] = []
    @Published var delays: [Double] = []
    @Published var gif: Data?
    @Published var working = false
    @Published var progress = 0.0
    @Published var stage = ""
    @Published var error: String?
    @Published var fit: FitMode = .fit
    @Published var enhance = true
    @Published var cutout = false
    @Published var fps = 12.0
    @Published var seconds = 6.0
    @Published var start = 0.0
    @Published var videoLength = 0.0

    var isVideo: Bool { if case .video = source { return true } else { return false } }
    var duration: Double { delays.prefix(frames.count).reduce(0, +) }
    var gifSize: Int { gif?.count ?? 0 }

    /// Loads what was picked; returns a suggested name.
    func load(_ item: NSItemProvider) async -> String? {
        error = nil
        working = true
        stage = "Reading…"
        defer { working = false }
        let base = (item.suggestedName ?? "clip").replacingOccurrences(of: " ", with: "-")
        if item.hasItemConformingToTypeIdentifier(UTType.movie.identifier) {
            if let url = await Self.copyFile(item, type: .movie) {
                source = .video(url)
                start = 0
                videoLength = CMTimeGetSeconds(AVURLAsset(url: url).duration)
                return base
            }
        } else if item.hasItemConformingToTypeIdentifier(UTType.gif.identifier) {
            if let d = await Self.data(item, type: .gif) { source = .image(d); return base }
        } else if item.hasItemConformingToTypeIdentifier(UTType.image.identifier) {
            if let d = await Self.data(item, type: .image) { source = .image(d); return base }
        }
        error = "Couldn't read that file"
        return nil
    }

    func run() async {
        guard let src = source, !working else { return }
        working = true
        error = nil
        progress = 0
        stage = "Converting on the phone…"
        let fit = self.fit, enhance = self.enhance, cut = self.cutout, fps = self.fps, seconds = self.seconds, start = self.start
        let result: ([[UInt8]], [Double])
        switch src {
        case .image(let data):
            result = await Task.detached(priority: .userInitiated) { Self.convertImage(data, fit: fit, enhance: enhance, cutout: cut) }.value
        case .video(let url):
            result = await Self.convertVideo(url, fit: fit, enhance: enhance, cutout: cut, fps: fps, seconds: seconds, start: start) { p in
                Task { @MainActor in self.progress = p }
            }
        }
        frames = result.0
        delays = result.1
        stage = "Making the GIF…"
        let f = frames, d = delays
        gif = await Task.detached(priority: .userInitiated) { FrameKit.gif(f, delays: d) }.value
        if frames.isEmpty { error = "No pictures came out of that file" }
        progress = 1
        working = false
    }

    nonisolated static func convertImage(_ data: Data, fit: FitMode, enhance: Bool, cutout: Bool) -> ([[UInt8]], [Double]) {
        guard let src = CGImageSourceCreateWithData(data as CFData, nil) else { return ([], []) }
        let count = CGImageSourceGetCount(src)
        let maxFrames = 150
        let step = max(1, Int(ceil(Double(count) / Double(maxFrames))))
        var frames: [[UInt8]] = [], delays: [Double] = []
        var i = 0
        while i < count {
            let opts = [kCGImageSourceCreateThumbnailFromImageAlways: true, kCGImageSourceThumbnailMaxPixelSize: 512,
                        kCGImageSourceCreateThumbnailWithTransform: true] as CFDictionary
            if let cg = CGImageSourceCreateThumbnailAtIndex(src, i, opts) {
                frames.append(FrameKit.render(cutout ? FrameKit.cutOutPeople(cg) : cg, fit: fit, enhance: enhance))
                var d = 0.0
                for k in i..<min(count, i + step) { d += delay(src, k) }
                delays.append(count == 1 ? 1.0 : max(0.02, d))
            }
            i += step
        }
        return (frames, delays)
    }

    nonisolated static func delay(_ src: CGImageSource, _ i: Int) -> Double {
        guard let props = CGImageSourceCopyPropertiesAtIndex(src, i, nil) as? [CFString: Any] else { return 0.1 }
        for key in [kCGImagePropertyGIFDictionary, kCGImagePropertyPNGDictionary] {
            if let d = props[key] as? [CFString: Any] {
                let u = (d[kCGImagePropertyGIFUnclampedDelayTime] ?? d[kCGImagePropertyAPNGUnclampedDelayTime]) as? Double ?? 0
                let c = (d[kCGImagePropertyGIFDelayTime] ?? d[kCGImagePropertyAPNGDelayTime]) as? Double ?? 0
                let v = u > 0.011 ? u : c
                return v > 0.011 ? v : 0.1
            }
        }
        return 0.1
    }

    nonisolated static func convertVideo(_ url: URL, fit: FitMode, enhance: Bool, cutout: Bool, fps: Double, seconds: Double, start: Double,
                                         progress: @escaping (Double) -> Void) async -> ([[UInt8]], [Double]) {
        await Task.detached(priority: .userInitiated) { () -> ([[UInt8]], [Double]) in
            let asset = AVURLAsset(url: url)
            let length = CMTimeGetSeconds(asset.duration)
            guard length.isFinite, length > 0 else { return ([], []) }
            let gen = AVAssetImageGenerator(asset: asset)
            gen.appliesPreferredTrackTransform = true
            gen.maximumSize = CGSize(width: 320, height: 320)
            let tol = CMTime(seconds: 0.5 / fps, preferredTimescale: 600)
            gen.requestedTimeToleranceBefore = tol
            gen.requestedTimeToleranceAfter = tol
            let begin = min(max(0, start), max(0, length - 0.1))
            let end = min(length, begin + seconds)
            let n = max(1, Int((end - begin) * fps))
            var frames: [[UInt8]] = []
            for k in 0..<n {
                if Task.isCancelled { break }
                let t = CMTime(seconds: begin + Double(k) / fps, preferredTimescale: 600)
                if let cg = try? gen.copyCGImage(at: t, actualTime: nil) {
                    frames.append(FrameKit.render(cutout ? FrameKit.cutOutPeople(cg) : cg, fit: fit, enhance: enhance))
                }
                progress(Double(k + 1) / Double(n))
            }
            return (frames, Array(repeating: 1 / fps, count: frames.count))
        }.value
    }

    nonisolated static func data(_ item: NSItemProvider, type: UTType) async -> Data? {
        await withCheckedContinuation { cont in
            item.loadDataRepresentation(forTypeIdentifier: type.identifier) { data, _ in cont.resume(returning: data) }
        }
    }

    nonisolated static func copyFile(_ item: NSItemProvider, type: UTType) async -> URL? {
        await withCheckedContinuation { cont in
            item.loadFileRepresentation(forTypeIdentifier: type.identifier) { url, _ in
                guard let url = url else { return cont.resume(returning: nil) }
                let dest = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString + "." + url.pathExtension)
                do {
                    try FileManager.default.copyItem(at: url, to: dest)       // the original is deleted when this returns
                    cont.resume(returning: dest)
                } catch {
                    cont.resume(returning: nil)
                }
            }
        }
    }
}

/// The system Photos picker (no photo library permission needed).
struct MediaPicker: UIViewControllerRepresentable {
    let picked: (NSItemProvider) -> Void
    @Environment(\.dismiss) private var dismiss

    func makeUIViewController(context: Context) -> PHPickerViewController {
        var cfg = PHPickerConfiguration()
        cfg.filter = .any(of: [.images, .videos])
        cfg.selectionLimit = 1
        cfg.preferredAssetRepresentationMode = .current
        let vc = PHPickerViewController(configuration: cfg)
        vc.delegate = context.coordinator
        return vc
    }

    func updateUIViewController(_ vc: PHPickerViewController, context: Context) {}
    func makeCoordinator() -> Coordinator { Coordinator(self) }

    final class Coordinator: NSObject, PHPickerViewControllerDelegate {
        let parent: MediaPicker
        init(_ p: MediaPicker) { parent = p }
        func picker(_ picker: PHPickerViewController, didFinishPicking results: [PHPickerResult]) {
            parent.dismiss()
            if let item = results.first?.itemProvider { parent.picked(item) }
        }
    }
}
