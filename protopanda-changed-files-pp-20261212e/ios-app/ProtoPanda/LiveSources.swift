import Accelerate
import AVFoundation
import CoreImage
import UIKit

// MARK: - Camera mirror

/// Front or back camera, turned into 64x32 frames on the phone (with optional effects).
final class CameraFeed: NSObject, ObservableObject, AVCaptureVideoDataOutputSampleBufferDelegate {
    enum Effect: String, CaseIterable, Identifiable {
        case none = "Normal", posterize = "Poster", comic = "Comic", edges = "Neon", thermal = "Thermal", xray = "X-ray"
        var id: String { rawValue }
    }

    @Published private(set) var frame = FrameKit.blank()
    @Published private(set) var running = false
    @Published private(set) var denied = false
    var front = true { didSet { if running { configure() } } }
    var fit: FitMode = .fill
    var enhance = true
    var effect: Effect = .none
    var cutout = false
    var onFrame: (([UInt8]) -> Void)?

    private let session = AVCaptureSession()
    private let queue = DispatchQueue(label: "protopanda.camera")
    private var lastFrame = Date.distantPast

    func start() {
        switch AVCaptureDevice.authorizationStatus(for: .video) {
        case .authorized:
            configure()
        case .notDetermined:
            AVCaptureDevice.requestAccess(for: .video) { ok in
                DispatchQueue.main.async { ok ? self.configure() : (self.denied = true) }
            }
        default:
            denied = true
        }
    }

    func stop() {
        queue.async { if self.session.isRunning { self.session.stopRunning() } }
        running = false
    }

    private func configure() {
        let wantFront = front
        queue.async {
            self.session.beginConfiguration()
            self.session.sessionPreset = .vga640x480
            self.session.inputs.forEach { self.session.removeInput($0) }
            self.session.outputs.forEach { self.session.removeOutput($0) }
            guard let device = AVCaptureDevice.default(.builtInWideAngleCamera, for: .video, position: wantFront ? .front : .back),
                  let input = try? AVCaptureDeviceInput(device: device), self.session.canAddInput(input) else {
                self.session.commitConfiguration()
                return
            }
            self.session.addInput(input)
            let out = AVCaptureVideoDataOutput()
            out.videoSettings = [kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA]
            out.alwaysDiscardsLateVideoFrames = true
            out.setSampleBufferDelegate(self, queue: self.queue)
            if self.session.canAddOutput(out) { self.session.addOutput(out) }
            self.session.commitConfiguration()
            if !self.session.isRunning { self.session.startRunning() }
            DispatchQueue.main.async { self.running = true }
        }
    }

    func captureOutput(_ output: AVCaptureOutput, didOutput sampleBuffer: CMSampleBuffer, from connection: AVCaptureConnection) {
        let now = Date()
        guard now.timeIntervalSince(lastFrame) > 1.0 / 24, let pixels = CMSampleBufferGetImageBuffer(sampleBuffer) else { return }
        lastFrame = now
        // sensor frames are landscape: turn them upright for a phone held in portrait (front camera mirrored)
        var base = CIImage(cvPixelBuffer: pixels)
        if cutout { base = FrameKit.cutOutPeople(base, pixels: pixels) }        // background removed on the phone
        var img = base.oriented(front ? .leftMirrored : .right)
        switch effect {
        case .none: break
        case .posterize: img = img.applyingFilter("CIColorPosterize", parameters: ["inputLevels": 5])
        case .comic: img = img.applyingFilter("CIComicEffect")
        case .edges: img = img.applyingFilter("CIEdges", parameters: [kCIInputIntensityKey: 4])
        case .thermal: img = img.applyingFilter("CIThermal")
        case .xray: img = img.applyingFilter("CIXRay")
        }
        let rgb = FrameKit.render(img, fit: fit, enhance: enhance)
        onFrame?(rgb)
        DispatchQueue.main.async { self.frame = rgb }
    }
}

// MARK: - Scrolling text (any iOS font, emoji)

final class TextScroller: ObservableObject {
    enum Font: String, CaseIterable, Identifiable {
        case bold = "Bold", rounded = "Rounded", mono = "Mono", serif = "Serif", condensed = "Narrow"
        var id: String { rawValue }
        func ui(_ size: CGFloat) -> UIFont {
            let base = UIFont.systemFont(ofSize: size, weight: .heavy)
            switch self {
            case .bold: return base
            case .rounded: return UIFont(descriptor: base.fontDescriptor.withDesign(.rounded) ?? base.fontDescriptor, size: size)
            case .mono: return UIFont.monospacedSystemFont(ofSize: size, weight: .bold)
            case .serif: return UIFont(descriptor: base.fontDescriptor.withDesign(.serif) ?? base.fontDescriptor, size: size)
            case .condensed: return UIFont(name: "AvenirNextCondensed-Heavy", size: size) ?? base
            }
        }
    }

    @Published private(set) var frame = FrameKit.blank()
    var onFrame: (([UInt8]) -> Void)?
    private var strip: CGImage?
    private var offset: CGFloat = 0
    private var timer: Timer?
    private var tick = 0
    var speed: Double = 30          // pixels per second
    var rainbow = false

    func set(text: String, font: Font, color: UIColor, size: CGFloat = 26) {
        let attrs: [NSAttributedString.Key: Any] = [.font: font.ui(size), .foregroundColor: rainbow ? UIColor.white : color]
        let str = NSAttributedString(string: text.isEmpty ? " " : text, attributes: attrs)
        let w = ceil(str.size().width) + 2
        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 1
        fmt.opaque = true
        let img = UIGraphicsImageRenderer(size: CGSize(width: w + 128, height: 32), format: fmt).image { ctx in
            UIColor.black.setFill()
            ctx.fill(CGRect(x: 0, y: 0, width: w + 128, height: 32))
            let h = str.size().height
            str.draw(at: CGPoint(x: 64, y: (32 - h) / 2))
        }
        strip = img.cgImage
        offset = 0
        render()
    }

    func start() {
        timer?.invalidate()
        timer = Timer.scheduledTimer(withTimeInterval: 1.0 / 30, repeats: true) { [weak self] _ in self?.step() }
    }

    func stop() {
        timer?.invalidate()
        timer = nil
    }

    private func step() {
        guard let s = strip else { return }
        offset += CGFloat(speed) / 30
        if offset > CGFloat(s.width - 64) { offset = 0 }
        tick += 1
        render()
    }

    private func render() {
        guard let s = strip, let crop = s.cropping(to: CGRect(x: Int(offset), y: 0, width: 64, height: 32)) else { return }
        var rgb = FrameKit.render(crop, fit: .stretch, enhance: false)
        if rainbow {
            for x in 0..<64 {
                let c = UIColor(hue: CGFloat((Double(x) * 4 + Double(tick) * 6).truncatingRemainder(dividingBy: 360)) / 360,
                                saturation: 1, brightness: 1, alpha: 1)
                var r: CGFloat = 0, g: CGFloat = 0, b: CGFloat = 0, a: CGFloat = 0
                c.getRed(&r, green: &g, blue: &b, alpha: &a)
                for y in 0..<32 {
                    let i = (y * 64 + x) * 3
                    let v = CGFloat(max(rgb[i], rgb[i + 1], rgb[i + 2])) / 255
                    rgb[i] = UInt8(r * v * 255); rgb[i + 1] = UInt8(g * v * 255); rgb[i + 2] = UInt8(b * v * 255)
                }
            }
        }
        onFrame?(rgb)
        frame = rgb
    }
}

// MARK: - Visualizer from the phone's microphone

final class MicVisualizer: ObservableObject {
    enum Style: String, CaseIterable, Identifiable {
        case bars = "Bars", mirror = "Mirror", wave = "Wave", pulse = "Pulse"
        var id: String { rawValue }
    }

    @Published private(set) var frame = FrameKit.blank()
    @Published private(set) var running = false
    @Published private(set) var denied = false
    var style: Style = .bars
    var sensitivity: Float = 1.0
    var onFrame: (([UInt8]) -> Void)?

    private let engine = AVAudioEngine()
    private let n = 1024
    private lazy var log2n = vDSP_Length(log2(Float(n)))
    private lazy var setup = vDSP_create_fftsetup(log2n, FFTRadix(kFFTRadix2))
    private lazy var window: [Float] = {
        var w = [Float](repeating: 0, count: n)
        vDSP_hann_window(&w, vDSP_Length(n), Int32(vDSP_HANN_NORM))
        return w
    }()
    private var bands = [Float](repeating: 0, count: 32)
    private var peaks = [Float](repeating: 0, count: 32)
    private var wave = [Float](repeating: 0, count: 64)
    private var tick = 0
    private var lastFrame = Date.distantPast

    deinit {
        if let s = setup { vDSP_destroy_fftsetup(s) }
    }

    func start() {
        AVAudioSession.sharedInstance().requestRecordPermission { ok in
            DispatchQueue.main.async {
                if ok { self.begin() } else { self.denied = true }
            }
        }
    }

    private func begin() {
        guard !running else { return }
        _ = setup
        _ = window
        do {
            let s = AVAudioSession.sharedInstance()
            try s.setCategory(.playAndRecord, mode: .default, options: [.mixWithOthers, .defaultToSpeaker, .allowBluetoothA2DP])
            try s.setActive(true)
            let input = engine.inputNode
            let format = input.outputFormat(forBus: 0)
            input.removeTap(onBus: 0)
            input.installTap(onBus: 0, bufferSize: AVAudioFrameCount(n), format: format) { [weak self] buffer, _ in
                self?.process(buffer)
            }
            try engine.start()
            running = true
        } catch {
            running = false
        }
    }

    func stop() {
        engine.inputNode.removeTap(onBus: 0)
        engine.stop()
        running = false
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
    }

    private func process(_ buffer: AVAudioPCMBuffer) {
        guard let ch = buffer.floatChannelData?[0], let setup = setup, Int(buffer.frameLength) >= n else { return }
        let now = Date()
        guard now.timeIntervalSince(lastFrame) > 1.0 / 30 else { return }
        lastFrame = now
        var samples = [Float](repeating: 0, count: n)
        vDSP_vmul(ch, 1, window, 1, &samples, 1, vDSP_Length(n))
        for i in 0..<64 { wave[i] = ch[i * n / 64] }

        var real = [Float](repeating: 0, count: n / 2), imag = [Float](repeating: 0, count: n / 2)
        var mags = [Float](repeating: 0, count: n / 2)
        real.withUnsafeMutableBufferPointer { rp in
            imag.withUnsafeMutableBufferPointer { ip in
                var split = DSPSplitComplex(realp: rp.baseAddress!, imagp: ip.baseAddress!)
                samples.withUnsafeBufferPointer { sp in
                    sp.baseAddress!.withMemoryRebound(to: DSPComplex.self, capacity: n / 2) {
                        vDSP_ctoz($0, 2, &split, 1, vDSP_Length(n / 2))
                    }
                }
                vDSP_fft_zrip(setup, &split, 1, log2n, FFTDirection(FFT_FORWARD))
                vDSP_zvmags(&split, 1, &mags, 1, vDSP_Length(n / 2))
            }
        }
        // 32 bands, spaced like hearing (log), roughly 60 Hz .. 12 kHz at 48 kHz
        let half = n / 2
        for b in 0..<32 {
            let lo = Int(pow(Float(half) / 2, Float(b) / 32) * 1.5), hi = max(lo + 1, Int(pow(Float(half) / 2, Float(b + 1) / 32) * 1.5))
            var sum: Float = 0
            for k in min(lo, half - 1)..<min(hi, half) { sum += mags[k] }
            let db = 10 * log10(sum / Float(max(1, hi - lo)) + 1e-9)
            let v = max(0, min(1, (db + 25) / 45 * sensitivity))
            bands[b] = v > bands[b] ? v : bands[b] * 0.82 + v * 0.18
            peaks[b] = max(bands[b], peaks[b] - 0.025)
        }
        tick += 1
        let rgb = draw()
        onFrame?(rgb)
        DispatchQueue.main.async { self.frame = rgb }
    }

    private func color(_ t: Float, _ v: Float = 1) -> (UInt8, UInt8, UInt8) {
        let c = UIColor(hue: CGFloat(t), saturation: 1, brightness: CGFloat(v), alpha: 1)
        var r: CGFloat = 0, g: CGFloat = 0, b: CGFloat = 0, a: CGFloat = 0
        c.getRed(&r, green: &g, blue: &b, alpha: &a)
        return (UInt8(r * 255), UInt8(g * 255), UInt8(b * 255))
    }

    private func draw() -> [UInt8] {
        var px = FrameKit.blank()
        func set(_ x: Int, _ y: Int, _ c: (UInt8, UInt8, UInt8)) {
            guard x >= 0, x < 64, y >= 0, y < 32 else { return }
            let i = (y * 64 + x) * 3
            px[i] = c.0; px[i + 1] = c.1; px[i + 2] = c.2
        }
        switch style {
        case .bars, .mirror:
            for b in 0..<32 {
                let h = Int(bands[b] * 32), pk = Int(peaks[b] * 31)
                for y in 0..<h {
                    let c = color(0.66 - Float(y) / 32 * 0.66)
                    if style == .bars {
                        set(b * 2, 31 - y, c); set(b * 2 + 1, 31 - y, c)
                    } else {
                        let yy = y / 2
                        set(b * 2, 16 + yy, c); set(b * 2 + 1, 16 + yy, c); set(b * 2, 15 - yy, c); set(b * 2 + 1, 15 - yy, c)
                    }
                }
                if style == .bars { set(b * 2, 31 - pk, (255, 255, 255)); set(b * 2 + 1, 31 - pk, (255, 255, 255)) }
            }
        case .wave:
            var prev = 16
            for x in 0..<64 {
                let y = max(0, min(31, 16 - Int(wave[x] * 60 * sensitivity)))
                let c = color(Float((x + tick) % 64) / 64)
                for yy in min(prev, y)...max(prev, y) { set(x, yy, c) }
                prev = y
            }
        case .pulse:
            let level = bands.prefix(10).reduce(0, +) / 10
            let r = level * 34
            let hue = Float(tick % 360) / 360
            for y in 0..<32 {
                for x in 0..<64 {
                    let d = ((Float(x) - 31.5) * (Float(x) - 31.5) / 4 + (Float(y) - 15.5) * (Float(y) - 15.5)).squareRoot()
                    if d < r { set(x, y, color((hue + d / 60).truncatingRemainder(dividingBy: 1), max(0.15, 1 - d / max(r, 1) * 0.8))) }
                }
            }
        }
        return px
    }
}
