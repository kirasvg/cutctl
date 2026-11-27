import Foundation
import Vision
import ImageIO
import CoreVideo

// usage: look <img1> <img2> ...
// One JSON line per image:
//   faces:    [{x0,y0,x1,y1,conf}]                  boxes as fractions, (0,0) top-left
//   attention:{w,h,grid:[row-major 0..1]}           where a viewer is likely to look
//   people:   [{joints:{name:[x,y,conf]}}]          body pose, fractions, (0,0) top-left
let grid = 16

func box(_ b: CGRect) -> [String: Double] {
    return ["x0": Double(b.minX), "y0": Double(1 - b.maxY), "x1": Double(b.maxX), "y1": Double(1 - b.minY)]
}

func pooled(_ pb: CVPixelBuffer) -> [Double] {
    CVPixelBufferLockBaseAddress(pb, .readOnly)
    defer { CVPixelBufferUnlockBaseAddress(pb, .readOnly) }
    let w = CVPixelBufferGetWidth(pb), h = CVPixelBufferGetHeight(pb)
    let stride = CVPixelBufferGetBytesPerRow(pb) / MemoryLayout<Float32>.size
    guard let base = CVPixelBufferGetBaseAddress(pb)?.assumingMemoryBound(to: Float32.self) else { return [] }
    var out = [Double](repeating: 0, count: grid * grid)
    var cnt = [Double](repeating: 0, count: grid * grid)
    for y in 0..<h {
        for x in 0..<w {
            let gy = min(grid - 1, y * grid / h), gx = min(grid - 1, x * grid / w)
            out[gy * grid + gx] += Double(base[y * stride + x]); cnt[gy * grid + gx] += 1
        }
    }
    var m = 0.0
    for i in 0..<out.count { out[i] /= max(1, cnt[i]); m = max(m, out[i]) }
    return out.map { m > 0 ? (($0 / m) * 1000).rounded() / 1000 : 0 }
}

for path in CommandLine.arguments.dropFirst() {
    var obj: [String: Any] = ["file": path]
    guard let src = CGImageSourceCreateWithURL(URL(fileURLWithPath: path) as CFURL, nil),
          let cg = CGImageSourceCreateImageAtIndex(src, 0, nil) else { print("{\"file\":\"\(path)\",\"error\":\"unreadable\"}"); continue }
    let faces = VNDetectFaceRectanglesRequest()
    let sal = VNGenerateAttentionBasedSaliencyImageRequest()
    let pose = VNDetectHumanBodyPoseRequest()
    let h = VNImageRequestHandler(cgImage: cg, options: [:])
    try? h.perform([faces, sal, pose])
    obj["faces"] = (faces.results ?? []).map { f -> [String: Double] in
        var d = box(f.boundingBox); d["conf"] = Double(f.confidence); return d }
    if let s = sal.results?.first {
        obj["attention"] = ["w": grid, "h": grid, "grid": pooled(s.pixelBuffer)]
        obj["salient"] = (s.salientObjects ?? []).map { box($0.boundingBox) }
    }
    var people: [[String: Any]] = []
    for p in pose.results ?? [] {
        var joints: [String: [Double]] = [:]
        if let pts = try? p.recognizedPoints(.all) {
            for (k, v) in pts where v.confidence > 0.1 {
                joints[k.rawValue.rawValue] = [Double(v.location.x), Double(1 - v.location.y), Double(v.confidence)]
            }
        }
        people.append(["joints": joints])
    }
    obj["people"] = people
    if let d = try? JSONSerialization.data(withJSONObject: obj), let s = String(data: d, encoding: .utf8) { print(s) }
}
