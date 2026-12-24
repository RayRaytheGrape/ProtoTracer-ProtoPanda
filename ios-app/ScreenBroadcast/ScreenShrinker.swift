import CoreVideo
import ImageIO

/// One screen frame -> 64x32 RGB24, read straight from the video memory.
/// iOS stops a broadcast extension that uses more than about 50 MB, and Core Image goes over that with a
/// full-size screen. This only looks at 36 spots per panel pixel and needs next to no memory.
enum ScreenShrinker {
    static let width = 64
    static let height = 32
    private static let spots = 6               // per side; the 6.0 below is the same number

    static func shrink(_ buffer: CVPixelBuffer, orientation: CGImagePropertyOrientation) -> [UInt8]? {
        let format = CVPixelBufferGetPixelFormatType(buffer)
        let video = format == kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange
        let yuv = video || format == kCVPixelFormatType_420YpCbCr8BiPlanarFullRange
        guard yuv || format == kCVPixelFormatType_32BGRA else { return nil }
        guard CVPixelBufferLockBaseAddress(buffer, .readOnly) == kCVReturnSuccess else { return nil }
        defer { CVPixelBufferUnlockBaseAddress(buffer, .readOnly) }

        let bw = CVPixelBufferGetWidth(buffer)
        let bh = CVPixelBufferGetHeight(buffer)
        guard bw > 1, bh > 1 else { return nil }
        let turned = orientation == .left || orientation == .right || orientation == .leftMirrored || orientation == .rightMirrored
        let sw = Double(turned ? bh : bw)          // the screen as you see it
        let sh = Double(turned ? bw : bh)

        // Sideways: the whole screen, with black bars if needed. Upright: the middle, across the full width.
        let panel = Double(width) / Double(height)
        var cols = width
        var rows = height
        var part = 1.0                             // how much of the screen's height is shown
        if sw > sh {
            if sw / sh > panel {
                rows = max(1, Int(Double(width) * sh / sw + 0.5))
            } else {
                cols = max(1, Int(Double(height) * sw / sh + 0.5))
            }
        } else {
            part = min(1, sw / panel / sh)
        }
        let x0 = (width - cols) / 2
        let y0 = (height - rows) / 2

        let luma: UnsafePointer<UInt8>
        let chroma: UnsafePointer<UInt8>
        let lumaRow: Int
        let chromaRow: Int
        if yuv {
            guard let a = CVPixelBufferGetBaseAddressOfPlane(buffer, 0),
                  let b = CVPixelBufferGetBaseAddressOfPlane(buffer, 1) else { return nil }
            luma = UnsafePointer(a.assumingMemoryBound(to: UInt8.self))
            chroma = UnsafePointer(b.assumingMemoryBound(to: UInt8.self))
            lumaRow = CVPixelBufferGetBytesPerRowOfPlane(buffer, 0)
            chromaRow = CVPixelBufferGetBytesPerRowOfPlane(buffer, 1)
        } else {
            guard let a = CVPixelBufferGetBaseAddress(buffer) else { return nil }
            luma = UnsafePointer(a.assumingMemoryBound(to: UInt8.self))
            chroma = luma
            lumaRow = CVPixelBufferGetBytesPerRow(buffer)
            chromaRow = lumaRow
        }

        var out = [UInt8](repeating: 0, count: width * height * 3)
        let count = Double(spots * spots)
        for row in 0..<rows {
            for col in 0..<cols {
                var c0 = 0
                var c1 = 0
                var c2 = 0
                for j in 0..<spots {
                    let down: Double = Double(row) + (Double(j) + 0.5) / 6.0
                    let v: Double = (1.0 - part) / 2.0 + down / Double(rows) * part
                    for i in 0..<spots {
                        let across: Double = Double(col) + (Double(i) + 0.5) / 6.0
                        let u: Double = across / Double(cols)
                        var px = u
                        var py = v
                        switch orientation {
                        case .down, .downMirrored: px = 1 - u; py = 1 - v
                        case .right, .rightMirrored: px = v; py = 1 - u
                        case .left, .leftMirrored: px = 1 - v; py = u
                        default: break
                        }
                        let x = min(bw - 1, max(0, Int(px * Double(bw))))
                        let y = min(bh - 1, max(0, Int(py * Double(bh))))
                        if yuv {
                            let c = (y / 2) * chromaRow + (x / 2) * 2
                            c0 += Int(luma[y * lumaRow + x])
                            c1 += Int(chroma[c])
                            c2 += Int(chroma[c + 1])
                        } else {
                            let p = y * lumaRow + x * 4
                            c0 += Int(luma[p + 2])
                            c1 += Int(luma[p + 1])
                            c2 += Int(luma[p])
                        }
                    }
                }
                var r = Double(c0) / count
                var g = Double(c1) / count
                var b = Double(c2) / count
                if yuv {
                    var light = r
                    let cb = g - 128
                    let cr = b - 128
                    if video { light = (light - 16) * 1.164 }
                    let k = video ? 1.138 : 1.0
                    let lessGreen: Double = 0.187 * cb + 0.468 * cr
                    r = light + 1.575 * k * cr
                    g = light - k * lessGreen
                    b = light + 1.856 * k * cb
                }
                // a bit more colour and contrast suits the LEDs
                let gray: Double = 0.30 * r + 0.55 * g + 0.15 * b
                let at = ((y0 + row) * width + x0 + col) * 3
                out[at] = level(r, gray)
                out[at + 1] = level(g, gray)
                out[at + 2] = level(b, gray)
            }
        }
        return out
    }

    private static func level(_ value: Double, _ gray: Double) -> UInt8 {
        let colour = gray + (value - gray) * 1.4
        let v = (colour - 128) * 1.1 + 128
        if v < 8 { return 0 }
        return UInt8(min(255, v))
    }
}
