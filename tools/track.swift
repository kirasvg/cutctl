import CoreImage
import Foundation
import ImageIO
import Vision

// track --box x,y,w,h | --point x,y  [--masks OUTDIR]  IMAGE...
// Follows one thing through consecutive images. Boxes are fractions, (0,0) top-left.
// One JSON line per image: {"box":[x,y,w,h],"confidence":c}; with --masks, a same-size grey PNG each.

struct Failure: Error, CustomStringConvertible { let description: String }

func numbers(_ text: String, _ count: Int) throws -> [Double] {
    let v = text.split(separator: ",").compactMap { Double($0) }
    guard v.count == count, v.allSatisfy({ $0.isFinite }) else { throw Failure(description: "Expected \(count) numbers: \(text)") }
    return v
}
func load(_ path: String) throws -> CGImage {
    guard let s = CGImageSourceCreateWithURL(URL(fileURLWithPath: path) as CFURL, nil),
          let i = CGImageSourceCreateImageAtIndex(s, 0, nil) else { throw Failure(description: "Cannot decode \(path)") }
    return i
}
func flipped(_ r: CGRect) -> CGRect { CGRect(x: r.minX, y: 1 - r.maxY, width: r.width, height: r.height) }

@available(macOS 14.0, *)
final class Foreground {
    let context = CIContext(options: [.cacheIntermediates: false])
    let handler: VNImageRequestHandler
    let result: VNInstanceMaskObservation?
    let labels: [UInt8]
    let w: Int, h: Int

    init(_ image: CGImage) throws {
        handler = VNImageRequestHandler(cgImage: image, options: [:])
        let request = VNGenerateForegroundInstanceMaskRequest()
        try handler.perform([request])
        result = request.results?.first
        guard let m = result?.instanceMask else { labels = []; w = 0; h = 0; return }
        CVPixelBufferLockBaseAddress(m, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(m, .readOnly) }
        w = CVPixelBufferGetWidth(m); h = CVPixelBufferGetHeight(m)
        let row = CVPixelBufferGetBytesPerRow(m), p = CVPixelBufferGetBaseAddress(m)!.assumingMemoryBound(to: UInt8.self)
        var out = [UInt8](repeating: 0, count: w * h)
        for y in 0..<h { for x in 0..<w { out[y * w + x] = p[y * row + x] } }
        labels = out
    }
    /// The instance at a point (or the nearest within 4% of the frame), and its box.
    func at(_ x: Double, _ y: Double) -> CGRect? {
        guard w > 0 else { return nil }
        let px = min(w - 1, max(0, Int(x * Double(w)))), py = min(h - 1, max(0, Int(y * Double(h))))
        var label: UInt8 = 0, best = Int.max
        let reach = max(1, w / 25)
        for yy in max(0, py - reach)...min(h - 1, py + reach) {
            for xx in max(0, px - reach)...min(w - 1, px + reach) where labels[yy * w + xx] != 0 {
                let d = (xx - px) * (xx - px) + (yy - py) * (yy - py)
                if d < best { best = d; label = labels[yy * w + xx] }
            }
        }
        guard label != 0 else { return nil }
        var x0 = w, y0 = h, x1 = 0, y1 = 0
        for yy in 0..<h { for xx in 0..<w where labels[yy * w + xx] == label {
            x0 = min(x0, xx); x1 = max(x1, xx + 1); y0 = min(y0, yy); y1 = max(y1, yy + 1)
        } }
        return CGRect(x: Double(x0) / Double(w), y: Double(y0) / Double(h),
                      width: Double(x1 - x0) / Double(w), height: Double(y1 - y0) / Double(h))
    }
    /// The instance that fills most of a box for its own size.
    func inside(_ box: CGRect) -> Int? {
        guard w > 0 else { return nil }
        var within = [Int: Int](), total = [Int: Int]()
        let x0 = Int(box.minX * Double(w)), x1 = Int(box.maxX * Double(w)), y0 = Int(box.minY * Double(h)), y1 = Int(box.maxY * Double(h))
        for y in 0..<h { for x in 0..<w {
            let l = Int(labels[y * w + x]); if l == 0 { continue }
            total[l, default: 0] += 1
            if x >= x0 && x < x1 && y >= y0 && y < y1 { within[l, default: 0] += 1 }
        } }
        let area = max(1, (x1 - x0) * (y1 - y0))
        // Overlap divided by union, so a big neighbour that merely crosses the box does not win.
        func score(_ l: Int) -> Double { let i = Double(within[l] ?? 0); return i / (Double(area + total[l]!) - i) }
        guard let l = total.keys.max(by: { score($0) < score($1) }), score(l) > 0.1 else { return nil }
        return l
    }
    func write(_ label: Int?, _ box: CGRect, _ image: CGImage, _ url: URL) throws {
        let full = CGRect(x: 0, y: 0, width: image.width, height: image.height)
        var mask = CIImage(color: .black).cropped(to: full)
        if let label = label, let result = result {
            let buffer = try result.generateScaledMaskForImage(forInstances: IndexSet(integer: label), from: handler)
            // Touching objects can share an instance: keep only what is near the tracked box.
            let pad = 0.12
            let keep = CGRect(x: (box.minX - box.width * pad) * full.width, y: (1 - box.maxY - box.height * pad) * full.height,
                              width: box.width * (1 + 2 * pad) * full.width, height: box.height * (1 + 2 * pad) * full.height)
            mask = CIImage(cvPixelBuffer: buffer).cropped(to: keep).composited(over: mask)
        }
        try context.writePNGRepresentation(of: mask, to: url, format: .L8, colorSpace: CGColorSpaceCreateDeviceGray())
    }
}

guard #available(macOS 14.0, *) else { print("{\"error\":\"Tracking needs macOS 14 or later\"}"); exit(1) }
do {
    var args = Array(CommandLine.arguments.dropFirst())
    var box: CGRect?, point: [Double]?, masks: URL?
    while let a = args.first, a.hasPrefix("--") {
        guard args.count > 1 else { throw Failure(description: "Missing value for \(a)") }
        let v = args[1]; args.removeFirst(2)
        switch a {
        case "--box": let n = try numbers(v, 4); box = CGRect(x: n[0], y: n[1], width: n[2], height: n[3])
        case "--point": point = try numbers(v, 2)
        case "--masks": masks = URL(fileURLWithPath: v)
        default: throw Failure(description: "Unknown option \(a)")
        }
    }
    guard !args.isEmpty, box != nil || point != nil else { throw Failure(description: "Give a box or point, and images") }
    var found = "box"
    if box == nil, let p = point {
        let image = try load(args[0])
        if let r = try Foreground(image).at(p[0], p[1]) { box = r; found = "object at point" }
        else {
            let aspect = Double(image.width) / Double(image.height)
            box = CGRect(x: p[0] - 0.06, y: p[1] - 0.06 * aspect, width: 0.12, height: 0.12 * aspect)
                .intersection(CGRect(x: 0, y: 0, width: 1, height: 1)); found = "area around point"
        }
    }
    let handler = VNSequenceRequestHandler()
    var observation = VNDetectedObjectObservation(boundingBox: flipped(box!))
    for (i, path) in args.enumerated() {
        try autoreleasepool {
            let image = try load(path)
            var confidence = 1.0
            if i > 0 {
                let request = VNTrackObjectRequest(detectedObjectObservation: observation)
                request.trackingLevel = .accurate
                try? handler.perform([request], on: image)
                if let r = request.results?.first as? VNDetectedObjectObservation { observation = r; confidence = Double(r.confidence) }
                else { confidence = 0 }
            } else {
                let request = VNTrackObjectRequest(detectedObjectObservation: observation)
                request.trackingLevel = .accurate
                try handler.perform([request], on: image)
            }
            let b = flipped(observation.boundingBox)
            var masked = false
            if let dir = masks {
                let f = try Foreground(image)
                let name = URL(fileURLWithPath: path).deletingPathExtension().lastPathComponent + ".png"
                let label = confidence >= 0.3 ? f.inside(b) : nil
                masked = label != nil
                try f.write(label, b, image, dir.appendingPathComponent(name))
            }
            print("{\"box\":[\(b.minX),\(b.minY),\(b.width),\(b.height)],\"confidence\":\(confidence),\"masked\":\(masked),\"start\":\"\(found)\"}")
        }
    }
} catch { print("{\"error\":\"\(String(describing: error).replacingOccurrences(of: "\"", with: "'"))\"}"); exit(1) }
