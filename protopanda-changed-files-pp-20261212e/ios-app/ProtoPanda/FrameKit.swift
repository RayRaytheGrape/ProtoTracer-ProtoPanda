import CoreGraphics
import SwiftUI
import CoreImage
import ImageIO
import UIKit
import UniformTypeIdentifiers
import Vision

/// How a picture is squeezed into the 64x32 panels.
enum FitMode: String, CaseIterable, Identifiable {
    case fit = "Fit", fill = "Fill", stretch = "Stretch"
    var id: String { rawValue }
}

/// All the phone-side picture work: any image -> 64x32 RGB24 (6144 bytes, what the panels show),
/// colour boost, and back to images / GIF / PNG for previews and uploads.
enum FrameKit {
    static let width = 64
    static let height = 32
    static let byteCount = width * height * 3
    static let ci = CIContext(options: [.cacheIntermediates: false])

    static func blank() -> [UInt8] { [UInt8](repeating: 0, count: byteCount) }

    /// Colour boost that suits LED panels: more saturation, a touch of contrast.
    static func enhanced(_ image: CIImage) -> CIImage {
        image.applyingFilter("CIColorControls", parameters: [
            kCIInputSaturationKey: 1.4, kCIInputContrastKey: 1.1, kCIInputBrightnessKey: 0.0,
        ])
    }

    /// On-phone AI: keeps the people in a picture and blacks out everything else (Vision, iOS 15+).
    static func cutOutPeople(_ image: CIImage, pixels: CVPixelBuffer? = nil, quality: VNGeneratePersonSegmentationRequest.QualityLevel = .balanced) -> CIImage {
        let req = VNGeneratePersonSegmentationRequest()
        req.qualityLevel = quality
        req.outputPixelFormat = kCVPixelFormatType_OneComponent8
        let handler = pixels.map { VNImageRequestHandler(cvPixelBuffer: $0, options: [:]) } ?? VNImageRequestHandler(ciImage: image, options: [:])
        guard (try? handler.perform([req])) != nil, let mask = req.results?.first?.pixelBuffer else { return image }
        var m = CIImage(cvPixelBuffer: mask)
        m = m.transformed(by: CGAffineTransform(scaleX: image.extent.width / m.extent.width, y: image.extent.height / m.extent.height))
            .transformed(by: CGAffineTransform(translationX: image.extent.minX, y: image.extent.minY))
        let black = CIImage(color: CIColor.black).cropped(to: image.extent)
        return image.applyingFilter("CIBlendWithMask", parameters: [kCIInputBackgroundImageKey: black, kCIInputMaskImageKey: m])
    }

    static func cutOutPeople(_ cg: CGImage) -> CGImage {
        let out = cutOutPeople(CIImage(cgImage: cg), quality: .accurate)
        return ci.createCGImage(out, from: out.extent) ?? cg
    }

    /// CIImage (camera frames, filters) -> 64x32. Scales down on the GPU first so it stays cheap at 20+ fps.
    static func render(_ image: CIImage, fit: FitMode, enhance: Bool) -> [UInt8] {
        var img = image
        if enhance { img = enhanced(img) }
        let ext = img.extent
        guard ext.width > 0, ext.height > 0, ext.width.isFinite else { return blank() }
        let s = min(1, CGFloat(height * 4) / ext.height)          // ~128 px tall is plenty for 32 rows
        img = img.transformed(by: CGAffineTransform(scaleX: s, y: s))
        guard let cg = ci.createCGImage(img, from: img.extent.integral) else { return blank() }
        return render(cg, fit: fit, enhance: false)
    }

    /// CGImage -> 64x32 RGB24.
    static func render(_ image: CGImage, fit: FitMode, enhance: Bool) -> [UInt8] {
        var src = image
        if enhance, let boosted = ci.createCGImage(enhanced(CIImage(cgImage: image)), from: CGRect(x: 0, y: 0, width: image.width, height: image.height)) {
            src = boosted
        }
        var rgba = [UInt8](repeating: 0, count: width * height * 4)
        let ok: Bool = rgba.withUnsafeMutableBytes { buf in
            guard let ctx = CGContext(data: buf.baseAddress, width: width, height: height, bitsPerComponent: 8,
                                      bytesPerRow: width * 4, space: CGColorSpaceCreateDeviceRGB(),
                                      bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return false }
            ctx.setFillColor(UIColor.black.cgColor)
            ctx.fill(CGRect(x: 0, y: 0, width: width, height: height))
            ctx.interpolationQuality = .high
            ctx.draw(src, in: rect(for: CGSize(width: src.width, height: src.height), fit: fit))
            return true
        }
        guard ok else { return blank() }
        var out = [UInt8](repeating: 0, count: byteCount)
        for i in 0..<(width * height) {
            out[i * 3] = rgba[i * 4]
            out[i * 3 + 1] = rgba[i * 4 + 1]
            out[i * 3 + 2] = rgba[i * 4 + 2]
        }
        return out
    }

    static func rect(for size: CGSize, fit: FitMode) -> CGRect {
        let w = CGFloat(width), h = CGFloat(height)
        guard size.width > 0, size.height > 0 else { return CGRect(x: 0, y: 0, width: w, height: h) }
        switch fit {
        case .stretch:
            return CGRect(x: 0, y: 0, width: w, height: h)
        case .fit, .fill:
            let s = fit == .fit ? min(w / size.width, h / size.height) : max(w / size.width, h / size.height)
            let dw = size.width * s, dh = size.height * s
            return CGRect(x: (w - dw) / 2, y: (h - dh) / 2, width: dw, height: dh)
        }
    }

    /// 64x32 RGB24 -> CGImage (previews, PNG/GIF export).
    static func image(_ rgb: [UInt8]) -> CGImage? {
        guard rgb.count == byteCount else { return nil }
        var rgba = [UInt8](repeating: 255, count: width * height * 4)
        for i in 0..<(width * height) {
            rgba[i * 4] = rgb[i * 3]
            rgba[i * 4 + 1] = rgb[i * 3 + 1]
            rgba[i * 4 + 2] = rgb[i * 3 + 2]
        }
        guard let provider = CGDataProvider(data: Data(rgba) as CFData) else { return nil }
        return CGImage(width: width, height: height, bitsPerComponent: 8, bitsPerPixel: 32, bytesPerRow: width * 4,
                       space: CGColorSpaceCreateDeviceRGB(),
                       bitmapInfo: CGBitmapInfo(rawValue: CGImageAlphaInfo.noneSkipLast.rawValue),
                       provider: provider, decode: nil, shouldInterpolate: false, intent: .defaultIntent)
    }

    static func png(_ rgb: [UInt8]) -> Data? {
        guard let cg = image(rgb) else { return nil }
        return UIImage(cgImage: cg).pngData()
    }

    /// Animated GIF of 64x32 frames (delays in seconds), looping forever.
    static func gif(_ frames: [[UInt8]], delays: [Double]) -> Data? {
        let data = NSMutableData()
        guard !frames.isEmpty,
              let dest = CGImageDestinationCreateWithData(data, UTType.gif.identifier as CFString, frames.count, nil) else { return nil }
        CGImageDestinationSetProperties(dest, [kCGImagePropertyGIFDictionary as String:
                                                [kCGImagePropertyGIFLoopCount as String: 0]] as CFDictionary)
        for (i, f) in frames.enumerated() {
            guard let cg = image(f) else { continue }
            let d = max(0.02, i < delays.count ? delays[i] : 0.1)
            CGImageDestinationAddImage(dest, cg, [kCGImagePropertyGIFDictionary as String:
                                                    [kCGImagePropertyGIFDelayTime as String: d,
                                                     kCGImagePropertyGIFUnclampedDelayTime as String: d]] as CFDictionary)
        }
        return CGImageDestinationFinalize(dest) ? data as Data : nil
    }
}

/// Shows a 64x32 frame scaled up with crisp pixels, like the panels.
struct PanelPreview: View {
    let rgb: [UInt8]
    var body: some View {
        Group {
            if let cg = FrameKit.image(rgb) {
                Image(decorative: cg, scale: 1).resizable().interpolation(.none)
            } else {
                Color.black
            }
        }
        .aspectRatio(2, contentMode: .fit)
        .background(Color.black)
        .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
    }
}

